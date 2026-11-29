"""Present project-owned native OBS group members to the existing overlay controllers.

Game capture, replay media and scene switches always use the original OBS client.
Only this scoped client translates scene-item operations into group coordinates.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import time
import uuid

from .obs import OBSError


class SourceGroups:
    def __init__(self, cfg, obs):
        self.cfg, self.obs = cfg, obs
        self.path = cfg.path(cfg.data_dir) / "heartbeat.json"
        self.groups = {}
        self.uuids = {}

    def _command(self, action, **kwargs):
        nonce = uuid.uuid4().hex
        path = Path(str(self.path) + ".layout")
        temp = path.with_suffix(".layout." + nonce)
        message = {"id": nonce, "time": time.time(), "action": action, "live": self.cfg.live_scene,
                   "replay": self.cfg.replay_scene, "media": self.cfg.media_input, "overlay": self.cfg.overlay_input,
                   "enabled": True, **kwargs}
        try:
            with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as out:
                json.dump(message, out, ensure_ascii=False)
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
        deadline = time.monotonic() + 1.45
        while time.monotonic() < deadline:
            try:
                ack = json.loads(Path(str(path) + ".ack").read_text(encoding="utf-8"))
                if ack.get("id") == nonce:
                    path.unlink(missing_ok=True)
                    if ack.get("error"):
                        raise OBSError(str(ack["error"]))
                    return ack
            except (FileNotFoundError, ValueError):
                pass
            time.sleep(.025)
        raise OBSError("OBS 未确认整理转场分组，请在空闲时重新检查脚本")

    def prepare(self):
        self.groups.clear()
        self.uuids.clear()
        try:
            ack = json.loads(Path(str(self.path) + ".ack").read_text(encoding="utf-8"))
            if (not ack.get("capabilities", {}).get("source_groups")
                    or abs(time.time() - ack["updated_at"]) > 3
                    or any(ack.get(k) != getattr(self.cfg, k) for k in
                           ("live_scene", "replay_scene", "media_input", "overlay_input"))):
                return
        except (OSError, ValueError, TypeError, KeyError):
            return
        live_items = self.obs.request("GetSceneItemList", {"sceneName": self.cfg.live_scene}).get("sceneItems", [])
        if not any(row.get("sourceUuid") for row in live_items):
            # Older websocket builds cannot reliably address a renamed group's children.
            return
        reply = self._command("prepare")
        self.groups = {parent: reply[key] for parent, key in
                       ((self.cfg.live_scene, "live_group"), (self.cfg.replay_scene, "replay_group")) if reply.get(key)}
        self.uuids = {reply[key]: reply[key+"_uuid"] for key in ("live_group", "replay_group") if reply.get(key)}

    def _items(self, request, data):
        rows = self.obs.request(request, data)["sceneItems"]
        parent = data.get("sceneName")
        expected = self.groups.get(parent)
        flat = []
        found = False
        for item in sorted(rows, key=lambda row: row["sceneItemIndex"]):
            name = item["sourceName"]
            if name not in self.groups.values():
                flat.append(dict(item))
                continue
            if name != expected or not item.get("isGroup") or item.get("sourceUuid") != self.uuids[name] or found:
                raise OBSError("转场分组被引用在其他位置，请在向导中重新检查")
            if item.get("sceneItemEnabled") is not True:
                raise OBSError("OBS 中转场分组已隐藏，请打开该组的可见性")
            found = True
            children = self.obs.request("GetGroupSceneItemList", {"sceneUuid": self.uuids[name]})["sceneItems"]
            for child in sorted(children, key=lambda row: row["sceneItemIndex"]):
                # Child IDs are local to their group. Negative handles cannot
                # collide with root item IDs and never cross the wire.
                flat.append({**child, "sceneItemId": -1-child["sceneItemId"]})
        if expected and not found:
            raise OBSError("OBS 转场分组已移走或更名，请重新连接")
        for index, row in enumerate(flat):
            row["sceneItemIndex"] = index
        return {"sceneItems": flat}

    def request(self, request, data=None):
        if not self.groups:
            return self.obs.request(request, data)
        data = data or {}
        parent = data.get("sceneName")
        group = self.groups.get(parent)
        if request == "GetGroupList":
            groups = self.obs.request(request, data)["groups"]
            return {"groups": [name for name in groups if name not in self.groups.values()]}
        if request in {"GetGroupSceneItemList", "GetSceneItemList"}:
            return self._items(request, data)
        if group and request in {"CreateInput", "CreateSceneItem"}:
            if data.get("sceneItemEnabled") is not False:
                raise OBSError("加入转场分组前需要先隐藏新组件")
            result = self.obs.request(request, data)
            ack = self._command("add", parent=parent, item=result["sceneItemId"],
                                source=data.get("inputName") or data["sourceName"], group=group)
            return {**result, "sceneItemId": -1-ack["item"]}
        item = data.get("sceneItemId")
        if group and isinstance(item, int) and item < 0:
            translated = {**data, "sceneUuid": self.uuids[group], "sceneItemId": -1-item}
            del translated["sceneName"]
            if request == "SetSceneItemIndex":
                rows = self._items("GetSceneItemList", {"sceneName": parent})["sceneItems"]
                others = [r for r in rows if r["sceneItemId"] != item]
                translated["sceneItemIndex"] = sum(r["sceneItemId"] < 0 for r in others[:data["sceneItemIndex"]])
            return self.obs.request(request, translated)
        return self.obs.request(request, data)
