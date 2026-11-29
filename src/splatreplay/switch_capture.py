"""Detect Simplified Chinese Switch capture notifications in the game source."""
from pathlib import Path

from .hud_text import marker_scores, marker_size
import cv2
import numpy as np


class CaptureNotifications:
    # Reference coordinates on the 1920 × 1080 HDMI output.
    markers = (("saving", 236), ("saved", 177), ("photo", 177))

    def __init__(self):
        self.reset()

    def reset(self):
        self.active = None
        self.last_notice = None
        self.clean = None

    def sample(self, game, at):
        h, w = game.shape[:2]
        corner = game[:max(1, round(h*128/1080)), :max(1, round(w*580/1920))]
        gray = cv2.resize(corner, (580, 128), interpolation=cv2.INTER_LINEAR)
        if gray.ndim == 3:
            gray = cv2.cvtColor(gray, cv2.COLOR_BGR2GRAY)
        kind = None
        # The dark backing separates the OS notification from lobby news.
        if np.mean(gray[87:105, 184:385]) < 65:
            best = .81
            for name, x in self.markers:
                region = gray[43:89, x-5:x+marker_size(name)[0]+5]
                score = marker_scores(region, name).max()
                if score > best:
                    best, kind = score, name
        if kind is None:
            if self.last_notice is None or at-self.last_notice >= .4:
                self.active = None
                self.clean = (at, game)
            return None
        self.last_notice = at
        family = "photo" if kind == "photo" else "video"
        previous, self.active = self.active, family
        if previous == family or kind == "saved":
            return None
        clean = self.clean[1] if self.clean and 0 <= at-self.clean[0] <= 1.5 else game
        return family, clean


def save_photo(cfg, frame, match_id, epoch, at):
    from datetime import datetime
    import tempfile
    import uuid
    from .clips import Clip
    from .storage import _path, _rename_exclusive

    if cfg.recording_directory is None:
        raise ValueError("尚未确认录像保存目录")
    key = uuid.uuid4().hex
    from .config import managed_media_root
    directory = _path(managed_media_root(cfg.recording_directory) / "截图" / match_id)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (datetime.now().strftime("%Y-%m-%d_%H-%M-%S") + "_" + key[:12] + ".jpg")
    ok, data = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
    if not ok:
        raise ValueError("截图编码失败")
    with tempfile.TemporaryDirectory(dir=directory, prefix=".capture-") as work:
        temporary = Path(work) / "photo.jpg"
        temporary.write_bytes(data.tobytes())
        _rename_exclusive(temporary, path)
    return Clip(key, key, match_id, cfg.source_name, "screenshot", 0, [at], 1., at, at,
                at, at, str(path), 0., source_epoch=epoch)


def _capture_segments(playable, start, end, cancel, *, stitch=True):
    """Recover a continuous suffix ending at the press, using one file when possible."""
    from .clips import CAPTURE_FRAME_TOLERANCE
    from .highlights import Segment, source_segments
    from .share_export import ExportError

    candidates = [c for c in playable if c.estimated_end > start and c.estimated_start < end]
    tails = [c for c in candidates if c.estimated_end >= end-.04]
    if not tails:
        return []
    last = min(tails, key=lambda c: (max(start, c.estimated_start), c.kind != "full_match", c.duration))
    end = min(end, last.estimated_end)
    if stitch and last.estimated_start > start+CAPTURE_FRAME_TOLERANCE:
        # Only stitch files whose declared range is the entire physical video;
        # reset buffers with extra encoder lead-in may still serve as a single tail.
        aligned = [c for c in candidates if abs(c.duration-(c.estimated_end-c.estimated_start)) <= .10]
        starts = sorted({max(start, c.estimated_start) for c in aligned
                         if c.estimated_start < last.estimated_start-CAPTURE_FRAME_TOLERANCE})
        for first in starts:
            try:
                return source_segments(aligned, first, end, cancel=cancel)
            except ExportError:
                if cancel.is_set():
                    raise
    start = max(start, last.estimated_start)
    if end-start < .1:
        return []
    return [Segment(last, start, end, max(0., last.duration-(last.estimated_end-start)))]


def finish_manual_video(cfg, journal, archive, source, cancel):
    """On the serial archive worker, publish only after validating the rendered file."""
    from dataclasses import replace
    import time
    import uuid
    from .clips import capture_start, matches_capture_window, readable, reusable_capture
    from .highlights import render_segments
    from .share_export import ExportError
    from .replay_library import _clip, _records
    from .storage import media_output_path

    requests = [r for r in _records(journal.events_path)
                if r.get("type") == "switch_video_requested" and r.get("match_id") == source.match_id
                and r.get("source_epoch") == source.source_epoch and r.get("source") == source.source
                and isinstance(r.get("capture_id"), str) and isinstance(r.get("observed_at"), (int, float))
                and ((source.kind == "full_match" and r.get("recording_id") == source.id)
                     or (source.kind == "manual" and r["capture_id"] == source.candidate_id))]
    if not requests and source.kind == "manual" and source.event_times:
        requests = [dict(capture_id=source.candidate_id, observed_at=source.event_times[0])]
    if not requests:
        return
    clips = {}
    for record in _records(journal.clips_path):
        if record.get("match_id") == source.match_id and record.get("source_epoch") == source.source_epoch:
            clip = _clip(record, journal.directory)
            if clip and clip.source == source.source:
                clips[clip.id] = clip
    for request in requests:
        if cancel.is_set():
            return
        capture_id, at = request["capture_id"], request["observed_at"]
        target_start = capture_start(request)
        playable = [c for c in clips.values() if c.status == "saved" and not c.superseded_by
                    and c.kind != "screenshot" and not c.selection_parent_id and readable(c.path)]
        if any(c.kind in {"kill", "death", "multikill"} and c.source_clip_ids
               and reusable_capture(c, request) for c in playable):
            continue
        parts = _capture_segments(playable, target_start, at, cancel)
        if not parts:
            continue
        start, end = parts[0].start, parts[-1].end
        prior = [c for c in playable if c.candidate_id == capture_id and c.kind == "manual"]
        kept = next((c for c in sorted(prior, key=lambda c: -c.duration)
                     if matches_capture_window(c, start, end)), None)
        if kept:
            # A late buffer completion can arrive after a better full-match cut.
            if source.kind == "manual" and source.id != kept.id:
                journal.clip(replace(source, status="superseded", superseded_by=kept.id))
            continue
        key = uuid.uuid4().hex
        path = media_output_path(cfg, source.path, source.match_id, key, kind="手动记录")
        try:
            duration = render_segments(parts, path, cancel)
        except ExportError:
            if len(parts) == 1 or cancel.is_set():
                raise
            # Incompatible audio/video formats can prevent joining even when
            # pictures align. Keep the verifiable tail from one source.
            parts = _capture_segments(playable, target_start, at, cancel, stitch=False)
            if not parts:
                raise
            start, end = parts[0].start, parts[-1].end
            if any(matches_capture_window(c, start, end) for c in prior):
                continue
            duration = render_segments(parts, path, cancel)
        result = replace(source, id=key, candidate_id=capture_id, kind="manual", event_times=[at],
                         count=0, confidence=1., path=str(path), duration=duration, reason="",
                         estimated_start=start, estimated_end=end, completed_at=time.monotonic(),
                         encounter_times=[], death_times=[], source_clip_ids=list(dict.fromkeys(
                             [*(part.clip.id for part in parts), *(p.id for p in prior)])))
        journal.clip(result)
        archive.register_saved(result, cancelled=cancel.is_set, verify_redundant=cfg.cleanup_merged_cache)
        clips[result.id] = result
        for previous in prior:
            old = replace(previous, status="superseded", superseded_by=result.id)
            journal.clip(old)
            clips[old.id] = old
