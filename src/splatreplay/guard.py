"""Atomic bounded heartbeat exchanged with the independent OBS Lua timer."""
from __future__ import annotations

import json
import math
import os
import time
import uuid
from pathlib import Path


class Guard:
    PROTOCOL = 3
    CAPABILITIES = {"session_limit", "overlay_cleanup", "bounded_transition", "bounded_returning",
                    "manual_review", "waiting_overlay", "transport_controls", "caption_cleanup", "waiting_entry_cleanup",
                    "waiting_live_audio", "voice_cleanup"}
    TRANSITION_LIMIT = 3.0
    BOUNDED_STATES = {"transition", "returning", "review_seeking"}
    REVIEW_STATES = {"arming", "review_waiting", "review_playing", "review_paused", "review_seeking"}

    def __init__(self, cfg):
        self.cfg = cfg
        self.path = cfg.path(cfg.data_dir) / "heartbeat.json"
        self.ack_path = Path(str(self.path) + ".ack")
        self.session = uuid.uuid4().hex
        self.generation = 0
        self.state_revision = 0
        self.active = False
        self.started_at = 0.
        self.audio = []
        self.playback_state = "idle"
        self.loading_started_at = self.loading_deadline = 0.
        self.transition_started_at = self.transition_deadline = 0.
        self.waiting_started_at = self.waiting_deadline = 0.
        self.review_enabled = False
        self.session_limit = self._configured_limit()
        self.overlay_enabled = cfg.transitions_enabled
        self._managed_signature = None
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _configured_limit(self, review=False):
        if review:
            return self.cfg.replay_session_seconds
        return getattr(self.cfg, "playback_limit", self.cfg.replay_session_seconds if self.cfg.loop_replays
                       else self.cfg.max_playback_seconds)

    @property
    def overlay_scenes(self):
        return [{"name": self.cfg.live_scene}, {"name": self.cfg.replay_scene}]

    def write(self):
        # A generated watchdog owns a sidecar beside itself. Refresh it only
        # while inactive, before the normal handshake; no user-edited Lua is
        # needed when scene names, audio inputs or limits change in settings.
        managed = self.path.parent / "setup" / "SplaReplay-自动配置守护.lua"
        if not self.active and managed.is_file():
            signature = (self.cfg.live_scene, self.cfg.replay_scene, self.cfg.media_input,
                         self.cfg.overlay_input, tuple(self.cfg.live_audio_inputs), self.cfg.replay_session_seconds)
            if signature != self._managed_signature:
                from .setup_obs import write_configured_guard
                write_configured_guard(self.cfg)
                self._managed_signature = signature
        data = {"schema": self.PROTOCOL, "session": self.session, "generation": self.generation,
                "active": self.active, "updated_at": time.time(), "started_at": self.started_at,
                "state_revision": self.state_revision,
                "live_scene": self.cfg.live_scene, "replay_scene": self.cfg.replay_scene,
                "media_input": self.cfg.media_input, "audio": self.audio,
                "overlay_input": self.cfg.overlay_input, "overlay_scenes": self.overlay_scenes,
                "overlay_enabled": self.overlay_enabled,
                "review_enabled": self.review_enabled,
                "waiting_live_audio": getattr(self.cfg, "waiting_audio_mode", "live") == "live",
                "replay_session_seconds": self.session_limit,
                "playback_state": self.playback_state,
                "transition_started_at": self.transition_started_at,
                "transition_deadline": self.transition_deadline,
                "loading_started_at": self.loading_started_at,
                "loading_deadline": self.loading_deadline,
                "waiting_started_at": self.waiting_started_at,
                "waiting_deadline": self.waiting_deadline}
        temp = self.path.with_suffix(".tmp")
        raw = json.dumps(data, ensure_ascii=False)
        if len(raw.encode()) > 16384:
            raise ValueError("心跳超出大小限制")
        with temp.open("w", encoding="utf-8") as f:
            os.chmod(temp, 0o600)
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        temp.replace(self.path)

    def ack(self, require_generation=True):
        try:
            if self.ack_path.stat().st_size > 16384:
                return None
            d = json.loads(self.ack_path.read_text(encoding="utf-8"))
            capabilities = d.get("capabilities", {})
            revision = d.get("state_revision")
            if (d.get("schema") != self.PROTOCOL or d.get("protocol") != self.PROTOCOL
                    or isinstance(revision, bool) or not isinstance(revision, int)
                    or not 0 <= revision <= self.state_revision
                    or not isinstance(capabilities, dict)
                    or any(capabilities.get(k) is not True for k in self.CAPABILITIES)
                    or d.get("ready") is not True or not math.isfinite(d["updated_at"])
                    or abs(time.time() - d["updated_at"]) > 2):
                return None
            if d.get("session") != self.session:
                return None
            if require_generation and d.get("generation") != self.generation:
                return None
            if any(d.get(k) != getattr(self.cfg, k) for k in ("live_scene", "replay_scene", "media_input", "overlay_input")):
                return None
            if d.get("overlay_scenes") != self.overlay_scenes:
                return None
            if self.overlay_enabled and d.get("overlay_ready") is not True:
                return None
            return d
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def arm(self, generation, audio, *, review=False):
        if self.active:
            raise ValueError("本轮接管已开始；循环和换片不能重新计算总时限")
        self.generation, self.audio = generation, [dict(item) for item in audio]
        self.review_enabled = bool(review)
        self.session_limit = self._configured_limit(review)
        self.overlay_enabled = self.cfg.transitions_enabled or bool(review)
        self.started_at, self.active = time.time(), True
        self.state_revision += 1
        self.playback_state = "arming" if review else "playing"
        self.loading_started_at = self.loading_deadline = 0.
        self.transition_started_at = self.transition_deadline = 0.
        self.waiting_started_at = self.waiting_deadline = 0.
        self.write()

    def update_state(self, state, *, transition_timeout=3.0):
        """Change a playback phase without renewing the session or transition."""
        if (state not in {"playing", "transition", "returning", "scene_loading", *self.REVIEW_STATES}
                or not self.active or (state in self.REVIEW_STATES and not self.review_enabled)
                or state == "arming"):
            raise ValueError("只有正在接管的回放可以更新播放或转场状态")
        if state in self.BOUNDED_STATES or state in {"review_waiting", "scene_loading"}:
            if (isinstance(transition_timeout, bool) or not isinstance(transition_timeout, (int, float))
                    or not math.isfinite(transition_timeout) or not 0 < transition_timeout <= self.TRANSITION_LIMIT):
                raise ValueError("转场独立宽限必须在 0～3 秒内")
        if state == "scene_loading":
            if self.playback_state != "scene_loading":
                self.loading_started_at = time.time()
                self.loading_deadline = self.loading_started_at + transition_timeout
        else:
            self.loading_started_at = self.loading_deadline = 0.
        if state in self.BOUNDED_STATES:
            if self.playback_state not in self.BOUNDED_STATES:
                self.transition_started_at = time.time()
                self.transition_deadline = self.transition_started_at + transition_timeout
        else:
            self.transition_started_at = self.transition_deadline = 0.
        if state == "review_waiting":
            if self.playback_state != "review_waiting":
                self.waiting_started_at = time.time()
                self.waiting_deadline = self.waiting_started_at + transition_timeout
        else:
            self.waiting_started_at = self.waiting_deadline = 0.
        self.playback_state = state
        self.state_revision += 1
        self.write()

    def disarm(self):
        self.active = False
        self.audio = []
        self.state_revision += 1
        self.playback_state = "idle"
        self.loading_started_at = self.loading_deadline = 0.
        self.transition_started_at = self.transition_deadline = 0.
        self.waiting_started_at = self.waiting_deadline = 0.
        self.review_enabled = False
        self.overlay_enabled = self.cfg.transitions_enabled
        self.session_limit = self._configured_limit()
        self.write()
