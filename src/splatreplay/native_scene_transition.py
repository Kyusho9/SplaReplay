"""Bounded file bridge to the OBS Lua-owned native Stinger transition.

No OBS frontend source is changed from Python: the already installed watchdog
owns creation, output handoff, signal-confirmed completion and urgent recovery.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import secrets
import time


class NativeSceneError(RuntimeError):
    pass


class NativeSceneTransition:
    def __init__(self, cfg, *, clock=time.monotonic, wall=time.time, sleep=time.sleep):
        self.cfg, self.clock, self.wall, self.sleep = cfg, clock, wall, sleep
        heartbeat = cfg.path(cfg.data_dir).resolve()/"heartbeat.json"
        self.path = Path(str(heartbeat)+".native.json")
        self.ack_path = Path(str(heartbeat)+".native.ack")
        self.current = None
        self.error = ""

    @property
    def diagnostic(self):
        value = self.current or {}
        return {"backend": "obs_stinger_transition", "phase": value.get("phase", "idle"),
                "kind": value.get("kind"), "covered": bool(value.get("cut")),
                "reason": self.error}

    def _write(self, operation, guard):
        current = self.current
        command = {"schema": 1, "id": secrets.token_hex(16), "operation": operation,
                   "session": guard.session, "generation": guard.generation,
                   "state_revision": guard.state_revision, "updated_at": self.wall(),
                   "asset_path": current["asset"]["path"], "kind": current["kind"],
                   "transition_point_ms": current["asset"]["transition_point_ms"],
                   "duration_ms": current["asset"]["duration_ms"],
                   "monitor": bool(self.cfg.transition_sound_monitor)}
        if operation == "cancel" and current.get("command"):
            # Cancellation belongs to the previous operation even if the
            # controller has already advanced its mutable guard generation.
            for key in ("session", "generation", "state_revision"):
                command[key] = current["command"][key]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as stream:
            os.chmod(temporary, 0o600)
            json.dump(command, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(self.path)
        current.update(command=command, command_at=self.clock(), guard=guard)

    def prepare(self, kind, target_scene, asset, guard):
        if kind not in {"intro", "return"}:
            raise NativeSceneError("只有进入回放和返回游戏使用 OBS 原生转场")
        expected = self.cfg.replay_scene if kind == "intro" else self.cfg.live_scene
        if target_scene != expected or not guard.active:
            raise NativeSceneError("原生转场的目标场景或接管状态不匹配")
        if self.current and self.current["phase"] not in {"finished", "cancelled"} and not self.cancel():
            raise NativeSceneError(self.error)
        token = secrets.token_hex(16)
        self.current = {"token": token, "kind": kind, "target": target_scene, "asset": dict(asset),
                        "phase": "preparing", "cut": False, "guard": guard}
        self.error = ""
        self._write("prepare", guard)
        return token

    def _read(self):
        current = self.current
        if not current:
            return None
        try:
            if self.ack_path.stat().st_size > 8192:
                return None
            ack = json.loads(self.ack_path.read_text(encoding="utf-8"))
            command = current["command"]
            stamp = ack.get("updated_at")
            if (not isinstance(ack, dict) or ack.get("schema") != 1
                    or any(ack.get(key) != command[key] for key in ("id", "session", "generation"))
                    or type(stamp) not in (float, int) or not math.isfinite(stamp)
                    or not 0 <= self.wall()-stamp <= 2):
                return None
            return ack
        except (OSError, ValueError, TypeError, AttributeError):
            return None

    def poll(self, token):
        current = self.current
        if not current or token != current["token"]:
            return None
        if current["phase"] in {"finished", "cancelled", "error"}:
            return dict(current)
        ack = self._read()
        if ack:
            status = ack.get("status")
            if status == "error":
                current["phase"] = "error"
                self.error = "OBS 原生转场："+str(ack.get("reason") or "未通过检查")[:300]
            elif current["command"]["operation"] == "prepare" and status == "ready":
                current["phase"] = "ready"
            elif current["command"]["operation"] == "start" and status in {"playing", "finished"}:
                if ack.get("target_scene") != current["target"]:
                    self.error, current["phase"] = "OBS 原生转场返回了不同的目标场景", "error"
                else:
                    current["phase"] = status
                    current["cut"] = current["cut"] or ack.get("cut") is True
                    if status == "finished" and not current["cut"]:
                        self.error, current["phase"] = "OBS 原生转场结束但没有确认切换画面", "error"
            elif current["command"]["operation"] == "cancel" and status in {"cancelled", "finished"}:
                current["phase"] = "cancelled"
        if current["phase"] not in {"ready", "finished", "cancelled", "error"}:
            limit = 2.8 if current["command"]["operation"] == "start" else 2.0
            if self.clock()-current["command_at"] >= limit:
                current["phase"] = "error"
                self.error = "OBS 原生转场未及时回应，请在 OBS 重新加载回放助手生成的 Lua 脚本"
        return dict(current)

    def prepared(self, token):
        return bool((self.poll(token) or {}).get("phase") == "ready")

    def start(self, token, guard):
        if not self.prepared(token):
            raise NativeSceneError(self.error or "OBS 原生转场尚未准备完成")
        current = self.current
        previous = current["command"]
        if (guard.session != previous["session"] or guard.generation != previous["generation"]
                or not guard.active or guard.playback_state not in {"transition", "returning"}):
            raise NativeSceneError("原生转场的接管会话或阶段已变化")
        current.update(phase="starting", cut=False)
        self._write("start", guard)

    def covered(self, token):
        return bool((self.poll(token) or {}).get("cut"))

    def finished(self, token):
        return bool((self.poll(token) or {}).get("phase") == "finished")

    def cancel(self):
        current = self.current
        if not current or current["phase"] in {"finished", "cancelled"}:
            self.current = None
            self.error = ""
            return True
        try:
            self._write("cancel", current["guard"])
            deadline = self.clock()+.65
            while self.clock() < deadline:
                ack = self._read()
                if ack and ack.get("status") in {"cancelled", "finished"}:
                    self.current = None
                    self.error = ""
                    return True
                self.sleep(.025)
        except (OSError, ValueError):
            pass
        self.error = "原生转场取消尚未得到 OBS 确认，独立回退仍保持接管"
        return False
