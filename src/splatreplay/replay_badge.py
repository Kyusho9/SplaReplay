"""Owned, transparent replay label confined to the configured replay scene.

Preparation is an authorized setup operation. It leaves the image hidden; the
controller shows it while covered, before revealing a replay. It never appears
on the live scene and never needs a browser source or an audio channel.
"""
from __future__ import annotations

import hashlib
import threading

from .native_transition_assets import load_badge
from .visual_themes import DEFAULT_THEME


class BadgeError(RuntimeError):
    pass


def replay_badge_bounds(width: float, height: float) -> tuple[float, float, float, float]:
    """Upper-left image frame (x, y, width, height) shared by OBS and its local example."""
    scale = min(width / 1280, height / 720)
    return 24 * scale, 24 * scale, 180 * scale, 90 * scale


class ReplayBadge:
    COMPONENT = "replay_badge_v1"
    SUFFIX = " · 回放角标"

    def __init__(self, cfg, obs):
        self.cfg, self.obs = cfg, obs
        # Freeze routing so cleanup cannot affect a newly edited mapping.
        self.scene = cfg.replay_scene
        self.overlay_name = cfg.overlay_input
        self.input_name = self.source_name(cfg.overlay_input)
        self._actions = threading.RLock()
        self._prepared = False
        self._needs_cleanup = False
        self._selected: int | None = None
        self._items: set[int] = set()
        self._source_uuid: str | None = None
        self._asset_path: str | None = None
        self.theme_id = DEFAULT_THEME
        self.error = ""

    @classmethod
    def source_name(cls, overlay_name: str) -> str:
        """Keep normal names readable and long names distinct within OBS limits."""
        available = 256 - len(cls.SUFFIX)
        if len(overlay_name) > available:
            digest = hashlib.sha256(overlay_name.encode("utf-8")).hexdigest()[:12]
            overlay_name = overlay_name[:available - len(digest) - 1] + "-" + digest
        return overlay_name + cls.SUFFIX

    @property
    def prepared(self) -> bool:
        return self._prepared

    @property
    def ready(self) -> bool:
        # Images have no browser readiness handshake. Asset hash, source kind,
        # ownership and scene placement are verified before setting this flag.
        return self._prepared

    @property
    def needs_cleanup(self) -> bool:
        """Keep failed cleanup retryable even after readiness is invalidated."""
        return self._needs_cleanup

    def _source(self) -> dict | None:
        inputs = self.obs.request("GetInputList")["inputs"]
        source = next((i for i in inputs if i.get("inputName") == self.input_name), None)
        if source is None:
            return None
        settings = self.obs.request("GetInputSettings", {"inputName": self.input_name})
        kind = source.get("unversionedInputKind", source.get("inputKind"))
        values = settings.get("inputSettings", {})
        if (kind != "image_source" or values.get("splatreplay_owned") is not True
                or values.get("splatreplay_component") != self.COMPONENT):
            raise BadgeError("同名回放角标不是本程序创建的图片源，请更换墨汁转场源名称")
        if self._source_uuid and source.get("inputUuid") != self._source_uuid:
            raise BadgeError("回放角标源已被替换，请停止后重新启用自动或选片")
        return {**source, "inputSettings": values}

    def _replay_items(self) -> list[dict]:
        return self.obs.request("GetSceneItemList", {"sceneName": self.scene})["sceneItems"]

    def _confined_items(self) -> list[dict]:
        """Reject nested or foreign-scene reuse before mutating a shared source."""
        scenes = self.obs.request("GetSceneList")["scenes"]
        names = {s["sceneName"] for s in scenes}
        if self.scene not in names or self.input_name in names:
            raise BadgeError("找不到独立的回放场景，或角标名称与场景重名")
        replay_items = []
        groups: set[str] = set()

        def inspect(items: list[dict], *, direct_replay: bool) -> None:
            for item in items:
                name = item.get("sourceName")
                if name == self.input_name and not direct_replay:
                    raise BadgeError("回放角标被放入其他场景或分组，请仅保留在回放场景中")
                if name == self.scene:
                    raise BadgeError("回放场景被嵌入其他场景或分组，无法保证角标只在回放时显示")
                if item.get("isGroup"):
                    groups.add(name)

        for name in names:
            items = self.obs.request("GetSceneItemList", {"sceneName": name})["sceneItems"]
            inspect(items, direct_replay=name == self.scene)
            if name == self.scene:
                replay_items = items
        # Include unattached groups: editing their shared source would still
        # change a user-maintained container even when it is not on air.
        groups.update(self.obs.request("GetGroupList")["groups"])
        visited: set[str] = set()
        while groups - visited:
            name = next(iter(groups - visited))
            visited.add(name)
            items = self.obs.request("GetGroupSceneItemList", {"sceneName": name})["sceneItems"]
            inspect(items, direct_replay=False)
        return replay_items

    def _settings(self, theme_id: str) -> dict:
        try:
            path = load_badge(theme_id)
        except (OSError, ValueError, KeyError) as exc:
            raise BadgeError("回放角标图片缺失或损坏，请重新生成本项目的动画素材") from exc
        return {"file": str(path), "unload": False, "splatreplay_owned": True,
                "splatreplay_parent": self.cfg.overlay_input, "splatreplay_component": self.COMPONENT, "splatreplay_theme": theme_id}

    def _order_below_overlay(self, items: list[dict]) -> None:
        # OBS indices count bottom to top. Remove our item before computing its
        # insertion index, otherwise moving an already lower item can cover ink.
        if all("sceneItemIndex" in i for i in items):
            items = sorted(items, key=lambda i: i["sceneItemIndex"])
        others = [i for i in items if i["sceneItemId"] != self._selected]
        index = next((n for n, i in enumerate(others) if i.get("sourceName") == self.overlay_name),
                     len(others))
        self.obs.request("SetSceneItemIndex", {"sceneName": self.scene,
                         "sceneItemId": self._selected, "sceneItemIndex": index})

    def _enable(self, item_id: int, enabled: bool) -> None:
        self.obs.request("SetSceneItemEnabled", {"sceneName": self.scene,
                         "sceneItemId": item_id, "sceneItemEnabled": enabled})

    def prepare(self, theme_id: str = DEFAULT_THEME) -> None:
        """Create or refresh our hidden image only after explicit authorization."""
        with self._actions:
            if not self.cfg.replay_badge_enabled:
                self._prepared = False
                if not self.hide():
                    raise BadgeError(self.error)
                return
            if self._prepared:
                self.set_theme(theme_id)
                return
            if (not self.scene.strip() or self.scene == self.cfg.live_scene
                    or not self.overlay_name.strip()
                    or self.input_name in {self.cfg.source_name, self.cfg.media_input, self.cfg.live_scene}):
                raise BadgeError("回放角标需要独立的回放场景和源名称")
            self.error = ""
            mutated = False
            try:
                settings = self._settings(theme_id)
                kinds = self.obs.request("GetInputKindList", {"unversioned": True})["inputKinds"]
                if "image_source" not in kinds:
                    raise BadgeError("当前 OBS 未提供图片源，无法显示回放角标")
                source = self._source()
                items = self._confined_items()
                video = self.obs.request("GetVideoSettings")
                width, height = video.get("baseWidth"), video.get("baseHeight")
                if (type(width) is not int or type(height) is not int
                        or not 16 <= width <= 16384 or not 16 <= height <= 16384):
                    raise BadgeError("OBS 基础画布尺寸无效，无法放置回放角标")
                x, y, badge_width, badge_height = replay_badge_bounds(width, height)
                self._items = {i["sceneItemId"] for i in items if i.get("sourceName") == self.input_name}
                mutated = True
                # A timed-out request may still have taken effect in OBS.
                self._needs_cleanup = True
                if source is None:
                    result = self.obs.request("CreateInput", {
                        "sceneName": self.scene, "inputName": self.input_name, "inputKind": "image_source",
                        "inputSettings": settings, "sceneItemEnabled": False,
                    })
                    item_id = result["sceneItemId"]
                    self._source_uuid = result.get("inputUuid")
                    self._items.add(item_id)
                    items.append({"sourceName": self.input_name, "sceneItemId": item_id,
                                  "sceneItemIndex": len(items)})
                else:
                    self._source_uuid = source.get("inputUuid")
                    for item_id in self._items:
                        self._enable(item_id, False)
                    self.obs.request("SetInputSettings", {"inputName": self.input_name,
                                     "inputSettings": settings, "overlay": True})
                    if not self._items:
                        result = self.obs.request("CreateSceneItem", {"sceneName": self.scene,
                            "sourceName": self.input_name, "sceneItemEnabled": False})
                        self._items.add(result["sceneItemId"])
                        items.append({"sourceName": self.input_name, "sceneItemId": result["sceneItemId"],
                                      "sceneItemIndex": len(items)})
                self._selected = next(i["sceneItemId"] for i in reversed(items)
                                      if i.get("sourceName") == self.input_name)
                self.obs.request("SetSceneItemTransform", {
                    "sceneName": self.scene, "sceneItemId": self._selected, "sceneItemTransform": {
                        "positionX": x, "positionY": y, "rotation": 0,
                        "scaleX": 1, "scaleY": 1, "alignment": 5,
                        "boundsType": "OBS_BOUNDS_SCALE_INNER", "boundsAlignment": 5,
                        "boundsWidth": badge_width, "boundsHeight": badge_height,
                        "cropLeft": 0, "cropRight": 0, "cropTop": 0, "cropBottom": 0,
                    }})
                self.obs.request("SetSceneItemBlendMode", {"sceneName": self.scene,
                                 "sceneItemId": self._selected, "sceneItemBlendMode": "OBS_BLEND_NORMAL"})
                self._order_below_overlay(items)
                self.theme_id = theme_id
                self._asset_path = settings["file"]
                self._prepared = True
            except Exception as exc:
                self._prepared = False
                if mutated:
                    self.hide()
                self.error = str(exc) if isinstance(exc, BadgeError) else "OBS 回放角标准备失败，请检查连接和回放场景"
                raise BadgeError(self.error) from exc

    def _validated_items(self) -> list[dict]:
        if not self._prepared or not self.cfg.replay_badge_enabled:
            raise BadgeError("回放角标尚未准备，请重新启用自动或选片")
        source = self._source()
        if source is None:
            raise BadgeError("回放角标源已被删除，请停止后重新启用自动或选片")
        if source["inputSettings"].get("file") != self._asset_path:
            raise BadgeError("回放角标图片设置已更改，请停止后重新启用自动或选片")
        items = self._confined_items()
        direct = {i["sceneItemId"] for i in items if i.get("sourceName") == self.input_name}
        if self._selected not in direct:
            raise BadgeError("回放角标已被移动或删除，请停止后重新启用自动或选片")
        self._items.update(direct)
        return items

    def _failed(self, exc: Exception) -> BadgeError:
        self._prepared = False
        self.hide()
        self.error = str(exc) if isinstance(exc, BadgeError) else "OBS 回放角标更新失败，请检查连接和回放场景"
        return BadgeError(self.error)

    def set_theme(self, theme_id: str) -> None:
        """Refresh artwork while covered without changing item visibility."""
        with self._actions:
            try:
                self._validated_items()
                if theme_id == self.theme_id:
                    return
                settings = self._settings(theme_id)
                self.obs.request("SetInputSettings", {"inputName": self.input_name,
                                 "inputSettings": settings, "overlay": True})
                self.theme_id = theme_id
                self._asset_path = settings["file"]
            except Exception as exc:
                raise self._failed(exc) from exc

    def show(self) -> None:
        with self._actions:
            try:
                items = self._validated_items()
                self._needs_cleanup = True
                for item_id in self._items - {self._selected}:
                    if any(i["sceneItemId"] == item_id and i.get("sourceName") == self.input_name for i in items):
                        self._enable(item_id, False)
                self._order_below_overlay(items)
                self._enable(self._selected, True)
            except Exception as exc:
                raise self._failed(exc) from exc

    def hide(self) -> bool:
        """Hide direct owned replay items only; never change nested/other scenes."""
        with self._actions:
            try:
                try:
                    source = self._source()
                except BadgeError:
                    # A disabled/never-prepared component has no claim over an
                    # unrelated name collision, and nothing of its own to hide.
                    if not self._items and not self._prepared and not self._needs_cleanup:
                        return True
                    raise
                if source is None:
                    self._needs_cleanup = False
                    return True
                self._needs_cleanup = True
                items = self._replay_items()
                for item in items:
                    if item.get("sourceName") == self.input_name:
                        self._items.add(item["sceneItemId"])
                        self._enable(item["sceneItemId"], False)
                self._needs_cleanup = False
                return True
            except Exception as exc:
                self.error = str(exc) if isinstance(exc, BadgeError) else "无法确认回放角标已隐藏，请检查 OBS 连接"
                return False

    def close(self) -> bool:
        with self._actions:
            hidden = self.hide()
            self._prepared = False
            return hidden
