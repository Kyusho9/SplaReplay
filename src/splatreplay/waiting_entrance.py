"""A separate alpha entrance keeps the looping selection movie hidden until covered."""
import hashlib
import json
import secrets

from .native_transition_assets import ASSET_DIR, theme_directory
from .transition_caption import TransitionCaption
from .voice_bank import effective_sound_mode


class WaitingEntrance(TransitionCaption):
    COMPONENT = "waiting_entrance_v1"
    SUFFIX = " · 选片入场"

    def __init__(self, cfg, obs, clock):
        super().__init__(cfg, obs)
        self.clock = clock
        self.current = None

    def _source(self):
        source = next((s for s in self.obs.request("GetInputList")["inputs"]
                       if s.get("inputName") == self.name), None)
        if source is None:
            return None
        values = self.obs.request("GetInputSettings", {"inputName": self.name})["inputSettings"]
        if (source.get("unversionedInputKind", source.get("inputKind")) != "ffmpeg_source"
                or values.get("splatreplay_owned") is not True
                or values.get("splatreplay_component") != self.COMPONENT
                or values.get("splatreplay_parent") != self.cfg.overlay_input
                or self.uuid and source.get("inputUuid") != self.uuid):
            raise ValueError("同名选片入场源不属于本回放助手或已被替换")
        return source, values

    def _action(self, action):
        self.obs.request("TriggerMediaInputAction", {"inputName": self.name,
            "mediaAction": "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_" + action})

    def prepare(self, themes):
        for theme in themes:
            root = theme_directory(theme, ASSET_DIR)
            item = json.loads((root / "manifest.json").read_text(encoding="utf-8"))["waiting_entrance"]
            path = root / item["file"]
            if path.parent != root or hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
                raise ValueError("选片入场素材缺失或损坏")
            self.assets[theme] = str(path.resolve())
        source = self._source()
        for scene in self.obs.request("GetSceneList")["scenes"]:
            if scene["sceneName"] not in self.scenes and any(i.get("sourceName") == self.name for i in
                    self.obs.request("GetSceneItemList", {"sceneName": scene["sceneName"]})["sceneItems"]):
                raise ValueError("选片入场源被用于其他场景")
        for group in self.obs.request("GetGroupList")["groups"]:
            if any(i.get("sourceName") == self.name for i in
                   self.obs.request("GetGroupSceneItemList", {"sceneName": group})["sceneItems"]):
                raise ValueError("选片入场源被用于分组")
        settings = {"splatreplay_owned": True, "splatreplay_component": self.COMPONENT,
                    "splatreplay_parent": self.cfg.overlay_input, "is_local_file": True,
                    "local_file": next(iter(self.assets.values())), "looping": False,
                    "restart_on_activate": False, "close_when_inactive": False,
                    # Unlike the looping page, this source ends on solid ink.
                    # Clear its stopped texture so a repeated fixed palette
                    # cannot flash the previous opaque frame before RESTART.
                    "clear_on_media_end": True, "speed_percent": 100, "hw_decode": False}
        if source is None:
            created = self.obs.request("CreateInput", {"sceneName": self.scenes[0], "inputName": self.name,
                "inputKind": "ffmpeg_source", "inputSettings": settings, "sceneItemEnabled": False})
            self.uuid = created.get("inputUuid")
        else:
            self.uuid = source[0].get("inputUuid")
        video = self.obs.request("GetVideoSettings")
        for scene in self.scenes:
            items = self.obs.request("GetSceneItemList", {"sceneName": scene})["sceneItems"]
            ids = [i["sceneItemId"] for i in items if i.get("sourceName") == self.name]
            if not ids:
                ids = [self.obs.request("CreateSceneItem", {"sceneName": scene, "sourceName": self.name,
                                                          "sceneItemEnabled": False})["sceneItemId"]]
            self.items[scene] = ids
            for item in ids:
                self.obs.request("SetSceneItemEnabled", {"sceneName": scene, "sceneItemId": item,
                                                         "sceneItemEnabled": False})
            self.obs.request("SetSceneItemTransform", {"sceneName": scene, "sceneItemId": ids[-1],
                "sceneItemTransform": {"positionX": 0, "positionY": 0, "scaleX": 1, "scaleY": 1,
                    "rotation": 0, "alignment": 5, "boundsType": "OBS_BOUNDS_STRETCH",
                    "boundsWidth": video["baseWidth"], "boundsHeight": video["baseHeight"],
                    "cropLeft": 0, "cropRight": 0, "cropTop": 0, "cropBottom": 0}})
        self.obs.request("SetInputSettings", {"inputName": self.name, "inputSettings": settings, "overlay": True})
        self.obs.request("SetInputMute", {"inputName": self.name, "inputMuted": True})
        self.obs.request("SetInputAudioTracks", {"inputName": self.name,
                                                "inputAudioTracks": {str(n): True for n in range(1, 7)}})
        monitor = "OBS_MONITORING_TYPE_MONITOR_AND_OUTPUT" if self.cfg.transition_sound_monitor else "OBS_MONITORING_TYPE_NONE"
        self.obs.request("SetInputAudioMonitorType", {"inputName": self.name, "monitorType": monitor})
        self._action("STOP")

    def begin(self, theme):
        self.hide()
        if self._source() is None:
            raise ValueError("选片入场源已被删除")
        token = secrets.token_urlsafe(16)
        self.path = self.assets[theme]
        self.current = {"token": token, "last": -1, "advances": 0, "started": self.clock(), "retries": 0}
        self.obs.request("SetInputVolume", {"inputName": self.name,
                                             "inputVolumeMul": self.cfg.transition_sound_volume})
        self.obs.request("SetInputMute", {"inputName": self.name,
            "inputMuted": not (self.cfg.transition_sound_enabled
                                and effective_sound_mode(self.cfg) == "builtin")})
        self.obs.request("SetInputSettings", {"inputName": self.name, "inputSettings": {
            "local_file": self.path, "splatreplay_animation_token": token}, "overlay": True})
        for scene, ids in self.items.items():
            items = self.obs.request("GetSceneItemList", {"sceneName": scene})["sceneItems"]
            self.obs.request("SetSceneItemIndex", {"sceneName": scene, "sceneItemId": ids[-1], "sceneItemIndex": len(items)-1})
            self.obs.request("SetSceneItemEnabled", {"sceneName": scene, "sceneItemId": ids[-1], "sceneItemEnabled": True})
        self._action("RESTART")
        self.visible = True

    @property
    def ready(self):
        current = self.current
        if not current:
            return False
        source = self._source()
        if (source is None or source[1].get("local_file") != self.path
                or source[1].get("splatreplay_animation_token") != current["token"]
                or source[1].get("looping") is not False or source[1].get("speed_percent") != 100
                or source[1].get("clear_on_media_end") is not True
                or source[1].get("is_local_file") is not True
                or source[1].get("close_when_inactive") is not False
                or source[1].get("restart_on_activate") is not False):
            raise ValueError("选片入场源设置发生变化")
        status = self.obs.request("GetMediaInputStatus", {"inputName": self.name})
        state, cursor = status.get("mediaState"), status.get("mediaCursor")
        if state == "OBS_MEDIA_STATE_PLAYING" and isinstance(cursor, (float, int)):
            if current["last"] < 0:
                if cursor <= 600:
                    current["last"] = cursor
            elif cursor < current["last"]:
                current.update(last=cursor, advances=0)
            elif cursor > current["last"]:
                current["advances"] += 1
                current["last"] = cursor
            return current["advances"] >= 2 and 800 <= cursor < 2000
        if state in {"OBS_MEDIA_STATE_ENDED", "OBS_MEDIA_STATE_STOPPED"} and current["retries"] == 0:
            current.update(retries=1, last=-1, advances=0)
            self._action("RESTART")
        return False

    def hide(self):
        super().hide()
        if self.items:
            self.obs.request("SetInputMute", {"inputName": self.name, "inputMuted": True})
            self._action("STOP")
        self.current = None
        return True
