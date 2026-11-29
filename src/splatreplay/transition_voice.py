"""A bounded, owned OBS audio source for locally supplied transition voices."""
from __future__ import annotations

import secrets

from .transition_caption import TransitionCaption
from .voice_bank import bundled_voice_bank, choose_voice, pack_sound_bank, pack_sound_folder, prepare_voice_bank


class OwnedAudioSource(TransitionCaption):
    def _source(self):
        source = next((s for s in self.obs.request("GetInputList")["inputs"]
                       if s.get("inputName") == self.name), None)
        if source is None:
            return None
        settings = self.obs.request("GetInputSettings", {"inputName": self.name})["inputSettings"]
        if (source.get("unversionedInputKind", source.get("inputKind")) != "ffmpeg_source"
                or settings.get("splatreplay_owned") is not True
                or settings.get("splatreplay_component") != self.COMPONENT
                or settings.get("splatreplay_parent") != self.cfg.overlay_input
                or self.uuid and source.get("inputUuid") != self.uuid):
            raise ValueError(f"同名{self.LABEL}源不属于本回放助手或已被替换")
        return source, settings

    def _action(self, action):
        self.obs.request("TriggerMediaInputAction", {"inputName": self.name,
            "mediaAction": "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_" + action})

    def checked_source(self):
        source = self._source()
        for scene in self.obs.request("GetSceneList")["scenes"]:
            if scene["sceneName"] not in self.scenes and any(i.get("sourceName") == self.name for i in
                    self.obs.request("GetSceneItemList", {"sceneName": scene["sceneName"]})["sceneItems"]):
                raise ValueError(f"{self.LABEL}源被用于其他场景，请移除额外引用")
        for group in self.obs.request("GetGroupList")["groups"]:
            if any(i.get("sourceName") == self.name for i in
                   self.obs.request("GetGroupSceneItemList", {"sceneName": group})["sceneItems"]):
                raise ValueError(f"{self.LABEL}源被用于分组，请移除额外引用")
        return source

    def prepare_source(self, source, *, loop=False):
        settings = {"splatreplay_owned": True, "splatreplay_component": self.COMPONENT,
                    "splatreplay_parent": self.cfg.overlay_input, "is_local_file": True,
                    "local_file": "", "looping": loop, "restart_on_activate": False,
                    "close_when_inactive": loop, "clear_on_media_end": True,
                    "speed_percent": 100, "hw_decode": False}
        if source is None:
            created = self.obs.request("CreateInput", {"sceneName": self.scenes[0], "inputName": self.name,
                "inputKind": "ffmpeg_source", "inputSettings": settings, "sceneItemEnabled": False})
            self.uuid = created.get("inputUuid")
        else:
            self.uuid = source[0].get("inputUuid")
        for scene in self.scenes:
            items = self.obs.request("GetSceneItemList", {"sceneName": scene})["sceneItems"]
            ids = [i["sceneItemId"] for i in items if i.get("sourceName") == self.name]
            if not ids:
                ids = [self.obs.request("CreateSceneItem", {"sceneName": scene, "sourceName": self.name,
                                                          "sceneItemEnabled": False})["sceneItemId"]]
            self.items[scene] = ids
        self.hide()
        self.obs.request("SetInputSettings", {"inputName": self.name, "inputSettings": settings, "overlay": True})
        tracks = {str(n): True for n in range(1, 7)}
        monitor = "OBS_MONITORING_TYPE_MONITOR_AND_OUTPUT" if self.cfg.transition_sound_monitor else "OBS_MONITORING_TYPE_NONE"
        identity = {"inputName": self.name}
        self.obs.request("SetInputAudioTracks", {**identity, "inputAudioTracks": tracks})
        self.obs.request("SetInputAudioMonitorType", {**identity, "monitorType": monitor})
        if (self.obs.request("GetInputAudioTracks", identity).get("inputAudioTracks") != tracks
                or self.obs.request("GetInputAudioMonitorType", identity).get("monitorType") != monitor):
            raise ValueError(f"{self.LABEL}的输出音轨或本机监听未得到确认")

    def hide(self):
        super().hide()
        if self.items:
            self.obs.request("SetInputMute", {"inputName": self.name, "inputMuted": True})
            self._action("STOP")
        return True


class TransitionVoice(OwnedAudioSource):
    LABEL = "随机语音"
    COMPONENT = "transition_voice_v1"
    SUFFIX = " · 随机语音"

    def __init__(self, cfg, obs, clock):
        super().__init__(cfg, obs)
        self.clock = clock
        self.clips = []
        self.previous = None
        self.current = None
        self.last_clip = None

    def prepare(self):
        source = self.checked_source()
        self.clips = []
        if self.cfg.transition_sound_mode == "pack":
            self.clips = pack_sound_bank(pack_sound_folder(self.cfg))
            if not self.clips:
                raise ValueError("美化包里的转场音效不可读，请重新导入美化包")
        elif self.cfg.transition_sound_mode == "voices" and self.cfg.transition_voice_dir:
            try:
                self.clips = prepare_voice_bank(self.cfg.path(self.cfg.transition_voice_dir),
                    self.cfg.path(self.cfg.data_dir) / "private" / "runtime" / "transition-voices")
            except (ValueError, OSError):
                # A legacy library can be on a disconnected drive or another Mac.
                pass
        if not self.clips:
            self.clips = bundled_voice_bank()
        self.prepare_source(source)

    def play(self):
        self.hide()
        if self._source() is None:
            raise ValueError("随机语音源已被删除")
        clip = choose_voice(self.clips, self.previous)
        self.previous, self.last_clip = clip.path, clip
        token = secrets.token_urlsafe(16)
        self.current = {"clip": clip, "token": token, "started": self.clock(),
                        "seen_playing": False, "retries": 0}
        identity = {"inputName": self.name}
        self.obs.request("SetInputVolume", {**identity, "inputVolumeMul": self.cfg.transition_sound_volume})
        self.obs.request("SetInputMute", {**identity, "inputMuted": False})
        # Activate the dedicated audio-only source before opening the new file;
        # short audio must not be decoded while an inactive item discards it.
        for scene, ids in self.items.items():
            items = self.obs.request("GetSceneItemList", {"sceneName": scene})["sceneItems"]
            if not any(i.get("sourceName") == self.name and i["sceneItemId"] == ids[-1] for i in items):
                raise ValueError("随机语音场景项已变化")
            self.obs.request("SetSceneItemEnabled", {"sceneName": scene, "sceneItemId": ids[-1], "sceneItemEnabled": True})
        self.obs.request("SetInputSettings", {**identity, "inputSettings": {
            "local_file": str(clip.path), "splatreplay_voice_token": token}, "overlay": True})
        self._action("RESTART")
        self.visible = True
        return clip

    def tick(self):
        if not self.current:
            return
        current = self.current
        if self.clock()-current["started"] >= 1.65:
            self.hide()
            return
        source = self._source()
        if (source is None or source[1].get("local_file") != str(current["clip"].path)
                or source[1].get("splatreplay_voice_token") != current["token"]
                or source[1].get("looping") is not False or source[1].get("speed_percent") != 100):
            raise ValueError("随机语音设置已变化")
        status = self.obs.request("GetMediaInputStatus", {"inputName": self.name}).get("mediaState")
        if status == "OBS_MEDIA_STATE_ERROR":
            raise ValueError("OBS 无法播放所选转场语音")
        if status == "OBS_MEDIA_STATE_PLAYING":
            current["seen_playing"] = True
        elif status == "OBS_MEDIA_STATE_STOPPED" and not current["seen_playing"] and current["retries"] == 0:
            current["retries"] = 1
            self._action("RESTART")
        # Natural EOF is final even if the clip finished before a status poll.
        # Never retry EOF and accidentally say the same cue twice.
        # Leave natural EOF unmuted until the overlay finishes, so queued mixer
        # samples can drain. The independent timer still bounds a stuck source.

    def hide(self):
        result = super().hide()
        self.current = None
        return result
