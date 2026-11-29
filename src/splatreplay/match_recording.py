"""Optional ordinary OBS recording, independent of the replay buffer.

Only an acknowledged StartRecord grants ownership. All requests and media probing
run on one worker; tick/event/commit run on Runtime's control thread. OBS exposes
no recording-session identifier, so observed manual intervention revokes ownership
and an ambiguous start/stop is never retried as another StopRecord.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .archive_worker import ArchiveWorker
from .clips import Clip, FULL_MATCH_MAX_DURATION, readable
from .storage import organize_saved_media, StorageError


def recording_duration(path):
    """Probe a completed long recording without decoding it on the CV thread."""
    if not readable(path):
        raise ValueError("整局录像尚未完成写入或文件不可读")
    binary = shutil.which("ffprobe")
    if not binary:
        binary = next((p for p in ("/opt/homebrew/bin/ffprobe", "/usr/local/bin/ffprobe")
                       if Path(p).is_file()), None)
    if binary:
        result = subprocess.run([binary, "-v", "error", "-show_entries", "format=duration",
                                 "-of", "json", str(path)], capture_output=True, encoding="utf-8", errors="replace",
                                timeout=10, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        duration = float(json.loads(result.stdout)["format"]["duration"])
    else:
        # The application bundles imageio-ffmpeg; ffprobe is not bundled by that
        # package. Use the same validated metadata reader as sharing exports.
        from .share_export import probe_media
        duration = probe_media(path).duration
    if not math.isfinite(duration) or not 0 < duration <= FULL_MATCH_MAX_DURATION:
        raise ValueError("整局录像时长无效或超过两小时")
    return duration


@dataclass
class Recording:
    match_id: str
    source: str
    epoch: str
    requested_at: float
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    started_at: float | None = None
    stopped_at: float | None = None
    owns: bool = False
    acknowledged: bool = False
    revoked: bool = False
    starting: bool = True
    cancelled: bool = False
    stop_sent: bool = False
    stopped: bool = False
    uncertain: bool = False
    path: str = ""
    event_path: str = ""
    reason: str = ""
    last_duration: float = 0.
    last_checked_at: float = 0.
    stop_deadline: float | None = None
    finalizing: bool = False
    match_ended_at: float | None = None


class MatchRecorder:
    def __init__(self, cfg, client, journal, on_saved, *, clock=time.monotonic,
                 worker=None, probe=recording_duration):
        self.cfg, self.client, self.journal, self.on_saved = cfg, client, journal, on_saved
        self.clock, self.probe = clock, probe
        self.worker = worker or ArchiveWorker()
        self.lock = threading.Lock()
        self.session: Recording | None = None
        self.future = None
        self.job = ""
        self.seen_matches = set()
        self.next_poll = 0.
        self.closed = False
        self.message = ("整局录制已开启；启用自动后，从下一局登场开始"
                        if cfg.record_full_matches else "整局录制未启用")

    @property
    def ready(self):
        s = self.session
        # An already-running manual recording is never our playback gate.
        return not s or s.stopped or (not s.starting and not s.owns and not s.uncertain)

    @property
    def busy(self):
        return self.future is not None or not self.ready

    def snapshot(self):
        s = self.session
        return {"enabled": bool(self.cfg.record_full_matches), "message": self.message,
                "recording": bool(s and s.owns and not s.stopped),
                "ready": self.ready, "busy": self.busy,
                "end_point": self.cfg.full_record_end,
                "waiting_results": bool(s and s.match_ended_at is not None and not s.cancelled and not s.stopped),
                "match_id": s.match_id if s else None}

    def _submit(self, name, function, *args):
        self.job, self.future = name, self.worker.submit(function, *args)

    def _status(self):
        status = self.client().request("GetRecordStatus")
        if not isinstance(status.get("outputActive"), bool):
            raise ValueError("OBS 未返回有效的普通录制状态")
        return {**status, "_checked_at": self.clock()}

    def _start(self, s):
        try:
            status = self._status()
        except Exception as exc:
            return {"state": "failed", "error": "启动前查询失败：" + str(exc)}
        if status["outputActive"]:
            return {"state": "external"}
        with self.lock:
            if s.cancelled or self.closed or self.session is not s:
                return {"state": "cancelled"}
            s.started_at = self.clock()
        try:
            self.client().request("StartRecord")
        except Exception as exc:
            # A server refusal is definite. A transport timeout might have
            # started the output, but grants no permission to stop it.
            definite = getattr(exc, "code", None) is not None
            return {"state": "failed" if definite else "uncertain", "error": str(exc)}
        with self.lock:
            s.acknowledged = True
            if s.stopped:
                s.path = s.event_path
            # A STOPPED/PAUSED event during the request must not be overwritten
            # by a late successful response.
            if not s.stopped and not s.uncertain and not s.revoked:
                s.owns = True
        if s.revoked and s.uncertain:
            return {"state": "uncertain", "error": "启动期间普通录制被手动操作，归属未确认"}
        return {"state": "external" if s.revoked else "started"}

    def _same_output(self, s, status):
        if status.get("outputPaused"):
            return False
        duration = status.get("outputDuration")
        if not isinstance(duration, (int, float)) or not math.isfinite(duration):
            return False
        duration /= 1000
        checked_at = status.get("_checked_at", self.clock())
        # A lower timer reveals a stop/restart even if its events were lost.
        if duration + .75 < s.last_duration:
            return False
        if s.last_checked_at and duration + 1.5 < s.last_duration + checked_at - s.last_checked_at:
            return False
        # Reject an output which predates this successful StartRecord.
        return s.started_at is not None and duration <= checked_at - s.started_at + 2.

    def _stop(self, s):
        with self.lock:
            if s.stopped:
                return {"state": "stopped", "path": s.path}
            if not s.owns:
                return {"state": "external"}
        status = self._status()
        if not status["outputActive"]:
            return {"state": "stopped", "path": s.path}
        with self.lock:
            if s.stopped:
                return {"state": "stopped", "path": s.path}
            if not s.owns or s.stopped or self.session is not s or not self._same_output(s, status):
                return {"state": "external"}
            # Exactly one stop attempt. In particular, a timeout is not retried
            # against what may now be the user's new recording.
            s.stop_sent = True
        result = self.client().request("StopRecord")
        path = result.get("outputPath") or ""
        with self.lock:
            s.path = path or s.path
        # The response path does not replace inactive/STOPPED confirmation.
        return {"state": "stop_requested", "path": path}

    def _commit(self, s, duration):
        path = str(Path(s.path).expanduser().resolve())
        if path in self.journal.known_paths:
            raise ValueError("整局录像路径已登记，未重复归档")
        organization_error = ""
        try:
            path = str(organize_saved_media(self.cfg, path, s.match_id, s.id, full_match=True))
            s.path = path
        except (OSError, ValueError, StorageError) as exc:
            organization_error = str(exc)
            self.journal.event("media_organization_failed", clip_id=s.id, path=path, reason=organization_error)
        end = s.stopped_at if s.stopped_at is not None else self.clock()
        clip = Clip(id=s.id, candidate_id="full-" + s.id, match_id=s.match_id,
                    source=s.source, kind="full_match", count=0, event_times=[], confidence=1.,
                    requested_at=s.requested_at, completed_at=self.clock(),
                    estimated_start=end - duration, estimated_end=end,
                    path=path, duration=duration, reason=s.reason, source_epoch=s.epoch)
        self.journal.clip(clip)
        self.on_saved(clip)
        self.journal.event("full_record_saved", clip_id=clip.id, match_id=s.match_id,
                           duration=duration, path=path, reason=s.reason,
                           timing_note="起止位置由停止确认时刻和实际文件时长估计，不用于击杀事件校准")
        self.message = ("整局录像已存入回放资料库；分类归档未完成，文件仍在原位置"
                        if organization_error else "整局录像已存入回放资料库")

    def _release(self, s, message):
        with self.lock:
            s.owns, s.starting, s.uncertain = False, False, False
            s.stopped, s.path = False, ""
        self.message = message
        self.journal.event("full_record_released", match_id=s.match_id, reason=message)

    def _harvest(self):
        if self.future is None or not self.future.done():
            return
        future, job, s = self.future, self.job, self.session
        self.future, self.job = None, ""
        if s is None:
            return
        try:
            result = future.result()
            if job == "probe":
                self._commit(s, result)
                self.session = None
                return
            if job == "start":
                s.starting = False
            state = result.get("state") if job in {"start", "stop"} else "status"
            if state == "external":
                self._release(s, "OBS 正在手动录制或录制已被接管；本局整局录制已跳过")
            elif state == "cancelled":
                self._release(s, "整局录制启动已取消")
            elif state == "failed":
                self._release(s, "整局录制未能启动：" + result["error"])
            elif state == "uncertain":
                s.uncertain = True
                self.message = "整局录制启动结果未确认，已暂缓回放；请检查 OBS 普通录制状态"
            elif state == "started":
                ending = "个人成绩出现后" if self.cfg.full_record_end == "personal_results" else "比赛结束后"
                self.message = f"正在录制整局；{ending}保存，使用 OBS 当前录制设置"
                self.journal.event("full_record_started", match_id=s.match_id, at=s.started_at)
            elif state == "stopped":
                s.stopped, s.owns = True, False
                s.stopped_at = s.stopped_at or self.clock()
                s.path = result.get("path") or s.path
            elif state == "stop_requested":
                self.message = "整局录像正在结束写入，确认停止后开始赛后回放"
            elif state == "status":
                if not result["outputActive"]:
                    s.stopped, s.owns, s.uncertain = True, False, False
                    s.stopped_at = s.stopped_at or self.clock()
                elif s.owns:
                    if not self._same_output(s, result):
                        self._release(s, "普通录制已被手动暂停或重新开始；回放助手已交还控制，文件保留在 OBS 录制目录")
                    else:
                        s.last_duration = result["outputDuration"] / 1000
                        s.last_checked_at = result["_checked_at"]
            self.next_poll = self.clock() + .25 if s.stop_sent else self.clock() + 1.
        except Exception as exc:
            if job == "probe":
                self.message = "整局录像保留在 OBS 录制目录，但加入回放资料库失败：" + str(exc)
                self.session = None
            else:
                # A failed stop/readback cannot open the playback gate. The
                # following readbacks may confirm stopped; never repeat stop.
                s.starting = False
                s.uncertain = True
                self.next_poll = self.clock() + 1.
                self.message = "整局录制状态未确认，赛后回放已等待：" + str(exc)
            self.journal.event("full_record_failed", operation=job, match_id=s.match_id,
                               reason=self.message)

    def on_event(self, event):
        s = self.session
        if not s or s.started_at is None or event.received_at < s.started_at:
            return
        if event.name == "RecordFileChanged" and s.owns:
            s.reason = "OBS 已分段录制；此条仅为本局最后一个文件，其他分段保留在录制目录"
            return
        if event.name != "RecordStateChanged":
            return
        state = str(event.data.get("outputState", ""))
        with self.lock:
            if state == "OBS_WEBSOCKET_OUTPUT_STOPPED":
                was_ours = s.owns or s.starting or s.uncertain
                if not was_ours:
                    return
                if s.starting and not s.acknowledged:
                    # A stop may belong to a user recording immediately before
                    # our pending start. Do not let it open the replay gate or
                    # attribute its file until an inactive readback resolves it.
                    s.revoked, s.uncertain = True, True
                    return
                # A timed-out start has no proven ownership, even if a later
                # STOPPED event supplies a perfectly valid user's file.
                s.event_path = event.data.get("outputPath") or ""
                if s.acknowledged:
                    s.path = s.event_path or s.path
                s.stopped_at = event.received_at
                s.stopped, s.owns, s.uncertain = True, False, False
                if not s.cancelled:
                    s.reason = "整局录制被提前停止，仅保留实际录得部分"
            elif state == "OBS_WEBSOCKET_OUTPUT_PAUSED" and (s.owns or s.starting):
                s.owns, s.uncertain, s.revoked = False, not s.acknowledged, True
                # Pausing hands ownership to the user. A late Start response
                # cannot claim this session again.
                s.cancelled = True
                self.message = "普通录制已由你暂停；回放助手不再停止它，请在 OBS 手动结束录制"

    def cancel(self, reason):
        s = self.session
        if s and not s.cancelled:
            with self.lock:
                s.cancelled = True
                s.reason = reason

    def _end_cues(self, controller, s, now):
        """Only accept positive results evidence from this recording's match."""
        cues = []
        for event in getattr(controller, "events", ()):
            if (event.get("match_id") != s.match_id or event.get("source_epoch") != s.epoch
                    or event.get("source") != s.source):
                continue
            kind = "match_end" if event.get("type") == "match_ended" else event.get("kind")
            if event.get("type") not in {"match_ended", "detection"} or kind not in {
                    "match_end", "results_personal", "results_team", "results_exit", "results_skip", "lobby"}:
                continue
            if event.get("type") == "detection" and (event.get("uncertain") or event.get("confidence", 0) <= 0):
                continue
            at = event.get("at")
            if (isinstance(at, bool) or not isinstance(at, (int, float)) or not math.isfinite(at)
                    or not s.requested_at <= at <= now):
                continue
            cues.append((at, kind))
        return sorted(cues)

    def _results_tick(self, controller, s, now):
        if s.cancelled or s.stopped:
            return
        cues = self._end_cues(controller, s, now)
        ended = next((at for at, kind in cues if kind == "match_end"), None)
        if s.match_ended_at is None and (ended is not None or controller.phase in {"ended", "results", "lobby"}):
            # A phase alone can start the bounded fallback timer. It cannot
            # impersonate a personal-results observation and stop immediately.
            s.match_ended_at = ended if ended is not None else now
            if self.cfg.full_record_end == "personal_results":
                self.message = "比赛已结束，继续录制至个人成绩出现；等待期间不会投放回放"
                self.journal.event("full_record_waiting_results", match_id=s.match_id,
                                   source=s.source, source_epoch=s.epoch, at=now,
                                   deadline=s.match_ended_at + self.cfg.full_record_results_timeout_seconds)
        if s.match_ended_at is None:
            return
        reason, cue = "", ""
        later = {kind for at, kind in cues if at >= s.match_ended_at}
        if self.cfg.full_record_end == "match_end":
            cue = "match_end"
        elif "results_personal" in later:
            cue = "results_personal"
        elif later.intersection({"results_team", "results_exit", "results_skip", "lobby"}):
            cue = "results_fallback"
            reason = "个人成绩页未确认，已在后续结算或大厅提示处结束录制"
        elif now - s.match_ended_at >= self.cfg.full_record_results_timeout_seconds:
            cue = "results_timeout"
            reason = "等待个人成绩达到时限，已保存实际录得内容"
        if cue:
            self.cancel(reason)
            self.journal.event("full_record_stop_trigger", match_id=s.match_id,
                               source=s.source, source_epoch=s.epoch, at=now,
                               end_point=self.cfg.full_record_end, cue=cue, reason=reason)

    def tick(self, controller=None):
        self._harvest()
        s, now = self.session, self.clock()
        if s and controller is not None:
            if controller.match_id != s.match_id or controller.source_epoch != s.epoch:
                self.cancel("输入或对局已变化，仅保留实际录得部分")
            elif controller.mode not in {"auto", "replay"}:
                self.cancel("自动控制已停止，仅保留实际录得部分")
            elif getattr(controller, "next_match_pending", None) is not None:
                self.cancel("下一局已开始准备，已结束上一局录制")
            elif controller.current_scene != self.cfg.live_scene or controller.review.active:
                self.cancel("已离开实时游戏画面，仅保留实际录得部分")
            elif s.started_at is not None and now - s.started_at >= self.cfg.full_record_max_seconds:
                self.cancel("达到整局录制时长上限，仅保留实际录得部分")
            else:
                self._results_tick(controller, s, now)
        if s and self.future is None:
            if s.stopped:
                if s.path and not s.finalizing:
                    s.finalizing = True
                    self._submit("probe", self.probe, s.path)
                else:
                    self.message = "普通录制已停止；未收到文件路径，录像请在 OBS 录制目录查看"
                    self.session = None
            elif s.owns and s.cancelled and not s.stop_sent:
                s.stop_deadline = now + 12
                self._submit("stop", self._stop, s)
            elif (s.owns or s.uncertain) and now >= self.next_poll:
                self._submit("poll", self._status)
            elif self.ready:
                self.session = None
        if self.session and self.session.stop_deadline and now > self.session.stop_deadline and not self.ready:
            self.message = "整局录制停止尚未确认，已暂缓回放；请检查 OBS 是否仍在录制"
        if (controller is not None and not self.closed and self.session is None and self.future is None
                and self.cfg.record_full_matches and controller.mode == "auto"
                and self._fresh_start(controller, now) and controller.reliable
                and controller.current_scene == self.cfg.live_scene and not controller.transition
                and not controller.review.active and controller.match_id
                and controller.match_id not in self.seen_matches):
            self.seen_matches.add(controller.match_id)
            s = Recording(controller.match_id, self.cfg.source_name, controller.source_epoch, now)
            self.session = s
            self.message = "正在为本局启动普通录制"
            self._submit("start", self._start, s)
        if controller is not None:
            controller.recording_ready = self.ready

    def _fresh_start(self, controller, now):
        if controller.phase == "starting":
            return True
        if controller.phase != "in_match":
            return False
        # Controller completes the intro observation in the in_match phase.
        # A fallback intentionally waits intro_wait_seconds (normally 8) after
        # the recognized title before Controller confirms the new match. Its
        # original frame is already older than this 5-second *start* window.
        # Anchor that window to confirmation, while bounding the source-frame
        # age and still rejecting a mid-match HUD with no explicit start.
        max_delay = self.cfg.intro_wait_seconds + max(2., self.cfg.input_timeout)
        for event in reversed(getattr(controller, "events", ())):
            if (event.get("type") != "match_start" or event.get("match_id") != controller.match_id
                    or event.get("source_epoch") != controller.source_epoch):
                continue
            confirmed, observed = event.get("at"), event.get("observed_at")
            if (all(isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
                    for value in (confirmed, observed))
                    and 0 <= now-confirmed <= 5 and 0 <= confirmed-observed <= max_delay):
                return True
        return False

    def close(self, timeout=12.):
        """Bounded shutdown; caller keeps OBS connected until this returns."""
        self.closed = True
        self.cancel("回放助手关闭，仅保留实际录得部分")
        deadline = time.monotonic() + timeout
        while (self.session is not None or self.future is not None) and time.monotonic() < deadline:
            self.tick()
            if not self.client().connected and self.future is None:
                break
            if self.future is not None:
                try:
                    self.future.result(timeout=min(.05, max(0., deadline - time.monotonic())))
                except Exception:
                    pass
            else:
                time.sleep(.01)
        self.tick()
        complete = self.ready and self.future is None
        if not complete:
            self.message = "整局录制关闭未确认；请在 OBS 检查普通录制，现有文件未删除"
        self.worker.close(timeout=0.)
        return complete
