"""A verified, temporary still frame while the same replay changes speed.

Only an owned image source in the replay scene is touched. A new image must
render back as the captured opaque frame before the caller may reload media.
Construction is inert, and all bounded operations run on the control thread.
"""
from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path
import struct
import tempfile
import threading
import uuid

import cv2
import numpy as np

from .replay_badge import ReplayBadge
from .obs import OBSError


class HoldFrameError(RuntimeError):
    pass


class ReplayHoldFrame:
    COMPONENT = "replay_hold_frame_v1"
    SUFFIX = " · 复盘定格"
    MAX_PNG_BYTES = 8 * 1024 * 1024
    PNG_PREFIX = "data:image/png;base64,"

    def __init__(self, cfg, obs):
        self.cfg, self.obs = cfg, obs
        self.scene, self.media = cfg.replay_scene, cfg.media_input
        self.overlay_name = cfg.overlay_input
        available = 256 - len(self.SUFFIX)
        prefix = self.overlay_name
        if len(prefix) > available:
            digest = hashlib.sha256(prefix.encode("utf-8")).hexdigest()[:12]
            prefix = prefix[:available - 13] + "-" + digest
        self.input_name = prefix + self.SUFFIX
        self.badge_name = ReplayBadge.source_name(self.overlay_name)
        self._actions = threading.RLock()
        self._prepared = False
        self._visible = False
        self._pending: dict | None = None
        self._needs_cleanup = False
        self._selected = None
        self._source_uuid = None
        self._directory: Path | None = None
        self._files: set[Path] = set()
        self._current_file: Path | None = None
        self.error = ""

    @property
    def prepared(self):
        return self._prepared

    @property
    def needs_cleanup(self):
        return self._needs_cleanup or bool(self._files and not self._prepared)

    @property
    def ready(self):
        """Confirm this texture, not the old image still returned after update.

        The controller owns one fixed operation deadline across this wait and
        media loading. Polling never takes another media capture or resets it.
        """
        with self._actions:
            pending = self._pending
            if pending is None:
                return self._prepared and self._visible
            try:
                if self.obs.request("GetCurrentProgramScene")["currentProgramSceneName"] != self.scene:
                    raise HoldFrameError("当前已离开回放场景，已取消本次调速")
                source = self._source()
                if not source or source["inputSettings"].get("file") != str(pending["path"]):
                    raise HoldFrameError("复盘定格图片设置已变化，已取消本次调速")
                items = self.obs.request("GetSceneItemList", {"sceneName": self.scene})["sceneItems"]
                if not any(i.get("sceneItemId") == self._selected and i.get("sourceName") == self.input_name
                           for i in items):
                    raise HoldFrameError("复盘定格场景项已被移动或删除，已取消本次调速")
                try:
                    _, decoded = self._capture(self.input_name, pending["width"], pending["height"])
                except (HoldFrameError, OBSError):
                    # Image-source may momentarily have no texture/dimensions.
                    # Ownership and the exact new file were checked above.
                    return False
                if np.max(np.abs(decoded.astype(np.int16) - pending["pixels"].astype(np.int16))) > 2:
                    return False
                latest = self._source()
                if not latest or latest["inputSettings"].get("file") != str(pending["path"]):
                    raise HoldFrameError("复盘定格图片设置已变化，已取消本次调速")
                self._enable(self._selected, True)
                visible = self.obs.request("GetSceneItemList", {"sceneName": self.scene})["sceneItems"]
                self._verify_visible(visible)
                self._delete_files(keep=pending["path"])
                self._prepared = self._visible = True
                self._pending = None
                return True
            except Exception as exc:
                self._prepared = False
                self.hide()
                self.error = str(exc) if isinstance(exc, HoldFrameError) else "OBS 复盘定格确认失败，已取消本次调速"
                raise HoldFrameError(self.error) from None

    def _source(self):
        inputs = self.obs.request("GetInputList")["inputs"]
        source = next((s for s in inputs if s.get("inputName") == self.input_name), None)
        if source is None:
            return None
        settings = self.obs.request("GetInputSettings", {"inputName": self.input_name})["inputSettings"]
        if (source.get("unversionedInputKind", source.get("inputKind")) != "image_source"
                or settings.get("splatreplay_owned") is not True
                or settings.get("splatreplay_component") != self.COMPONENT):
            raise HoldFrameError("同名复盘定格源不是本回放助手创建的图片源，请更换墨汁转场源名称")
        if self._source_uuid and source.get("inputUuid") != self._source_uuid:
            raise HoldFrameError("复盘定格源已被替换，请停止后重新启用手动回放")
        return {**source, "inputSettings": settings}

    def _confined_items(self):
        scenes = {s["sceneName"] for s in self.obs.request("GetSceneList")["scenes"]}
        if self.scene not in scenes or self.input_name in scenes:
            raise HoldFrameError("找不到独立的回放场景，或复盘定格名称与场景重名")
        replay_items, groups = [], set()

        def inspect(items, direct_replay=False):
            for item in items:
                name = item.get("sourceName")
                if name == self.input_name and not direct_replay:
                    raise HoldFrameError("复盘定格源被放入其他场景或分组，请仅保留在回放场景中")
                if name == self.scene:
                    raise HoldFrameError("回放场景被嵌入其他场景，无法仅在回放时定格画面")
                if item.get("isGroup"):
                    groups.add(name)

        for scene in scenes:
            items = self.obs.request("GetSceneItemList", {"sceneName": scene})["sceneItems"]
            inspect(items, scene == self.scene)
            if scene == self.scene:
                replay_items = items
        groups.update(self.obs.request("GetGroupList")["groups"])
        visited = set()
        while groups - visited:
            name = next(iter(groups - visited))
            visited.add(name)
            inspect(self.obs.request("GetGroupSceneItemList", {"sceneName": name})["sceneItems"])
        return replay_items

    def _decode(self, result, width, height):
        text = result.get("imageData")
        if (not isinstance(text, str) or not text.startswith(self.PNG_PREFIX)
                or len(text) > len(self.PNG_PREFIX) + (self.MAX_PNG_BYTES + 2) // 3 * 4):
            raise HoldFrameError("复盘定格截图格式或大小无效")
        try:
            raw = base64.b64decode(text[len(self.PNG_PREFIX):], validate=True)
            if (len(raw) < 33 or len(raw) > self.MAX_PNG_BYTES or raw[:8] != b"\x89PNG\r\n\x1a\n"
                    or raw[12:16] != b"IHDR" or struct.unpack(">II", raw[16:24]) != (width, height)):
                raise ValueError("invalid PNG dimensions")
            pixels = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_UNCHANGED)
            if (pixels is None or pixels.dtype != np.uint8 or pixels.ndim != 3
                    or pixels.shape[:2] != (height, width) or pixels.shape[2] not in {3, 4}):
                raise ValueError("invalid pixels")
            if pixels.shape[2] == 4 and not np.all(pixels[:, :, 3] == 255):
                raise ValueError("not opaque")
        except (ValueError, TypeError, cv2.error, struct.error):
            raise HoldFrameError("复盘定格截图无法确认完整且不透明，已取消本次调速") from None
        return raw, pixels[:, :, :3]

    def _capture(self, source, width, height):
        result = self.obs.request("GetSourceScreenshot", {"sourceName": source, "imageFormat": "png",
                                  "imageWidth": width, "imageHeight": height})
        return self._decode(result, width, height)

    def _write(self, raw):
        if self._directory is None:
            private = self.cfg.path(self.cfg.data_dir) / "private"
            private.mkdir(parents=True, exist_ok=True, mode=0o700)
            private.chmod(0o700)
            runtime = private / "runtime"
            runtime.mkdir(exist_ok=True, mode=0o700)
            self._directory = Path(tempfile.mkdtemp(prefix="replay-hold-", dir=runtime))
        fd, temporary = tempfile.mkstemp(prefix=".capture-", suffix=".tmp", dir=self._directory)
        destination = self._directory / (uuid.uuid4().hex + ".png")
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
            os.replace(temporary, destination)
        finally:
            Path(temporary).unlink(missing_ok=True)
        self._files.add(destination)
        return destination

    def _delete_files(self, keep=None):
        for path in self._files - ({keep} if keep else set()):
            path.unlink(missing_ok=True)
            self._files.discard(path)
        if not self._files and self._directory is not None:
            self._directory.rmdir()
            self._directory = None

    def _enable(self, item_id, enabled):
        self.obs.request("SetSceneItemEnabled", {"sceneName": self.scene,
                         "sceneItemId": item_id, "sceneItemEnabled": enabled})

    def _place(self, items):
        if all("sceneItemIndex" in item for item in items):
            items = sorted(items, key=lambda item: item["sceneItemIndex"])
        others = [i for i in items if i["sceneItemId"] != self._selected]
        media_positions = [n for n, i in enumerate(others) if i.get("sourceName") == self.media
                           and i.get("sceneItemEnabled")]
        above = next((n for n, i in enumerate(others)
                      if i.get("sourceName") in {self.badge_name, self.overlay_name}), len(others))
        if not media_positions or max(media_positions) >= above:
            raise HoldFrameError("回放媒体与角标或墨汁层的顺序已改变，无法安全定格画面")
        self.obs.request("SetSceneItemIndex", {"sceneName": self.scene,
                         "sceneItemId": self._selected, "sceneItemIndex": above})

    def _verify_visible(self, items):
        if all("sceneItemIndex" in item for item in items):
            items = sorted(items, key=lambda item: item["sceneItemIndex"])
        selected = next((n for n, item in enumerate(items)
                         if item.get("sceneItemId") == self._selected
                         and item.get("sourceName") == self.input_name
                         and item.get("sceneItemEnabled") is True), None)
        copies = [i for i in items if i.get("sourceName") == self.input_name and i.get("sceneItemEnabled")]
        media = [n for n, i in enumerate(items) if i.get("sourceName") == self.media and i.get("sceneItemEnabled")]
        upper = [n for n, i in enumerate(items) if i.get("sourceName") in {self.badge_name, self.overlay_name}]
        if (selected is None or len(copies) != 1 or not media or max(media) >= selected
                or (upper and selected >= min(upper))):
            raise HoldFrameError("无法确认复盘定格已显示在正确层级，已取消本次调速")

    def begin(self):
        """Capture once and stage a hidden image; caller must await ready."""
        with self._actions:
            if self._needs_cleanup:
                raise HoldFrameError("上一张复盘定格尚未清除，请先恢复实时画面")
            if (not self.scene.strip() or self.scene == self.cfg.live_scene
                    or self.input_name in {self.media, self.cfg.source_name, self.cfg.live_scene}):
                raise HoldFrameError("复盘定格需要独立的回放场景与图片源")
            mutated = False
            self.error = ""
            try:
                if self.obs.request("GetCurrentProgramScene")["currentProgramSceneName"] != self.scene:
                    raise HoldFrameError("当前不在回放场景，已取消本次调速")
                status = self.obs.request("GetMediaInputStatus", {"inputName": self.media})
                if status.get("mediaState") != "OBS_MEDIA_STATE_PAUSED":
                    raise HoldFrameError("当前回放尚未确认暂停，不能定格调速")
                kinds = self.obs.request("GetInputKindList", {"unversioned": True})["inputKinds"]
                if "image_source" not in kinds:
                    raise HoldFrameError("当前 OBS 未提供图片源，无法保持调速时的画面")
                source = self._source()
                items = self._confined_items()
                direct = [i for i in items if i.get("sourceName") == self.input_name]
                if self._prepared and (source is None or not any(i["sceneItemId"] == self._selected for i in direct)):
                    raise HoldFrameError("复盘定格源已被移动或删除，请重新启用手动回放")
                if (self._prepared and source and self._current_file
                        and source["inputSettings"].get("file") != str(self._current_file)):
                    raise HoldFrameError("复盘定格图片设置已更改，请重新启用手动回放")
                video = self.obs.request("GetVideoSettings")
                width, height = video.get("baseWidth"), video.get("baseHeight")
                if type(width) is not int or type(height) is not int or not 16 <= width <= 16384 or not 16 <= height <= 16384:
                    raise HoldFrameError("OBS 画布尺寸无效，无法定格回放")
                ratio = min(1, 1920 / width, 1080 / height)
                capture_width, capture_height = max(1, round(width * ratio)), max(1, round(height * ratio))
                raw, pixels = self._capture(self.media, capture_width, capture_height)
                path = self._write(raw)
                settings = {"file": str(path), "unload": False, "splatreplay_owned": True,
                            "splatreplay_parent": self.cfg.overlay_input, "splatreplay_component": self.COMPONENT}
                mutated = self._needs_cleanup = True
                self._prepared = self._visible = False
                for item in direct:
                    self._enable(item["sceneItemId"], False)
                if source is None:
                    result = self.obs.request("CreateInput", {"sceneName": self.scene,
                        "inputName": self.input_name, "inputKind": "image_source",
                        "inputSettings": settings, "sceneItemEnabled": False})
                    self._selected, self._source_uuid = result["sceneItemId"], result.get("inputUuid")
                    items.append({"sourceName": self.input_name, "sceneItemId": self._selected,
                                  "sceneItemIndex": len(items)})
                else:
                    self._source_uuid = source.get("inputUuid")
                    self.obs.request("SetInputSettings", {"inputName": self.input_name,
                                     "inputSettings": settings, "overlay": True})
                    if direct:
                        self._selected = direct[-1]["sceneItemId"]
                    else:
                        result = self.obs.request("CreateSceneItem", {"sceneName": self.scene,
                            "sourceName": self.input_name, "sceneItemEnabled": False})
                        self._selected = result["sceneItemId"]
                        items.append({"sourceName": self.input_name, "sceneItemId": self._selected,
                                      "sceneItemIndex": len(items)})
                self._current_file = path
                self.obs.request("SetSceneItemTransform", {"sceneName": self.scene,
                    "sceneItemId": self._selected, "sceneItemTransform": {
                        "positionX": 0, "positionY": 0, "rotation": 0, "scaleX": 1, "scaleY": 1,
                        "alignment": 5, "boundsType": "OBS_BOUNDS_STRETCH", "boundsAlignment": 5,
                        "boundsWidth": width, "boundsHeight": height,
                        "cropLeft": 0, "cropRight": 0, "cropTop": 0, "cropBottom": 0}})
                self.obs.request("SetSceneItemBlendMode", {"sceneName": self.scene,
                                 "sceneItemId": self._selected, "sceneItemBlendMode": "OBS_BLEND_NORMAL"})
                self._place(items)
                self._pending = {"path": path, "pixels": pixels, "width": capture_width, "height": capture_height}
                # A cached texture may be immediately valid, but no synchronous
                # retry/wait is allowed when image-source still renders its old one.
                self.ready
            except Exception as exc:
                self._prepared = False
                if mutated:
                    self.hide()
                else:
                    try:
                        self._delete_files(keep=self._current_file)
                    except OSError:
                        self._needs_cleanup = True
                self.error = str(exc) if isinstance(exc, HoldFrameError) else "OBS 复盘定格失败，已取消本次调速"
                raise HoldFrameError(self.error) from None

    def hide(self):
        """Hide only owned direct replay items, retaining one reusable frame."""
        with self._actions:
            self._pending = None
            self._visible = False
            try:
                try:
                    source = self._source()
                except HoldFrameError:
                    # Before claiming this source, an unrelated name collision
                    # is not ours to hide. begin() will refuse to use it.
                    if not self._prepared and not self._needs_cleanup and not self._files:
                        return True
                    raise
                if source is not None:
                    self._needs_cleanup = True
                    self._source_uuid = source.get("inputUuid")
                    items = self.obs.request("GetSceneItemList", {"sceneName": self.scene})["sceneItems"]
                    ids = {i["sceneItemId"] for i in items if i.get("sourceName") == self.input_name}
                    for item_id in ids:
                        self._enable(item_id, False)
                    actual = self.obs.request("GetSceneItemList", {"sceneName": self.scene})["sceneItems"]
                    if any(i.get("sourceName") == self.input_name and i.get("sceneItemEnabled") for i in actual):
                        raise HoldFrameError("无法确认复盘定格已隐藏，请恢复实时游戏")
                self._needs_cleanup = False
                return True
            except Exception:
                self.error = "无法确认复盘定格已隐藏，请恢复实时游戏"
                return False

    def close(self):
        with self._actions:
            if not self.hide():
                return False
            try:
                if self._files:
                    source = self._source()
                    if source and source["inputSettings"].get("file") in {str(path) for path in self._files}:
                        self._needs_cleanup = True
                        self.obs.request("SetInputSettings", {"inputName": self.input_name,
                                         "inputSettings": {"file": ""}, "overlay": True})
                self._delete_files()
                self._prepared = self._needs_cleanup = False
                self._current_file = None
                return True
            except Exception:
                self.error = "复盘定格临时文件尚未清理，请稍后重试"
                return False
