"""Prepared caption images on the same bounded lifetime as the ink overlay."""
from __future__ import annotations

import hashlib
import json

from .native_transition_assets import ASSET_DIR, theme_directory
from .replay_phrases import PHRASES
from .replay_badge import ReplayBadge


class TransitionCaption:
    COMPONENT = "transition_caption_v1"
    SUFFIX = " · 片段字幕"
    source_name = classmethod(ReplayBadge.source_name.__func__)

    def __init__(self, cfg, obs):
        self.cfg, self.obs = cfg, obs
        self.name = self.source_name(cfg.overlay_input)
        self.scenes = list(dict.fromkeys([cfg.live_scene, cfg.replay_scene]))
        self.items = {}
        self.assets = {}
        self.path = None
        self.visible = False
        self.uuid = None

    def _source(self):
        source = next((s for s in self.obs.request("GetInputList")["inputs"]
                       if s.get("inputName") == self.name), None)
        if source is None:
            return None
        values = self.obs.request("GetInputSettings", {"inputName": self.name})["inputSettings"]
        if (source.get("unversionedInputKind", source.get("inputKind")) != "image_source"
                or values.get("splatreplay_owned") is not True
                or values.get("splatreplay_component") != self.COMPONENT
                or values.get("splatreplay_parent") != self.cfg.overlay_input
                or self.uuid and source.get("inputUuid") != self.uuid):
            raise ValueError("同名片段字幕源已被替换或不属于本回放助手")
        return source, values

    def prepare(self, themes):
        for theme in themes:
            root = theme_directory(theme, ASSET_DIR)
            entries = json.loads((root / "manifest.json").read_text(encoding="utf-8"))["captions"]
            for phrases in PHRASES.values():
                for text in phrases:
                    item = entries[text]
                    path = root / item["file"]
                    if path.parent != root or hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
                        raise ValueError("片段字幕素材缺失或损坏")
                    self.assets[theme, text] = str(path.resolve())
        source = self._source()
        # A shared source must not be reused outside our two direct scenes.
        for scene in self.obs.request("GetSceneList")["scenes"]:
            name = scene["sceneName"]
            if name not in self.scenes and any(i.get("sourceName") == self.name for i in
                    self.obs.request("GetSceneItemList", {"sceneName": name})["sceneItems"]):
                raise ValueError("片段字幕被放入其他场景，请移除额外引用")
        for group in self.obs.request("GetGroupList")["groups"]:
            if any(i.get("sourceName") == self.name for i in
                   self.obs.request("GetGroupSceneItemList", {"sceneName": group})["sceneItems"]):
                raise ValueError("片段字幕被放入分组，请移除额外引用")
        video = self.obs.request("GetVideoSettings")
        self.path = next(iter(self.assets.values()))
        settings = {"file": self.path, "unload": False, "splatreplay_owned": True,
                    "splatreplay_component": self.COMPONENT, "splatreplay_parent": self.cfg.overlay_input}
        if source is None:
            created = self.obs.request("CreateInput", {"sceneName": self.scenes[0], "inputName": self.name,
                "inputKind": "image_source", "inputSettings": settings, "sceneItemEnabled": False})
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
            for item in ids:
                self.obs.request("SetSceneItemEnabled", {"sceneName": scene, "sceneItemId": item,
                                                         "sceneItemEnabled": False})
            self.obs.request("SetSceneItemTransform", {"sceneName": scene, "sceneItemId": ids[-1],
                "sceneItemTransform": {"positionX": 0, "positionY": 0, "scaleX": 1, "scaleY": 1,
                    "rotation": 0, "alignment": 5, "boundsType": "OBS_BOUNDS_STRETCH",
                    "boundsWidth": video["baseWidth"], "boundsHeight": video["baseHeight"],
                    "cropLeft": 0, "cropRight": 0, "cropTop": 0, "cropBottom": 0}})
        self.obs.request("SetInputSettings", {"inputName": self.name, "inputSettings": settings, "overlay": True})

    def select(self, theme, text):
        self.hide()
        if self._source() is None:
            raise ValueError("片段字幕源已被删除")
        self.path = self.assets[theme, text]
        self.obs.request("SetInputSettings", {"inputName": self.name,
            "inputSettings": {"file": self.path}, "overlay": True})

    def show(self):
        if self.visible:
            return
        source = self._source()
        if source is None or source[1].get("file") != self.path:
            raise ValueError("片段字幕源被更改")
        for scene, ids in self.items.items():
            items = self.obs.request("GetSceneItemList", {"sceneName": scene})["sceneItems"]
            if not any(i.get("sourceName") == self.name and i["sceneItemId"] == ids[-1] for i in items):
                raise ValueError("片段字幕场景项被更改")
            self.obs.request("SetSceneItemIndex", {"sceneName": scene, "sceneItemId": ids[-1],
                                                   "sceneItemIndex": len(items)-1})
            self.obs.request("SetSceneItemEnabled", {"sceneName": scene, "sceneItemId": ids[-1],
                                                     "sceneItemEnabled": True})
        self.visible = True

    def hide(self):
        # Revalidate ownership before touching an old ID after manual replacement.
        if self.items and self._source() is None:
            self.items.clear()
        for scene, ids in self.items.items():
            items = self.obs.request("GetSceneItemList", {"sceneName": scene})["sceneItems"]
            for item in ids:
                if any(i.get("sourceName") == self.name and i["sceneItemId"] == item for i in items):
                    self.obs.request("SetSceneItemEnabled", {"sceneName": scene, "sceneItemId": item,
                                                             "sceneItemEnabled": False})
        self.visible = False
        return True
