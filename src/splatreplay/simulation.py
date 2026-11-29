"""Executable deterministic control-chain demonstration, without OBS or game claims."""
from __future__ import annotations

import tempfile
from pathlib import Path

import cv2
import numpy as np

from .clips import Journal
from .config import Config
from .controller import Controller
from .obs import OBSEvent
from .vision import Detection, Observation


class FakeOBS:
    def __init__(self):
        self.scene, self.buffer, self.settings = "Live", False, {}
        self.media_state = "OBS_MEDIA_STATE_STOPPED"
        self.volume = {"Game": .8, "Replay": .7}
        self.mute = {"Game": False, "Replay": True}
        self.calls = []

    def request(self, name, data=None):
        data = data or {}
        self.calls.append((name, data))
        if name == "GetCurrentProgramScene":
            return {"currentProgramSceneName": self.scene}
        if name == "SetCurrentProgramScene":
            self.scene = data["sceneName"]
        elif name == "GetReplayBufferStatus":
            return {"outputActive": self.buffer}
        elif name in {"StartReplayBuffer", "StopReplayBuffer"}:
            self.buffer = name == "StartReplayBuffer"
        elif name == "GetInputVolume":
            return {"inputVolumeMul": self.volume[data["inputName"]]}
        elif name == "GetInputMute":
            return {"inputMuted": self.mute[data["inputName"]]}
        elif name == "SetInputVolume":
            self.volume[data["inputName"]] = data["inputVolumeMul"]
        elif name == "SetInputMute":
            self.mute[data["inputName"]] = data["inputMuted"]
        elif name == "SetInputSettings":
            self.settings.update(data["inputSettings"])
        elif name == "GetInputSettings":
            return {"inputSettings": self.settings}
        elif name == "GetMediaInputStatus":
            return {"mediaState": self.media_state}
        elif name == "TriggerMediaInputAction":
            self.media_state = "OBS_MEDIA_STATE_PLAYING" if data["mediaAction"].endswith("RESTART") else "OBS_MEDIA_STATE_STOPPED"
        return {}


class FakeGuard:
    def __init__(self):
        self.state = "idle"

    def write(self):
        pass

    def ack(self):
        return {"state": self.state}

    def arm(self, generation, audio):
        self.state = "armed"

    def disarm(self):
        self.state = "idle"


def run_simulation() -> dict:
    with tempfile.TemporaryDirectory(prefix="splatreplay-simulation-") as directory:
        root = Path(directory)
        now = [100.]
        cfg = Config(source_name="Game", live_scene="Live", replay_scene="ReplayScene", media_input="Replay",
                     live_audio_inputs=["Game"], _base_dir=root, results_required=False,
                     wait_for_intro=False, loop_replays=False, transitions_enabled=False)
        obs, guard = FakeOBS(), FakeGuard()
        controller = Controller(cfg, obs, guard, Journal(root), clock=lambda: now[0])
        def observe(kind=None):
            events = [Detection(kind, now[0], .99)] if kind else []
            controller.observation(Observation("confirmed" if kind else "valid", events, {}))
        observe()
        controller.start_auto()
        controller.tick()
        observe("match_start")
        controller.tick()
        controller.tick()
        now[0] = 120.
        observe("death")
        now[0] = 122.
        observe()
        controller.tick()
        if not controller.inflight:
            raise AssertionError("死亡候选未请求保存")
        video = root / "synthetic.avi"
        writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"MJPG"), 10, (96, 54))
        if not writer.isOpened():
            raise RuntimeError("本机 OpenCV 无法创建测试视频")
        for i in range(150):
            writer.write(np.full((54, 96, 3), 30 + i % 180, dtype=np.uint8))
        writer.release()
        now[0] = 122.2
        controller.on_event(OBSEvent("ReplayBufferSaved", {"savedReplayPath": str(video)}, now[0], 1))
        observe("match_end")
        controller.tick()
        controller.tick()
        if obs.scene != "ReplayScene":
            raise AssertionError("赛后未开始回放")
        now[0] = 123.
        observe("match_start")
        if obs.scene != "Live" or controller.playing is not None or obs.volume["Game"] != .8 or not obs.mute["Replay"]:
            raise AssertionError("新局没有恢复实时画面与音频")
        return {"result": "passed", "verified": ["死亡候选延迟保存", "完成通知登记真实测试视频", "赛后播放", "新局抢占", "原音量和静音恢复"],
                "obs_connected": False, "real_game_samples": False, "request_count": len(obs.calls),
                "note": "模拟控制链与本地合成视频；不代表 OBS 或中文游戏实机验收"}
