"""OBS 5.x requests and events on ONE authenticated connection.

A dedicated reader preserves event ordering and handles events that precede their
request response. No request logs or exception messages contain authentication data.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import queue
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any

from websockets.sync.client import connect


class OBSError(RuntimeError):
    def __init__(self, message: str, *, request_name: str | None = None, code: int | None = None):
        super().__init__(message)
        self.request_name = request_name
        self.code = code


@dataclass(frozen=True)
class OBSEvent:
    name: str
    data: dict
    received_at: float
    sequence: int


class OBSClient:
    def __init__(self, host="127.0.0.1", port=4455, password: str | None = None, timeout=3.0,
                 *, event_subscriptions=None):
        self.host, self.port = host, port
        self._password = password if password is not None else os.environ.get("OBS_WEBSOCKET_PASSWORD", "")
        self.timeout = timeout
        self.event_subscriptions = (1 | 2 | 4 | 8 | 64 | 128 | 256
                                    if event_subscriptions is None else event_subscriptions)
        self.events: queue.Queue[OBSEvent] = queue.Queue(maxsize=2048)
        self._pending: dict[str, queue.Queue] = {}
        self._lock = threading.Lock()
        self._socket = None
        self._thread = None
        self.connected = False
        self._sequence = 0

    def connect(self) -> None:
        host = f"[{self.host}]" if ":" in self.host else self.host
        try:
            self._socket = connect(f"ws://{host}:{self.port}", proxy=None, open_timeout=self.timeout,
                                   close_timeout=1, max_size=12 * 1024 * 1024)
            hello = json.loads(self._socket.recv(timeout=self.timeout))
            if hello.get("op") != 0:
                raise OBSError("OBS WebSocket 握手格式错误")
            identify: dict[str, Any] = {"rpcVersion": 1, "eventSubscriptions": self.event_subscriptions}
            auth = hello["d"].get("authentication")
            if auth:
                if not self._password:
                    raise OBSError("OBS 需要密码；请在界面输入或设置 OBS_WEBSOCKET_PASSWORD")
                secret = base64.b64encode(hashlib.sha256((self._password + auth["salt"]).encode()).digest()).decode()
                identify["authentication"] = base64.b64encode(hashlib.sha256((secret + auth["challenge"]).encode()).digest()).decode()
            self._socket.send(json.dumps({"op": 1, "d": identify}))
            if json.loads(self._socket.recv(timeout=self.timeout)).get("op") != 2:
                raise OBSError("OBS WebSocket 未完成认证")
            self.connected = True
            self._thread = threading.Thread(target=self._read, daemon=True, name="obs-events")
            self._thread.start()
        except OBSError:
            self.close()
            raise
        except Exception as exc:
            self.close()
            raise OBSError("无法连接 OBS；检查服务器已开启、端口及密码") from exc

    def _read(self) -> None:
        try:
            while self.connected:
                message = json.loads(self._socket.recv())
                d = message.get("d", {})
                if message.get("op") == 7:
                    with self._lock:
                        pending = self._pending.get(d.get("requestId"))
                    if pending is not None:
                        pending.put_nowait(d)
                elif message.get("op") == 5:
                    self._sequence += 1
                    self.events.put_nowait(OBSEvent(d["eventType"], d.get("eventData", {}), time.monotonic(), self._sequence))
        except Exception:
            self.connected = False
            with self._lock:
                for pending in self._pending.values():
                    try:
                        pending.put_nowait(OBSError("OBS 连接中断或事件队列溢出"))
                    except queue.Full:
                        pass

    def request(self, name: str, data: dict | None = None) -> dict:
        if not self.connected:
            raise OBSError("OBS 尚未连接")
        request_id = uuid.uuid4().hex
        result: queue.Queue = queue.Queue(maxsize=1)
        with self._lock:
            self._pending[request_id] = result
        try:
            self._socket.send(json.dumps({"op": 6, "d": {"requestType": name, "requestId": request_id,
                                                       "requestData": data or {}}}))
            try:
                response = result.get(timeout=self.timeout)
            except queue.Empty:
                raise OBSError(f"OBS 请求 {name} 超时；结果可能已生效") from None
            if isinstance(response, Exception):
                raise response
            status = response["requestStatus"]
            if not status.get("result"):
                raise OBSError(f"OBS 请求 {name} 失败（代码 {status.get('code')}）",
                               request_name=name, code=status.get("code"))
            return response.get("responseData", {})
        finally:
            with self._lock:
                self._pending.pop(request_id, None)

    def drain(self) -> list[OBSEvent]:
        result = []
        while True:
            try:
                result.append(self.events.get_nowait())
            except queue.Empty:
                return result

    def close(self) -> None:
        self.connected = False
        if self._socket is not None:
            self._socket.close()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)
        self._socket = None


REQUIRED_REQUESTS = {
    "GetVersion", "GetSceneList", "GetInputList", "GetInputKindList", "GetStreamStatus", "GetReplayBufferStatus",
    "GetSourceScreenshot", "GetCurrentProgramScene", "SetCurrentProgramScene", "SaveReplayBuffer",
    "StartReplayBuffer", "StopReplayBuffer", "GetInputSettings", "SetInputSettings",
    "GetMediaInputStatus", "SetMediaInputCursor", "TriggerMediaInputAction", "GetInputVolume", "SetInputVolume",
    "GetInputMute", "SetInputMute", "GetSceneItemList", "GetStats", "GetVideoSettings",
}


def inspect_obs(client: OBSClient) -> dict:
    version = client.request("GetVersion")
    available = set(version.get("availableRequests", []))
    scenes = client.request("GetSceneList")
    inputs = client.request("GetInputList")
    input_kinds = client.request("GetInputKindList", {"unversioned": True})["inputKinds"]
    replay_available = True
    try:
        replay_active = client.request("GetReplayBufferStatus")["outputActive"]
    except OBSError as error:
        # A fresh OBS profile has no replay output yet. Discovery must still
        # work so the first-run wizard can enable it; transport errors propagate.
        if error.code != 604:
            raise
        replay_available, replay_active = False, False
    result = {"version": version, "missing_requests": sorted(REQUIRED_REQUESTS - available),
            "scenes": [s["sceneName"] for s in scenes["scenes"]], "scene_details": scenes["scenes"],
            "inputs": inputs["inputs"],
            "input_kinds": input_kinds,
            "current_scene": scenes.get("currentProgramSceneName"),
            "stream_active": client.request("GetStreamStatus")["outputActive"],
            "replay_active": replay_active, "replay_available": replay_available,
            "video": client.request("GetVideoSettings"), "stats": client.request("GetStats")}
    if "GetRecordDirectory" in available:
        from .storage import read_record_directory, StorageError
        try:
            result["record_directory"] = str(read_record_directory(client))
        except StorageError as error:
            result["record_directory_error"] = str(error)
    else:
        result["record_directory_error"] = "当前 OBS 未提供保存目录查询；请在录制设置中确认。"
    return result


def screenshot(client: OBSClient, source: str, width: int | None):
    import cv2
    import numpy as np
    start = time.monotonic()
    try:
        request = {"sourceName": source, "imageFormat": "jpg", "imageCompressionQuality": 85}
        if width is not None:
            request["imageWidth"] = width
        result = client.request("GetSourceScreenshot", request)
    except OBSError as error:
        if error.code == 600:
            raise OBSError(f"找不到原始游戏源「{source}」，可能已改名或删除。请停止并断开，"
                           "重新测试连接并选择当前游戏源。", request_name="GetSourceScreenshot", code=600) from error
        raise
    raw = result["imageData"].split(",", 1)[-1]
    frame = cv2.imdecode(np.frombuffer(base64.b64decode(raw, validate=True), np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise OBSError("OBS 返回无法解码的截图")
    return frame, start, time.monotonic() - start
