"""Match-clock mapping for recorded files, without inventing missing footage."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .monitor_presenter import _number, _timestamp
from .replay_library import ReplayEntry


@dataclass(frozen=True)
class TimelineSpan:
    entry: ReplayEntry
    start_ms: int
    end_ms: int


def _calibrated_starts(entries, match_id, report, zero):
    """The frame-derived zero applies only to the full movie used in that backtest."""
    check, path = report.get("backtest"), report.get("media_path")
    if report.get("match_id") != match_id or not isinstance(check, dict) or not isinstance(path, str) or not path:
        return {}
    pairs = _number(check.get("alignment_pairs"))
    offset = _number(check.get("movie_start_relative_seconds"))
    if pairs is None or not pairs.is_integer() or pairs < 3 or offset is None:
        return {}
    movie_start = _number(zero + offset)
    if movie_start is None:
        return {}
    movie_path = Path(path)
    return {entry.clip_id: movie_start for entry in entries
            if entry.match_id == match_id and entry.available and entry.clip.kind == "full_match"
            and entry.path == movie_path}


class MatchTimeline:
    @classmethod
    def for_group(cls, group, history_scan=None, *, entries=None):
        """Build the shared match clock from media and boundaries with a verified source epoch."""
        if group is None:
            return cls()
        if entries is None:
            entries = [e for e in group.clips if not e.clip.superseded_by]
        if history_scan is None:
            return cls(entries, group.photos)
        events = history_scan.events.get(group.match_id, ())
        report = history_scan.analyses.get(group.match_id) or {}
        media = [e.clip for e in entries if e.available] + list(group.photos)
        if media:
            contexts = {(c.source, c.source_epoch) for c in media}
        else:
            contexts = {(row.get("source"), row.get("source_epoch")) for row in events if row.get("source_epoch")}
        if len(contexts) != 1:
            return cls(entries, group.photos)
        source, epoch = contexts.pop()
        if not epoch:
            return cls(entries, group.photos)
        bounds = []
        calibrated_starts = {}
        for row in events:
            if (row.get("type") in {"match_start", "match_ended"} and row.get("source_epoch") == epoch
                    and (not row.get("source") or row["source"] == source)):
                at = _timestamp(row)
                if at is not None:
                    bounds.append(at)
        if (report.get("match_id", group.match_id) == group.match_id and report.get("source_epoch") == epoch
                and (not report.get("source") or report["source"] == source)):
            start = _number(report.get("first_observed_at"))
            story = report.get("story")
            duration = _number(story.get("duration")) if isinstance(story, dict) else None
            if start is not None:
                bounds.append(start)
                if duration is not None and duration >= 0:
                    bounds.append(start + duration)
                calibrated_starts = _calibrated_starts(entries, group.match_id, report, start)
        source_bounds = (min(bounds), max(bounds)) if bounds else None
        return cls(entries, group.photos, source_bounds=source_bounds, calibrated_starts=calibrated_starts)

    def __init__(self, entries=(), photos=(), *, source_bounds=None, calibrated_starts=None):
        entries = [entry for entry in entries if entry.available and entry.duration_ms > 0]
        self.full = next((entry for entry in entries if entry.clip.kind == "full_match"), None)
        source = self.full.source if self.full else entries[0].source if entries else None
        match = self.full.match_id if self.full else entries[0].match_id if entries else None
        anchor = self.full or (entries[0] if entries else None)
        epoch = getattr(anchor.clip, "source_epoch", "") if anchor else ""
        self.entries = [entry for entry in entries if entry.source == source and entry.match_id == match
                        and not (epoch and getattr(entry.clip, "source_epoch", "")
                                 and epoch != entry.clip.source_epoch)]
        self.photos = [p for p in photos if (not anchor or
                       (p.match_id, p.source, p.source_epoch) == (match, source, epoch))]
        calibrated_starts = calibrated_starts or {}
        media_starts = [calibrated_starts.get(entry.clip_id, entry.clip.estimated_start) for entry in self.entries]
        starts = media_starts + [p.estimated_start for p in self.photos]
        if source_bounds:
            starts.append(source_bounds[0])
        self.origin = min(starts, default=0.)
        self.photo_marks = [(round((p.estimated_start-self.origin)*1000), p.id) for p in self.photos]
        self.spans = []
        for entry, start in zip(self.entries, media_starts):
            start_ms = round((start - self.origin) * 1000)
            self.spans.append(TimelineSpan(entry, start_ms, start_ms + entry.duration_ms))
        ends = [span.end_ms for span in self.spans] + [at+1 for at, _ in self.photo_marks]
        if source_bounds:
            ends.append(round((source_bounds[1] - self.origin) * 1000))
        self.duration_ms = max(ends, default=0)

    def span(self, entry):
        return next((span for span in self.spans if span.entry.clip_id == entry.clip_id), None) if entry else None

    def global_position(self, entry, position_ms):
        span = self.span(entry)
        return span.start_ms + int(position_ms) if span else int(position_ms)

    def local_position(self, entry, position_ms):
        span = self.span(entry)
        return int(position_ms)-span.start_ms if span else int(position_ms)

    def covering(self, start_ms, end_ms, preferred=None):
        if not 0 <= start_ms < end_ms <= self.duration_ms:
            return None
        choices = sorted(self.spans, key=lambda span: (span.entry.clip.kind != "full_match",
                                                       span.entry.clip_id != preferred))
        return next((span.entry for span in choices if span.start_ms <= start_ms and end_ms <= span.end_ms), None)

    def at(self, position_ms):
        position_ms = min(max(0, int(position_ms)), max(0, self.duration_ms-1))
        return self.covering(position_ms, position_ms+1)

