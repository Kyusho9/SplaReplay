"""Opt-in original game frames for calibrating roster, splat-feed and death-card recognition."""
from __future__ import annotations

from collections import deque
from datetime import datetime
import json
from pathlib import Path
import queue
import threading
import uuid

import cv2
from .battle_profile import SamplingRate


class BattleSamples:
    INTERVAL = .5
    LIMIT = 3
    PER_MATCH = 320
    # Keep capacity for a late team table even if combat and the award screen were both busy.
    RESERVED = {"finish": 28, "personal": 20, "team": 24}
    WINDOWS = {"match_start": 12, "match_active": 0, "kill": 4, "death": 8, "match_end": 38,
               "results_personal": 6, "results_team": 6, "results_skip": 4, "results_exit": 2}

    def __init__(self, index_dir, *, rate=None, on_complete=None):
        self.rate = rate or SamplingRate("balanced", 5, 2, 2, self.PER_MATCH)
        self.capture_limit = self.rate.frame_limit
        self.burst_until = float("-inf")
        self.next_send = float("-inf")
        self.previous_hz = None
        self.on_complete = on_complete
        self.completed = set()
        self.root = Path(index_dir) / "battle-samples" / (
            datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8])
        self.queue = queue.Queue(12)
        self.last_sent = float("-inf")
        self.last_context = None
        self.equipment_start = self.next_equipment = self.team_equipment_until = float("-inf")
        self.games = set()
        self.ring = deque(maxlen=max(25, int(self.rate.burst * 10) + 2))
        self.current = None
        self.epoch = None
        self.until = self.written = float("-inf")
        self.count = 0
        self.stage = "combat"
        self.stage_counts = {}
        self.last_finish = float("-inf")
        self.done = False
        self.error = None
        self.thread = threading.Thread(target=self._run, name="battle-samples", daemon=True)
        self.thread.start()

    def offer(self, frame, at, match_id, epoch, phase, detections, *, native_frame=None):
        if self.done or self.error:
            return
        kinds = tuple(e.kind for e in detections if not e.uncertain and e.kind in self.WINDOWS
                      and e.kind != "match_active")
        context = (match_id, epoch, phase)
        if self.last_context is None or self.last_context[:2] != context[:2]:
            self.burst_until = float("-inf")
            self.team_equipment_until = float("-inf")
            self.equipment_start = at
            self.next_equipment = at
        if phase == "in_match" and ("death" in kinds or "kill" in kinds):
            self.burst_until = max(self.burst_until, at + (7 if "death" in kinds else 2))
        hz = self.rate.burst if at < self.burst_until and phase == "in_match" else self.rate.baseline
        same_cadence = self.last_context == context and self.previous_hz == hz
        if not kinds and same_cadence and at + .001 < self.next_send:
            return
        age = at - self.equipment_start
        if "results_team" in kinds:
            self.team_equipment_until = at + 4
        equipment_window = (phase in {"starting", "in_match"} and (age <= 12 or 16 <= age <= 31)
                            or phase == "ended" and at <= self.team_equipment_until)
        if (native_frame is not None and match_id
                and equipment_window and at >= self.next_equipment and not self.queue.full()):
            self.next_equipment = at + .8
            original = native_frame()
            if original is not None:
                frame = original
        try:
            self.queue.put_nowait((frame, at, match_id, epoch, phase, kinds))
        except queue.Full:
            return  # Sampling must never hold up recognition or switching the OBS scene.
        interval = 1/hz
        base = self.next_send if same_cadence and not kinds and abs(self.next_send-at) < interval else at
        self.next_send = base + interval
        self.previous_hz, self.last_sent, self.last_context = hz, at, context

    def close(self):
        self.queue.put(None)
        self.thread.join()

    def _seal(self):
        if self.on_complete and self.current and self.current not in self.completed and self.stage != "combat":
            directory = self.root / self.current
            if (directory / "frames.jsonl").is_file():
                self.on_complete(directory)
                self.completed.add(self.current)

    def _run(self):
        while (entry := self.queue.get()) is not None:
            if self.error or self.done:
                continue
            try:
                self._sample(*entry)
            except (ValueError, OSError, cv2.error) as error:
                self.error = str(error)
        if not self.error:
            self._seal()

    def _sample(self, frame, at, match_id, epoch, phase, kinds):
        if self.current and (epoch != self.epoch or match_id != self.current):
            self._seal()
        if epoch != self.epoch:
            self.ring.clear()
            self.epoch = epoch
            self.current = None
        if match_id != self.current:
            if not match_id or phase not in {"in_match", "starting"}:
                self.current = None
            elif match_id not in self.games:
                if len(self.games) == self.LIMIT:
                    self.done = True
                    return
                self.games.add(match_id)
                self.current, self.start = match_id, at
                self.written, self.until, self.count = float("-inf"), at+12, 0
                self.stage, self.stage_counts = "combat", {}
                self.last_finish = float("-inf")
                self.publish_at = float("inf")
                kinds = ("first_seen", *kinds)
        if phase != "ended":
            kinds = tuple(k for k in kinds if not k.startswith("results_"))
        if self.current:
            if phase == "ended" or "match_end" in kinds:
                self.publish_at = min(self.publish_at, at + 120)
            if "results_exit" in kinds:
                self.publish_at = min(self.publish_at, at + 2)
            elif "results_team" in kinds or "results_skip" in kinds:
                self.publish_at = min(self.publish_at, at + 7)
            if at >= self.publish_at:
                self._seal()
            if self.current in self.completed:
                return
            if "results_team" in kinds:
                self.stage = "team"
            elif self.stage in {"combat", "finish"} and any(k in kinds for k in ("results_personal", "results_skip")):
                self.stage = "personal"
            elif self.stage == "combat" and (phase == "ended" or "match_end" in kinds):
                self.stage = "finish"
        ok, compressed = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 94])
        if not ok:
            return
        self.ring.append((at, match_id, phase, compressed, kinds, self.stage if self.current else "combat", frame.shape[1]))
        if not self.current or self.count >= self.capture_limit:
            return
        self.until = max((self.until, *(at+self.WINDOWS[k] for k in kinds if k in self.WINDOWS)))
        hud_window = self.stage == "combat" and 16 <= at-self.start <= 31
        if at > self.until and not hud_window:
            return
        directory = self.root / self.current
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / "frames.jsonl").open("a", encoding="utf-8") as index:
            for stamp, game, state, picture, triggers, stage, width in self.ring:
                if stamp <= self.written or stamp < at-10 or self.count >= self.capture_limit:
                    continue
                if game and game != self.current:
                    continue
                limit = self.RESERVED.get(stage, self.capture_limit - sum(self.RESERVED.values()))
                if self.stage_counts.get(stage, 0) >= limit:
                    continue
                if stage == "finish":
                    if not triggers and stamp - self.last_finish < 1.3:
                        continue
                    self.last_finish = stamp
                self.count += 1
                self.stage_counts[stage] = self.stage_counts.get(stage, 0) + 1
                name = f"{self.count:04d}.jpg"
                (directory / name).write_bytes(picture.tobytes())
                index.write(json.dumps({"file": name, "source_epoch": self.epoch, "match_id": self.current,
                                        "relative_seconds": round(stamp-self.start, 3), "observed_at": stamp,
                                        "phase": state, "frame_width": width, "sample_stage": stage, "sampling_mode": self.rate.name,
                                        "burst_fps": self.rate.burst, "triggers": triggers}, ensure_ascii=False) + "\n")
                self.written = stamp
