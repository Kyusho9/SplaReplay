"""Explicit manual replay sessions on the existing guarded output path.

Commands are executed by Runtime's control thread. Local library browsing never
calls this class. A review session has one fixed deadline, including selection,
pauses and loops; transport changes do not re-arm the independent guard.
"""
from __future__ import annotations

import math
import secrets
from pathlib import Path

from .transition_voice import OwnedAudioSource
from .obs import OBSError
from .clips import FULL_MATCH_MAX_DURATION, readable, media_duration


WAITING_AUDIO_SUFFIXES = (".mp3", ".m4a", ".aac", ".wav", ".aif", ".aiff", ".flac", ".ogg", ".opus")


def waiting_file_path(cfg):
    path = cfg.path(cfg.waiting_audio_file).resolve()
    if path.suffix.lower() not in WAITING_AUDIO_SUFFIXES:
        raise ValueError("请选择 MP3、M4A、AAC、WAV、AIFF、FLAC、OGG 或 Opus 音频文件")
    if not readable(path):
        raise ValueError("选片音频文件无法读取，请在「画面与声音」中重新选择")
    return path


class WaitingAudio(OwnedAudioSource):
    LABEL = "选片音乐"
    COMPONENT = "waiting_audio_v1"
    SUFFIX = " · 选片音乐"

    def __init__(self, cfg, obs):
        super().__init__(cfg, obs)
        self.scenes = [cfg.replay_scene]

    def start(self, path, now):
        self.path = str(path)
        self.last_playing = now
        self.next_poll = now + .3
        self.prepare_source(self.checked_source(), loop=True)
        scene = {"sceneName": self.cfg.replay_scene, "sceneItemId": self.items[self.cfg.replay_scene][-1]}
        # Keep any embedded album artwork underneath the waiting picture.
        self.obs.request("SetSceneItemIndex", {**scene, "sceneItemIndex": 0})
        self.obs.request("SetSceneItemEnabled", {**scene, "sceneItemEnabled": True})
        self.obs.request("SetInputSettings", {"inputName": self.name, "overlay": True,
                                             "inputSettings": {"local_file": str(path)}})
        self.obs.request("SetInputVolume", {"inputName": self.name, "inputVolumeMul": self.cfg.waiting_music_volume})
        self.obs.request("SetInputMute", {"inputName": self.name, "inputMuted": False})
        self._action("RESTART")

    def playing(self, now):
        if now < self.next_poll:
            return True
        self.next_poll = now + 1.
        source = self._source()
        if not source or source[1].get("local_file") != self.path or not source[1].get("looping"):
            raise ValueError("选片音源已被更改，已停止接管")
        state = self.obs.request("GetMediaInputStatus", {"inputName": self.name}).get("mediaState")
        if state == "OBS_MEDIA_STATE_PLAYING":
            self.last_playing = now
        return state != "OBS_MEDIA_STATE_ERROR" and now - self.last_playing <= 3


class ManualReview:
    SPEEDS = (.25, .5, .75, 1., 1.5, 2.)
    OPERATION_LIMIT = 2.8

    def __init__(self, controller):
        self.c = controller
        self.revision = 0
        self.active = False
        self.stage = "inactive"
        self.clip = None
        self.title = ""
        self.position_ms = 0.
        self.position_at = 0.
        self.seek_serial = 0
        self.speed = 1.
        self.loop = False
        self.loop_mode = "whole"
        self.paused = False
        self.started = self.stage_started = 0.
        self.resume_mode = "observe"
        self.operation = None
        self.token = ""
        self.message = "选择封面可先在本地预览"
        self.last_poll = -100.
        self.last_progress_at = 0.
        self.last_cursor = -1.
        self.pending_entry = None
        self.pending_range = (None, None)
        self.range_in_ms = self.range_out_ms = None
        self._range_seek_hint = None
        self._range_aligned = False
        self._range_notice = ""
        self._media_ended = False
        self.waiting_track = None

    @property
    def range_enabled(self):
        return self.range_in_ms is not None or self.range_out_ms is not None

    @property
    def waiting_live_audio(self):
        return getattr(self.c.cfg, "waiting_audio_mode", "live") == "live"

    @property
    def waiting_scene(self):
        # Keeping the actual live scene active also keeps scene-local capture
        # audio alive. The owned waiting overlay covers its game picture.
        return self.c.cfg.live_scene if self.waiting_live_audio else self.c.cfg.replay_scene

    def _bounds(self):
        return (float(self.range_in_ms or 0),
                float(self.range_out_ms if self.range_out_ms is not None else self.clip.duration*1000))

    def _loop_target(self):
        return self._range_seek_hint if self._range_seek_hint is not None else self._bounds()[0]

    @property
    def busy(self):
        return self.stage not in {"inactive", "waiting", "playing", "paused"}

    def snapshot(self):
        return {"active": self.active, "waiting": self.stage in {"arming", "waiting_loading", "waiting"},
                "stage": self.stage, "busy": self.busy, "message": self.message,
                "clip_id": self.clip.id if self.clip else None, "title": self.title,
                "position_ms": self.position_ms, "duration_ms": self.clip.duration * 1000 if self.clip else 0,
                "paused": self.paused, "speed": self.speed, "loop": self.loop, "loop_mode": self.loop_mode,
                "range_in_ms": self.range_in_ms, "range_out_ms": self.range_out_ms,
                "range_enabled": self.range_enabled,
                "revision": self.revision, "seek_serial": self.seek_serial,
                "transport_ready": self.active and self.stage in {"playing", "paused"}}

    def reset(self):
        self.active, self.stage, self.operation = False, "inactive", None
        self.clip, self.token = None, ""
        self.waiting_track = None
        self.pending_entry = None
        self.pending_range = (None, None)
        self.paused, self.loop = False, False
        self.loop_mode = "whole"
        self.position_ms, self.speed = 0., 1.
        self.range_in_ms = self.range_out_ms = self._range_seek_hint = None
        self._range_aligned = False
        self._range_notice = ""
        self._media_ended = False
        self.message = "已返回实时画面；可继续在本地浏览"
        self.revision += 1

    def open(self, resume_mode="observe", entry=None, *, in_ms=None, out_ms=None):
        c = self.c
        if self.active:
            return
        if not getattr(c, "recording_ready", True):
            raise ValueError("本局完整录像正在收尾，请等待录制停止后再投放")
        if not c.reliable or c.phase in {"in_match", "starting"} or c.next_match_pending is not None:
            raise ValueError("请在结算后或大厅选片；新一局开始后不能遮住实时游戏")
        if c.inflight or c.pending:
            raise ValueError("当前片段仍在保存，请等待保存完成再选片")
        if not c.overlay or not c.overlay.ready:
            raise ValueError("选片等待页尚未就绪")
        if c.obs.request("GetCurrentProgramScene")["currentProgramSceneName"] != c.cfg.live_scene:
            raise ValueError("请先回到指定实时画面，再开始手动选片")
        if entry is not None:
            self._validate_entry(entry)
            self.validate_cast_range(entry, in_ms, out_ms)
        c.invalidate("用户开始手动复盘")
        c.playback_attempted = True
        self.active, self.stage = True, "arming"
        self.resume_mode = "auto" if resume_mode == "auto" else "observe"
        self.started = self.stage_started = c.clock()
        self.revision += 1
        self.pending_entry = entry
        self.pending_range = (in_ms, out_ms)
        c.mode, c.play_round_started = "replay", self.started
        c.audio = []
        for name in dict.fromkeys([*c.cfg.live_audio_inputs, c.cfg.media_input]):
            c.audio.append({"name": name,
                            "volume": c.obs.request("GetInputVolume", {"inputName": name})["inputVolumeMul"],
                            "mute": c.obs.request("GetInputMute", {"inputName": name})["inputMuted"]})
        c.generation += 1
        c.arming, c.arm_started = True, c.clock()
        c.guard.arm(c.generation, c.audio, review=True)
        self.message = "正在准备投放所选片段" if entry is not None else "正在准备选片等待页"
        c.log("review_opened", revision=self.revision)

    def _action(self, action):
        self.c.obs.request("TriggerMediaInputAction", {"inputName": self.c.cfg.media_input,
                           "mediaAction": "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_" + action})

    def _live_audio(self, *, waiting):
        """Apply a mode from the immutable session snapshot, never current gain."""
        c = self.c
        gain = c.cfg.duck_multiplier
        if waiting:
            gain = 1. if self.waiting_live_audio else 0.
        for audio in c.audio:
            if audio["name"] == c.cfg.media_input:
                continue
            name = {"inputName": audio["name"]}
            muted = audio["mute"] if not waiting or self.waiting_live_audio else True
            # Apply gain from the session snapshot; silence the waiting mix on
            # both its fader and mute switch, including the monitor route.
            if muted:
                c.obs.request("SetInputMute", {**name, "inputMuted": True})
            c.obs.request("SetInputVolume", {**name,
                "inputVolumeMul": audio["volume"] * gain})
            if not muted:
                c.obs.request("SetInputMute", {**name, "inputMuted": False})

    def _waiting(self):
        c = self.c
        c.obs.request("SetInputMute", {"inputName": c.cfg.media_input, "inputMuted": True})
        c.obs.request("SetInputVolume", {"inputName": c.cfg.media_input, "inputVolumeMul": 0.})
        self._action("STOP")
        self._live_audio(waiting=True)
        c.overlay.waiting_begin()
        c.guard.update_state("review_waiting")
        self.stage, self.stage_started = "waiting_loading", c.clock()
        self.operation = None
        self.message = "正在显示选片等待页"

    def _start_waiting_track(self):
        c = self.c
        try:
            path = waiting_file_path(c.cfg)
            player = WaitingAudio(c.cfg, getattr(c.overlay, "obs", c.obs))
            self.waiting_track = player
            player.start(path, c.clock())
        except (OSError, OBSError, KeyError, ValueError) as exc:
            self.stop_waiting_track()
            self.message = f"选片等待页已显示 · {exc}"

    def stop_waiting_track(self):
        if self.waiting_track:
            self.waiting_track.hide()
            self.waiting_track = None

    def _validate_entry(self, entry):
        if entry is None or not entry.available or entry.clip.status != "saved":
            raise ValueError("该片段不可播放，可能已移动或删除")
        if entry.clip.source != self.c.cfg.source_name or not readable(entry.clip.path):
            raise ValueError("片段与当前游戏源不匹配，或文件不可读取")
        actual_duration = (media_duration(Path(entry.clip.path), max_seconds=FULL_MATCH_MAX_DURATION)
                           if entry.clip.kind == "full_match" else media_duration(Path(entry.clip.path)))
        if abs(actual_duration - entry.clip.duration) > 1:
            raise ValueError("片段文件内容已变化，请重新确认录像")

    @staticmethod
    def validate_bounds(duration, in_ms, out_ms, *, loop_speed=None):
        if any(value is not None and (type(value) is not int or not 0 <= value <= duration)
               for value in (in_ms, out_ms)):
            raise ValueError("投放范围必须位于所选录像内")
        lower, upper = in_ms or 0, duration if out_ms is None else out_ms
        if upper - lower < 250:
            raise ValueError("投放范围至少保留 0.25 秒，出点必须晚于入点")
        if loop_speed is not None and upper-lower < 750*loop_speed:
            raise ValueError("范围在当前倍速下太短，请降低速度或扩大范围后循环")
        return lower, upper

    @staticmethod
    def validate_cast_range(entry, in_ms, out_ms):
        if entry is None:
            raise ValueError("请先选择已保存的视频")
        return ManualReview.validate_bounds(round(entry.clip.duration * 1000), in_ms, out_ms)

    def _set_bounds(self, start, end):
        # Re-enabling a loop or adjusting O must reuse the original requested
        # seek time after I has snapped backwards to a decoder keyframe.
        same_start = start is not None and start == self.range_in_ms and self._range_aligned
        self.range_in_ms, self.range_out_ms = start, end
        if not same_start:
            self._range_seek_hint, self._range_aligned, self._range_notice = start, False, ""

    def _cast(self, entry, *, in_ms=None, out_ms=None):
        if not getattr(self.c, "recording_ready", True):
            raise ValueError("本局完整录像正在收尾，请等待录制停止后再投放")
        self._validate_entry(entry)
        self.validate_cast_range(entry, in_ms, out_ms)
        # A new clip can follow live/music/silent waiting or another clip.
        # Reapply ducking from the original snapshot and keep old media silent
        # until the newly selected file has proved playback progress.
        c = self.c
        c.obs.request("SetInputMute", {"inputName": c.cfg.media_input, "inputMuted": True})
        self.stop_waiting_track()
        self._live_audio(waiting=False)
        c.obs.request("SetInputVolume", {"inputName": c.cfg.media_input, "inputVolumeMul": 1.0})
        self.clip, self.title = entry.clip, entry.title
        if hasattr(self.c.overlay, "set_clip_context"):
            self.c.overlay.set_clip_context(entry.clip, entry.event_summary)
        self.speed, self.loop, self.paused, self.position_ms = 1., False, False, 0.
        self.loop_mode = "whole"
        self.range_in_ms, self.range_out_ms = in_ms, out_ms
        self._range_seek_hint = in_ms
        self._range_aligned = False
        self._range_notice = ""
        self._media_ended = False
        self.revision += 1
        self._start_operation("reload", float(in_ms or 0), paused=False, cover=True)
        self.c.log("review_cast", clip_id=self.clip.id, title=self.title, revision=self.revision,
                   in_ms=in_ms, out_ms=out_ms)

    def command(self, name, payload, entry=None):
        if not isinstance(payload, dict):
            raise ValueError("回放操作参数无效")
        if not self.active or payload.get("revision") != self.revision:
            raise ValueError("回放状态已变化，请使用当前面板重新操作")
        if name == "review_cancel":
            self.cancel("已结束手动复盘，返回实时画面", animate=True)
            return
        if self.busy:
            raise ValueError("正在准备画面，请等当前操作完成")
        if name == "review_cast":
            self._cast(entry, in_ms=payload.get("in_ms"), out_ms=payload.get("out_ms"))
            return
        if not self.clip or payload.get("clip_id") != self.clip.id or self.stage not in {"playing", "paused"}:
            raise ValueError("请先确认投放片段，再控制播出进度")
        if name == "review_range":
            start, end = payload.get("in_ms"), payload.get("out_ms")
            lower, upper = self.validate_bounds(round(self.clip.duration*1000), start, end,
                                               loop_speed=self.speed if self.loop else None)
            self._set_bounds(start, end)
            if self.loop:
                self.loop_mode = "range" if start is not None or end is not None else "whole"
            self.revision += 1
            self.message = "范围已清除，恢复整段播放" if not self.range_enabled else "播放范围已设置；回跳时会核对视频关键帧"
            if self.range_enabled and not lower <= self.position_ms < upper:
                self._start_operation("range_seek", lower, paused=self.paused)
        elif name == "review_loop":
            if not isinstance(payload.get("enabled"), bool):
                raise ValueError("循环选项无效")
            mode = payload.get("mode", "range" if self.range_enabled else "whole")
            if not isinstance(mode, str) or mode not in {"whole", "clip", "range"}:
                raise ValueError("请选择整段、选中片段或 I/O 范围循环")
            # Validate explicit bounds even when disabling/clearing them, so a
            # malformed queued request cannot silently change playback state.
            if "in_ms" in payload or "out_ms" in payload:
                self.validate_bounds(round(self.clip.duration*1000), payload.get("in_ms"), payload.get("out_ms"))
            if not payload["enabled"]:
                # One command clears both playback policy and its effective
                # bounds. A second UI command could be lost while controls are
                # waiting for this command's acknowledgement.
                self.loop, self.loop_mode = False, "whole"
                self._set_bounds(None, None)
                self.revision += 1
                self.message = "循环与入出点已清除，恢复整段播放"
                return
            start, end = (None, None) if mode == "whole" else (
                payload.get("in_ms", self.range_in_ms if mode == "range" else None),
                payload.get("out_ms", self.range_out_ms if mode == "range" else None))
            if mode != "whole" and start is None and end is None:
                raise ValueError("请先选择片段或设置 I/O 范围")
            lower, upper = self.validate_bounds(round(self.clip.duration*1000), start, end, loop_speed=self.speed)
            # Set mode and bounds together: no frame can observe a loop using
            # half of a newly selected range or an earlier selection's I/O.
            self.loop, self.loop_mode = True, mode
            self._set_bounds(start, end)
            self.revision += 1
            self.message = {"whole": "整段循环：播放当前完整录像", "clip": "片段循环：播放所选片段区间",
                            "range": "范围循环：播放 I/O 区间"}[mode]
            if not lower <= self.position_ms < upper:
                self._start_operation("range_seek", lower, paused=self.paused)
        elif name == "review_seek":
            target = payload.get("position_ms")
            if isinstance(target, bool) or not isinstance(target, (int, float)) or not math.isfinite(target):
                raise ValueError("播放位置无效")
            if self.range_enabled:
                lower, upper = self._bounds()
                target = max(lower, min(target, upper-100))
            self._start_operation("range_seek" if self.range_enabled else "seek", target, paused=self.paused)
            self.seek_serial += 1
        elif name == "review_speed":
            speed = payload.get("speed")
            if isinstance(speed, bool) or speed not in self.SPEEDS:
                raise ValueError("播放速度应为 0.25、0.5、0.75、1、1.5 或 2 倍")
            if speed != self.speed:
                if self.loop and self._bounds()[1]-self._bounds()[0] < 750*speed:
                    raise ValueError("该倍速对当前循环范围过快，请扩大范围或关闭循环")
                self._start_operation("speed", self.position_ms, paused=self.paused, new_speed=float(speed))
        elif name == "review_pause":
            if not self.paused:
                self._start_operation("pause", self.position_ms, paused=True)
        elif name == "review_play":
            if self.paused:
                if self._media_ended or self.range_enabled and self.position_ms >= self._bounds()[1]-150*self.speed:
                    self._start_operation("range_seek", self._loop_target(), paused=False)
                else:
                    self._start_operation("play", self.position_ms, paused=False)
        else:
            raise ValueError("未知回放操作")

    def _start_operation(self, kind, target, *, paused, cover=False, new_speed=None):
        c = self.c
        end = max(0., self.clip.duration * 1000 - 100)
        if kind == "seek" and target >= end:
            paused = True  # A released slider at the end holds the last frame.
        target = max(0., min(float(target), end))
        native = bool(cover and c.native_scene_available and c.current_scene != c.cfg.replay_scene)
        self.operation = {"kind": kind, "target": target, "paused": paused, "cover": cover, "native": native,
                          "started": c.clock(), "step": "cover" if cover else kind,
                          "new_speed": new_speed, "hold": False, "muted": cover or kind in {"speed", "range_seek"},
                          "recover_ended": kind == "range_seek" and self._media_ended,
                          "retries": 0, "start_seen": False, "advances": 0, "last_cursor": -1.}
        self.stage, self.stage_started = "loading" if cover else "transport", c.clock()
        self.last_poll = c.clock()
        c.guard.update_state("scene_loading" if native else "review_seeking")
        self.message = "正在准备投放" if cover else "正在切换速度，画面暂时停留" if kind == "speed" else "正在调整回放"
        if self.operation["muted"]:
            c.obs.request("SetInputMute", {"inputName": c.cfg.media_input, "inputMuted": True})
        if native:
            self.operation["transition_token"] = c.overlay.scene_prepare("intro", c.cfg.replay_scene, c.guard)
            # A ready ACK also confirms Lua is keeping this hidden media
            # showing. Earlier RESTART is ignored by OBS for a reused file.
            self.operation["step"] = "native_prepare"
        elif cover:
            self.operation["transition_token"] = c.overlay.begin(
                "intro" if c.current_scene != c.cfg.replay_scene else "next")
        elif kind in {"pause", "seek", "speed", "range_seek"}:
            self._action("PAUSE")
        elif kind == "play":
            self._action("PLAY")

    def _configure(self):
        self.token = secrets.token_urlsafe(20)
        self.c.obs.request("SetInputSettings", {"inputName": self.c.cfg.media_input, "overlay": True,
            "inputSettings": {"is_local_file": True, "local_file": self.clip.path, "splatreplay_loaded_path": self.clip.path,
                              "looping": False, "restart_on_activate": False,
                              "close_when_inactive": False, "clear_on_media_end": False,
                              "speed_percent": round(self.speed * 100), "splatreplay_review_token": self.token}})
        if self.c.current_scene != self.c.cfg.replay_scene and not self.operation.get("native"):
            self.c._switch(self.c.cfg.replay_scene)
        self._action("RESTART")
        self.operation["step"] = "load"
        self.last_poll = self.c.clock()

    def _state(self):
        c = self.c
        settings = c.obs.request("GetInputSettings", {"inputName": c.cfg.media_input})["inputSettings"]
        if (settings.get("local_file") != self.clip.path
                or settings.get("splatreplay_review_token") != self.token
                or settings.get("speed_percent") != round(self.speed * 100)
                or settings.get("looping") is not False):
            raise ValueError("投放媒体设置被更改，已停止接管")
        state = c.obs.request("GetMediaInputStatus", {"inputName": c.cfg.media_input})
        status = state.get("mediaState", "OBS_MEDIA_STATE_ERROR")
        cursor, duration = state.get("mediaCursor"), state.get("mediaDuration")
        if status == "OBS_MEDIA_STATE_ERROR":
            raise ValueError("OBS 无法播放所选片段")
        if status in {"OBS_MEDIA_STATE_PLAYING", "OBS_MEDIA_STATE_PAUSED"}:
            if cursor is None or not duration:
                return "OBS_MEDIA_STATE_OPENING", None
            if (status == "OBS_MEDIA_STATE_PLAYING" and duration == -9223372036854775
                    and self.operation and self.operation["step"] == "load"
                    and not self.operation["start_seen"] and not self.operation["advances"]):
                # libobs can briefly expose FFmpeg's unknown-duration sentinel
                # before its first decoded timestamp, especially at 20 Hz.
                return "OBS_MEDIA_STATE_OPENING", None
            if (isinstance(duration, (int, float)) and math.isfinite(duration) and duration > 0
                    and abs(duration - self.clip.duration * 1000) > 1000
                    and self.operation and self.operation["step"] == "load"
                    and not self.operation["start_seen"] and not self.operation["advances"]):
                return "OBS_MEDIA_STATE_OPENING", None
            if (isinstance(cursor, bool) or not isinstance(cursor, (int, float)) or not math.isfinite(cursor)
                    or cursor < 0 or not isinstance(duration, (int, float)) or not math.isfinite(duration)
                    or abs(duration - self.clip.duration * 1000) > 1000):
                raise ValueError("投放媒体时长或位置异常")
        return status, cursor

    def _finish_operation(self, cursor, *, ended=False):
        op, c = self.operation, self.c
        self.position_at = c.clock()
        if op.get("native") and not op.get("native_finished"):
            if ended:
                raise ValueError("预加载片段已结束，未开始原生转场")
            # Remain on live/waiting while the prepared replay is paused at I.
            # Resume after the native animation completes, so even a short
            # selected range keeps its opening frames instead of playing under
            # the opaque ink.
            self.position_ms = float(cursor)
            op["step"] = "native_ready"
            return
        # Publish a real steady media state and wait for Lua to observe it before
        # exposing another action. Otherwise fast commands can hide the steady
        # state between two 250 ms guard ticks and extend a stale seek deadline.
        self.paused = op["paused"] or ended
        self.position_ms = float(cursor)
        state = "review_paused" if self.paused else "review_playing"
        c.guard.update_state(state)
        op.update(step="guard", guard_state=state, guard_revision=c.guard.state_revision, ended=ended)
        self._confirm_operation()

    def _confirm_operation(self):
        op, c = self.operation, self.c
        ack = c.guard.ack()
        if (not ack or ack.get("playback_state") != op["guard_state"]
                or ack.get("state_revision") != op["guard_revision"]):
            return
        if op["cover"] and not op.get("native") and not op["ended"]:
            c.show_replay_badge()
            if c.overlay.reveal(op["transition_token"]) is False:
                raise ValueError(c.overlay.error or "回放转场未确认揭幕")
            op["step"] = "reveal"
            return
        self._complete_operation()

    def _complete_operation(self):
        op, c = self.operation, self.c
        if op["cover"] and not op.get("native") and c.overlay.cancel() is False:
            raise ValueError("无法确认回放转场已清除")
        if op["hold"] and c.hold_frame.hide() is False:
            raise ValueError("无法确认暂停画面已清除")
        if op["ended"]:
            if self.loop or self.range_enabled:
                self.operation = None
                self._mark_ended()
                return
            self._waiting()
            return
        if op["muted"]:
            c.obs.request("SetInputMute", {"inputName": c.cfg.media_input, "inputMuted": False})
        self.stage = "paused" if self.paused else "playing"
        self._media_ended = False
        snapped = op.get("snapped", False)
        self.operation = None
        self.last_progress_at, self.last_cursor = c.clock(), self.position_ms
        self.message = "已暂停，可拖动定位并讲解" if self.paused else "正在投放到 OBS"
        if self.loop:
            self.message += " · " + {"whole": "整段循环", "clip": "片段循环", "range": "I/O 范围循环"}[self.loop_mode]
        if snapped:
            self.message += " · 已定位至前一个关键帧，进度显示实际位置"
        if self._range_notice:
            self.message += " · " + self._range_notice

    def _mark_ended(self):
        """A late poll cannot safely reconstruct the missed range boundary."""
        self._media_ended, self.paused, self.stage = True, True, "paused"
        self.position_ms = self.clip.duration*1000
        self.c.guard.update_state("review_paused")
        self.message = "片段已到末尾，已保留范围；点击播放从 I 点继续"

    def _operation_tick(self, now):
        op, c = self.operation, self.c
        if op.get("native") and c.overlay.error:
            raise ValueError(c.overlay.error)
        if now - op["started"] >= self.OPERATION_LIMIT:
            raise ValueError("回放操作未在时限内得到确认")
        if op["step"] == "native_prepare":
            if c.overlay.scene_prepared(op["transition_token"]):
                self._configure()
            return
        if op["step"] == "guard":
            self._confirm_operation()
            return
        if op["step"] == "native_ready":
            status, cursor = self._state()
            if status != "OBS_MEDIA_STATE_PAUSED" or cursor is None:
                raise ValueError("原生转场前的片段起点未保持暂停")
            if c.overlay.scene_prepared(op["transition_token"]):
                c.show_replay_badge()
                c.guard.update_state("transition")
                c.expected_scene = (c.cfg.replay_scene, c.clock())
                c.obs.request("SetInputMute", {"inputName": c.cfg.media_input, "inputMuted": False})
                c.overlay.scene_start(op["transition_token"], c.guard)
                op.update(step="native", started=c.clock())
                self.message = "OBS 原生墨汁转场中，正在投放所选片段"
            return
        if op["step"] == "native":
            if c.overlay.scene_finished(op["transition_token"]):
                if c.obs.request("GetCurrentProgramScene")["currentProgramSceneName"] != c.cfg.replay_scene:
                    raise ValueError("OBS 原生转场结束后场景未匹配")
                c.current_scene = c.cfg.replay_scene
                status, cursor = self._state()
                if status != "OBS_MEDIA_STATE_PAUSED" or cursor is None:
                    raise ValueError("OBS 原生转场期间回放起点被更改")
                op["native_finished"] = True
                self._action("PLAY")
                op.update(step="native_play", last_cursor=cursor)
            return
        if op["step"] == "native_play":
            status, cursor = self._state()
            if status == "OBS_MEDIA_STATE_ENDED" or (status == "OBS_MEDIA_STATE_PLAYING"
                                                      and cursor is not None and cursor > op["last_cursor"]):
                self._finish_operation(self.clip.duration*1000 if status == "OBS_MEDIA_STATE_ENDED" else cursor,
                                       ended=status == "OBS_MEDIA_STATE_ENDED")
            return
        if op["step"] == "reveal":
            if c.overlay.finished(op["transition_token"]):
                self._complete_operation()
            elif c.overlay.error:
                raise ValueError(c.overlay.error)
            return
        if op["step"] == "cover":
            if c.overlay.covered(op["transition_token"]):
                self._configure()
            elif c.overlay.error:
                raise ValueError(c.overlay.error)
            return
        if op["step"] == "clear_ended":
            values = c.obs.request("GetMediaInputStatus", {"inputName": c.cfg.media_input})
            status = values.get("mediaState")
            cleared = status in {"OBS_MEDIA_STATE_NONE", "OBS_MEDIA_STATE_STOPPED", "OBS_MEDIA_STATE_ERROR"}
            # OBS retains its public PAUSED flag after clearing the file;
            # the old decoder's positive duration disappears to exactly zero.
            cleared = cleared or (status == "OBS_MEDIA_STATE_PAUSED"
                                  and values.get("mediaCursor") == 0 and values.get("mediaDuration") == 0)
            if cleared:
                self._configure()
            return
        status, cursor = self._state()
        if op["step"] == "recover_pause":
            if status == "OBS_MEDIA_STATE_PAUSED":
                self._action("PLAY")
                op.update(step="load", start_seen=False, advances=0, last_cursor=-1.)
            return
        if op["step"] in {"speed", "range_seek"}:
            if status == "OBS_MEDIA_STATE_ENDED" and op["kind"] != "range_seek":
                self._finish_operation(self.clip.duration * 1000, ended=True)
                return
            if status == "OBS_MEDIA_STATE_PAUSED":
                if getattr(c, "hold_frame", None) is None:
                    raise ValueError("暂停画面功能尚未准备，请重新连接回放助手")
                c.hold_frame.begin()
                if c.clock() - op["started"] >= self.OPERATION_LIMIT:
                    raise ValueError("定格准备未在时限内完成，已取消本次调速")
                # Use the acknowledged pause point, not a stale GUI slider value.
                if op["kind"] == "speed":
                    op["target"] = max(0., min(float(cursor), self.clip.duration * 1000 - 100))
                    if self.range_enabled and self._range_seek_hint is not None:
                        op["target"] = max(op["target"], self._range_seek_hint)
                self.position_ms = float(cursor if cursor is not None else self.clip.duration*1000)
                op["step"] = "hold"
            return
        if op["step"] == "hold":
            if status != "OBS_MEDIA_STATE_PAUSED" and not (op.get("recover_ended") and status == "OBS_MEDIA_STATE_ENDED"):
                raise ValueError("调速准备期间回放暂停状态已改变")
            if c.hold_frame.ready:
                op["hold"] = True
                if c.clock() - op["started"] >= self.OPERATION_LIMIT:
                    raise ValueError("定格准备未在时限内完成，已取消本次调速")
                if op.get("recover_ended"):
                    # Force a real decoder close after natural EOF. A seek or
                    # same-file restart can otherwise retain its EOF clock.
                    # The old frame stays covered and audio remains muted.
                    c.obs.request("SetInputSettings", {"inputName": c.cfg.media_input,
                        "inputSettings": {"local_file": ""}, "overlay": True})
                    op["step"] = "clear_ended"
                elif op["kind"] == "speed":
                    self.speed = op["new_speed"]
                    self._configure()
                else:
                    op["step"] = "seek"
            return
        if op["step"] == "load":
            if status in {"OBS_MEDIA_STATE_ENDED", "OBS_MEDIA_STATE_STOPPED"}:
                if op["retries"] < 1:
                    self._action("RESTART")
                    op.update(retries=1, start_seen=False, advances=0, last_cursor=-1.)
                return
            if status != "OBS_MEDIA_STATE_PLAYING":
                return
            if not op["start_seen"] or cursor < op["last_cursor"]:
                if cursor <= max(800, 600 * self.speed):
                    op.update(start_seen=True, advances=0, last_cursor=cursor)
                elif op["retries"] < 1:
                    self._action("RESTART")
                    op.update(retries=1, start_seen=False, advances=0, last_cursor=-1.)
                return
            if cursor > op["last_cursor"]:
                op["advances"] += 1
            elif op.get("recover_ended") and not op.get("recover_play_sent"):
                # A queued same-file RESTART may retain the decoder's paused
                # flag while advertising PLAYING. Synchronize the public and
                # decoder flags through one acknowledged PAUSE -> PLAY. A
                # direct PLAY is a no-op when its public flag is already false.
                self._action("PAUSE")
                op["step"] = "recover_pause"
                op["recover_play_sent"] = True
            op["last_cursor"] = cursor
            if op["advances"] >= 2:
                if op["target"] == 0 and not op["paused"] and not op.get("native"):
                    self._finish_operation(cursor)
                else:
                    self._action("PAUSE")
                    op["step"] = "seek"
            return
        if op["step"] in {"pause", "seek"} and status == "OBS_MEDIA_STATE_PAUSED":
            if op["step"] == "pause":
                self._finish_operation(cursor)
            else:
                c.obs.request("SetMediaInputCursor", {"inputName": c.cfg.media_input,
                                                      "mediaCursor": round(op["target"])})
                op.update(step="seek_confirm", seek_cursor=None, seek_stable=0, seek_origin=cursor)
            return
        if op["step"] == "seek_confirm" and status == "OBS_MEDIA_STATE_PAUSED":
            # ffmpeg_source uses backward keyframe seeking. Native H.264 replay
            # files can legitimately land before the requested millisecond.
            # Report the actual stable cursor rather than invent exact seeking.
            op["seek_stable"] = op["seek_stable"] + 1 if cursor == op["seek_cursor"] else 1
            op["seek_cursor"] = cursor
            exact = abs(cursor - op["target"]) <= 180
            movement = cursor - op["seek_origin"]
            toward_target = movement * (op["target"] - op["seek_origin"]) > 0
            # Keep the normal backward-keyframe allowance, but require actual
            # movement. Beyond 2.2 s, demand a significant move in the requested
            # direction as additional proof. An unchanged old cursor is no ACK.
            nearby = (cursor <= op["target"] + 180 and op["seek_stable"] >= 2 and abs(movement) > 1
                      and (cursor >= op["target"] - 2200 or abs(movement) > 180 and toward_target))
            same_aligned_start = (self.range_enabled and self._range_aligned and op["seek_stable"] >= 2
                                  and abs(cursor-self._bounds()[0]) <= 1
                                  and abs(op["target"]-self._loop_target()) <= 1)
            if exact or nearby or same_aligned_start:
                op["snapped"] = not exact
                if self.range_enabled and op["kind"] in {"range_seek", "speed", "reload"}:
                    lower, upper = self._bounds()
                    if cursor >= upper:
                        raise ValueError("视频实际定位超出 O 点，请重新设置播放范围")
                    # Native H.264 seeks backwards to a keyframe. Keep the
                    # requested seek hint so repeated loops cannot drift to an
                    # even earlier GOP, and publish the actual I point.
                    if cursor < lower or (not self._range_aligned and abs(op["target"]-self._loop_target()) <= 180):
                        self.range_in_ms = max(0, round(cursor))
                        self._range_aligned = True
                        if abs(cursor-lower) > 80:
                            self._range_notice = f"I 点已按视频关键帧调整至 {cursor/1000:.2f} 秒"
                            self.revision += 1
                if op["paused"] or op.get("native"):
                    self._finish_operation(cursor)
                else:
                    self._action("PLAY")
                    op.update(step="play", last_cursor=cursor, advances=0)
            return
        if op["step"] == "play" and status == "OBS_MEDIA_STATE_ENDED":
            self._finish_operation(self.clip.duration * 1000, ended=True)
            return
        if op["step"] == "play" and status == "OBS_MEDIA_STATE_PLAYING":
            if cursor > op["last_cursor"]:
                op["advances"] += 1
            op["last_cursor"] = cursor
            # This decoder already proved its generation and paused/seek state.
            # A fresh positive advance proves resume; repeating the full load
            # handshake here wastes the fixed guard budget on slow playback.
            if op["advances"] >= 1:
                self._finish_operation(cursor)

    def tick(self, now):
        c = self.c
        try:
            if now - self.started >= c.cfg.replay_session_seconds:
                self.cancel("手动复盘达到时限，已返回实时画面", animate=False)
                return
            if self.stage == "arming":
                ack = c.guard.ack()
                if ack and ack.get("state") == "armed":
                    c.arming = False
                    c.obs.request("SetInputMute", {"inputName": c.cfg.media_input, "inputMuted": True})
                    self._action("STOP")
                    if self.pending_entry is not None:
                        entry, self.pending_entry = self.pending_entry, None
                        in_ms, out_ms = self.pending_range
                        self.pending_range = (None, None)
                        self._cast(entry, in_ms=in_ms, out_ms=out_ms)
                    else:
                        self._waiting()
                elif now - self.stage_started > 1.5:
                    raise ValueError("OBS 独立回退未确认手动接管")
                return
            if self.stage == "waiting_loading":
                if c.overlay.error or now - self.stage_started >= 2.8:
                    raise ValueError(c.overlay.error or "选片等待页未准备完成")
                if not c.overlay.waiting_ready:
                    return
                ack = c.guard.ack()
                if (not ack or ack.get("playback_state") != "review_waiting"
                        or ack.get("state_revision") != c.guard.state_revision):
                    return
                # The scene-change callback runs before Lua's next timer tick.
                # Let Lua observe this waiting generation before moving from
                # replay to live, so it cannot mistake the move for a takeover.
                if c.current_scene != self.waiting_scene:
                    c._switch(self.waiting_scene)
                    return
                # Only Lua can confirm its own waiting deadline is satisfied.
                # An immediate cast must not inherit an unconfirmed deadline
                # from this waiting page while starting a new bounded seek.
                if ack.get("waiting_confirmed") is not True:
                    return
                self.stage = "waiting"
                self.message = "选片等待页已投放；请选择片段并确认，或返回实时"
                if c.cfg.waiting_audio_mode == "file":
                    self._start_waiting_track()
                return
            if self.stage == "waiting":
                if not c.overlay.waiting_ready:
                    raise ValueError(c.overlay.error or "选片等待页失去响应")
                if self.waiting_track and not self.waiting_track.playing(now):
                    self.stop_waiting_track()
                    self.message = "选片音频未能播放 · 等待页已静音，可继续投放片段"
                return
            if now - self.last_poll < (.045 if self.operation or self.loop or self.range_enabled else .12):
                return
            self.last_poll = now
            if self.operation:
                self._operation_tick(now)
                return
            if self.stage not in {"playing", "paused"}:
                return
            status, cursor = self._state()
            if status == "OBS_MEDIA_STATE_ENDED":
                self.position_ms = self.clip.duration * 1000
                if self.loop or self.range_enabled:
                    if not self._media_ended:
                        self._mark_ended()
                else:
                    self._waiting()
                return
            expected = "OBS_MEDIA_STATE_PAUSED" if self.paused else "OBS_MEDIA_STATE_PLAYING"
            if status != expected:
                raise ValueError("投放媒体意外停止或状态被更改")
            self.position_ms = float(cursor)
            self.position_at = c.clock()
            if not self.paused and (self.loop or self.range_enabled):
                lower, upper = self._bounds()
                lead = max(60, 110*self.speed)
                if cursor >= upper-lead:
                    if self.loop:
                        self._start_operation("range_seek", self._loop_target(), paused=False)
                    else:
                        self._start_operation("pause", cursor, paused=True)
                    return
            if self.paused or cursor > self.last_cursor:
                self.last_progress_at = now
            elif now - self.last_progress_at > 2.5:
                raise ValueError("投放进度停止推进")
            self.last_cursor = cursor
        except Exception as exc:
            c.log("review_failed", stage=self.stage, reason=str(exc))
            c.fail("手动复盘已停止：" + str(exc))

    def cancel(self, reason="已返回实时画面", *, animate=False):
        c, resume = self.c, self.resume_mode
        if not self.active:
            return
        self.revision += 1
        if (animate and not self.busy and c.overlay
                and c.current_scene in {c.cfg.live_scene, c.cfg.replay_scene}):
            self.stage = "returning"
            self.operation = None
            c._return_transition(reason=reason, resume_mode=resume, reset_buffer=resume == "auto")
        else:
            c.restore_live(reason, mode=resume)
            if resume == "auto":
                c.request_buffer_reset()
        c.log("review_closed", reason=reason)
