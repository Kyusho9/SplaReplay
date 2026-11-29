"""Event aggregation and conservative archive/selection; no file deletion."""
from __future__ import annotations

from contextlib import contextmanager
import json
import math
import os
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .file_locks import lock_file, open_lock

FULL_MATCH_MAX_DURATION = 7260  # 7200-second limit plus encoder finalization tolerance.
TRADE_CONFIRM_SECONDS = 2.0  # Briefly allow a splat notification confirmed after our death.
SWITCH_CAPTURE_SECONDS = 30.
CAPTURE_FRAME_TOLERANCE = .10  # A few frames of encoder/container rounding.


def capture_start(record):
    end = record["observed_at"]
    start = record.get("window_start")
    if isinstance(start, (int, float)) and math.isfinite(start) and end-SWITCH_CAPTURE_SECONDS <= start < end:
        return start
    return end-SWITCH_CAPTURE_SECONDS


def matches_capture_window(clip, start, end, *, partial=False):
    tolerance = CAPTURE_FRAME_TOLERANCE
    return (clip.estimated_start >= start-tolerance and (partial or clip.estimated_start <= start+tolerance)
            and abs(clip.estimated_end-end) <= tolerance
            and abs(clip.duration-(clip.estimated_end-clip.estimated_start)) <= tolerance)


def reusable_capture(clip, record):
    start, end = capture_start(record), record["observed_at"]
    if "window_start" in record:
        return matches_capture_window(clip, start, end)
    # Old recordings displayed a covering highlight in place of the original
    # capture. Preserve their library mapping without rewriting saved media.
    return clip.estimated_start <= start and clip.estimated_end >= end


@dataclass
class Candidate:
    match_id: str
    source: str
    kind: str
    times: list[float]
    confidence: float
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    event_ids: list[str] = field(default_factory=list)
    closed: bool = False
    death_times: list[float] = field(default_factory=list)
    review_priority: int = 0

    @property
    def first(self):
        return min([*self.times, *self.death_times]) if self.kind == "kill" else min(self.times)

    @property
    def last(self):
        return max([*self.times, *self.death_times])

    @property
    def count(self):
        return len(self.times)


class Aggregator:
    """One encounter continues while each adjacent kill meets the gap limit."""
    def __init__(self, window=8., minimum=2, maximum_span=120.):
        self.window, self.minimum, self.maximum_span = window, minimum, maximum_span
        self.context = None
        self.kills: list[tuple[float, str, float]] = []
        self.candidates: list[Candidate] = []
        self.active: Candidate | None = None
        self.death_at: float | None = None
        self.environmental_death = False
        self.last_death_at: float | None = None
        self.life_started_at = float("-inf")
        self.consecutive_deaths = 0
        self.seen = set()

    def close(self):
        if self.active is not None:
            self.active.closed = True
        self.active = None
        self.kills.clear()
        self.death_at = None
        self.environmental_death = False

    def expire(self, now):
        if self.death_at is not None:
            if now - self.death_at > TRADE_CONFIRM_SECONDS + 1e-9:
                self.close()
        elif self.kills and now - self.kills[-1][0] > self.window + 1e-9:
            self.close()

    def _promote_trade(self):
        death = self.active
        if (death is None or death.kind != "death" or self.environmental_death or len(self.kills) != 1
                or len(death.death_times) != 1):
            return None
        at, event_id, confidence = self.kills[0]
        if abs(at - death.death_times[0]) > TRADE_CONFIRM_SECONDS + 1e-9:
            return None
        death.kind = "kill"
        death.times, death.event_ids = [at], [event_id]
        death.confidence = min(death.confidence, confidence)
        return death

    def add(self, match_id, source, kind, at, confidence, count=1, *, environmental=False) -> Candidate | None:
        context = (match_id, source)
        if context != self.context:
            self.close()
            self.context = context
            self.candidates.clear()
            self.seen.clear()
            self.life_started_at = float("-inf")
            self.last_death_at = None
            self.consecutive_deaths = 0
        if kind == "player_alive":
            if (self.last_death_at is not None and at > self.last_death_at
                    and self.life_started_at < self.last_death_at):
                self.close()
                self.life_started_at = at
            return None
        if kind not in {"death", "kill"} or count < 1 or at < self.life_started_at:
            return None
        key = kind, at, count
        if key in self.seen:
            return None
        self.seen.add(key)
        self.expire(at)
        if kind == "death":
            # A trade is one encounter: hold it briefly while the kill notice
            # finishes tracking. Death is a tail boundary, never an extra kill.
            if self.death_at is not None:
                self.close()  # A different confirmed death is a hard life boundary.
            if self.kills and (at < self.kills[-1][0]
                               or at - self.kills[0][0] > self.maximum_span + 1e-9):
                self.close()
            self.death_at = at
            self.environmental_death = environmental
            self.last_death_at = at
            self.consecutive_deaths += 1
            if self.active is not None:
                self.active.death_times = [at]
                return self.active
            priority = 1 if self.kills else -1 if self.consecutive_deaths > 1 else 0
            c = Candidate(match_id, source, kind, [at], confidence, death_times=[at], review_priority=priority)
            self.candidates.append(c)
            self.active = c
            return self._promote_trade() or c
        # The death must already lie inside the normal eight-second chain.
        # Only its short confirmation grace can bridge a delayed final notice;
        # living kills still obey the exact adjacent-gap rule.
        trade = self.death_at is not None and self.death_at <= at <= self.death_at + TRADE_CONFIRM_SECONDS
        boundary = self.death_at if trade else at
        if self.kills and at < self.kills[-1][0] - TRADE_CONFIRM_SECONDS:
            return None
        if self.kills and (boundary - self.kills[-1][0] > self.window + 1e-9
                           or at - self.kills[0][0] > self.maximum_span + 1e-9):
            self.close()
        self.kills.extend((at, uuid.uuid4().hex, confidence) for _ in range(count))
        self.consecutive_deaths = 0
        self.kills.sort(key=lambda event: event[0])
        if len(self.kills) < self.minimum:
            return self._promote_trade()
        ids = [k[1] for k in self.kills]
        times = [k[0] for k in self.kills]
        if self.active is not None:
            self.active.kind = "multikill"
            self.active.times, self.active.event_ids = times, ids
            self.active.confidence = min(k[2] for k in self.kills)
            return self.active
        c = Candidate(match_id, source, "multikill", times, min(k[2] for k in self.kills), event_ids=ids)
        self.candidates.append(c)
        self.active = c
        return c


@dataclass
class Clip:
    id: str
    candidate_id: str
    match_id: str
    source: str
    kind: str
    count: int
    event_times: list[float]
    confidence: float
    requested_at: float
    completed_at: float
    estimated_start: float
    estimated_end: float
    path: str
    duration: float
    status: str = "saved"
    played: bool = False
    protected: bool = False
    reason: str = ""
    source_epoch: str = ""
    encounter_times: list[float] = field(default_factory=list)
    source_clip_ids: list[str] = field(default_factory=list)
    superseded_by: str = ""
    selection_parent_id: str = ""
    death_times: list[float] = field(default_factory=list)
    review_priority: int = 0


def is_trade(clip):
    return (clip.kind == "kill" and len(clip.event_times) == len(clip.death_times) == 1
            and abs(clip.event_times[0] - clip.death_times[0]) <= TRADE_CONFIRM_SECONDS + 1e-9)


def clip_priority(c):
    multikill = c.kind == "multikill"
    span = max(c.event_times) - min(c.event_times) if multikill and c.event_times else 0.
    death = c.kind == "death"
    return (multikill, is_trade(c), c.count if multikill else 0, -span,
            c.review_priority if death else 0, max(c.event_times, default=c.completed_at) if death else 0,
            c.confidence, c.completed_at)


def eligible_for_playlist(clip, play_death_fillers):
    return (clip.status == "saved" and not clip.played and not clip.selection_parent_id
            and not clip.superseded_by
            and (clip.kind == "multikill" or is_trade(clip) or (play_death_fillers and clip.kind == "death")))


def clips_overlap(first, second):
    if (first.match_id, first.source) != (second.match_id, second.source):
        return False
    if first.source_epoch and second.source_epoch and first.source_epoch != second.source_epoch:
        return False
    if first.candidate_id == second.candidate_id:
        return True
    overlap = max(0., min(first.estimated_end, second.estimated_end)
                  - max(first.estimated_start, second.estimated_start))
    return overlap / max(.001, min(first.duration, second.duration)) >= .45


def readable(path: str | Path) -> bool:
    p = Path(path)
    return p.is_file() and os.access(p, os.R_OK) and p.stat().st_size > 0


def select_clips(clips: list[Clip], match_id: str, max_clips=3, max_seconds=45., max_clip_seconds=60.,
                 *, play_death_fillers=True) -> list[Clip]:
    eligible = [c for c in clips if c.match_id == match_id and eligible_for_playlist(c, play_death_fillers)
                and 0 < c.duration <= max_clip_seconds and readable(c.path)]
    eligible.sort(key=clip_priority, reverse=True)
    chosen: list[Clip] = []
    total = 0.
    for c in eligible:
        if len(chosen) >= max_clips or total + c.duration > max_seconds + .001:
            continue
        duplicate = any(clips_overlap(c, other) for other in chosen)
        if not duplicate:
            chosen.append(c)
            total += c.duration
    return chosen


@contextmanager
def journal_lock(directory, *, exclusive=False):
    """Coordinate a journal replacement with appenders, including other processes."""
    with open_lock(Path(directory) / ".journal.lock") as lock:
        lock_file(lock, exclusive=exclusive)
        yield


def append_event(directory: Path, event_type, **data):
    with journal_lock(directory), (directory / "events.jsonl").open("a", encoding="utf-8") as file:
        file.write(json.dumps({"type": event_type, **data}, ensure_ascii=False) + "\n")


class Journal:
    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        self.events_path = directory / "events.jsonl"
        self.clips_path = directory / "clips.jsonl"
        self.known_paths = set()
        if self.clips_path.exists():
            for line in self.clips_path.read_text(encoding="utf-8").splitlines():
                try:
                    self.known_paths.add(json.loads(line)["path"])
                except (ValueError, KeyError):
                    pass

    def event(self, event_type, **data):
        append_event(self.directory, event_type, **data)

    def clip(self, clip: Clip):
        with journal_lock(self.directory), self.clips_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(clip), ensure_ascii=False) + "\n")
        self.known_paths.add(str(Path(clip.path).resolve()))


def media_duration(path: Path, *, max_seconds: float = 120) -> float:
    import cv2
    capture = cv2.VideoCapture(str(path))
    try:
        fps, frames = capture.get(cv2.CAP_PROP_FPS), capture.get(cv2.CAP_PROP_FRAME_COUNT)
        if not capture.isOpened() or fps <= 0 or frames <= 0:
            raise ValueError("无法读取片段时长，保留文件但不播放")
        duration = frames / fps
        if not 0 < duration <= max_seconds:
            raise ValueError("片段时长异常")
        return duration
    finally:
        capture.release()
