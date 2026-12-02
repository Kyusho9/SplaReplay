"""Read the saved-clip journal without imposing the automatic highlight limit.

All file scanning and thumbnail decoding must be called from a worker. Journal
timestamps are monotonic, so display dates come from media mtime, never from an
invented conversion of the process clock to calendar time.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, fields, replace
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path

from .clips import (Aggregator, CAPTURE_FRAME_TOLERANCE, Clip, FULL_MATCH_MAX_DURATION, TRADE_CONFIRM_SECONDS,
                    capture_start, is_trade, matches_capture_window, readable, reusable_capture, select_clips)
from .storage import StorageError, read_archive_index, _matches


CLIP_TYPE_LABELS = {
    "full_match": "整局录像",
    "manual": "手动记录",
    "multikill": "连续击倒",
    "multikill_death": "连杀后阵亡",
    "kill": "击倒片段",
    "kill_death": "击倒后阵亡",
    "trade": "一换一",
    "death": "阵亡片段",
    "other": "其他片段",
}


@dataclass
class ReplayEntry:
    clip: Clip
    title: str
    event_summary: dict
    available: bool
    created_at: float
    thumbnail_path: Path | None = None
    favorite: bool = False
    selected_rank: int | None = None
    selection_basis: str = ""
    manual: bool = False
    manual_capture_ids: set[str] = field(default_factory=set, kw_only=True)

    @property
    def clip_id(self) -> str:
        return self.clip.id

    @property
    def match_id(self) -> str:
        return self.clip.match_id

    @property
    def source(self) -> str:
        return self.clip.source

    @property
    def path(self) -> Path:
        return Path(self.clip.path)

    @property
    def duration_ms(self) -> int:
        return max(0, round(self.clip.duration * 1000))

    @property
    def section_kind(self) -> str:
        if self.clip.kind == "full_match":
            return "full_match"
        if self.manual or self.clip.kind == "manual":
            return "manual"
        kind = self.event_summary.get("result_kind")
        if isinstance(kind, str) and kind in CLIP_TYPE_LABELS:
            return kind
        # Older favorites retain the generated title even if the original journal is gone.
        heading = self.title.partition(" · ")[0]
        if heading == "已保存片段":
            return "other"
        fallback = self.timeline_kind
        return next((key for key, label in CLIP_TYPE_LABELS.items() if label == heading),
                    fallback if fallback in CLIP_TYPE_LABELS else "other")

    @property
    def timeline_kind(self) -> str:
        if self.manual:
            return "manual"
        kind = self.clip.kind
        if kind not in {"kill", "death"}:
            return kind
        burst = self.event_summary.get("multikill_count")
        if type(burst) is int and burst >= 2:
            return "multikill"
        kills, deaths = self.event_summary.get("kill_count"), self.event_summary.get("death_count")
        if type(kills) is int and type(deaths) is int and kills == deaths == 1:
            return "trade"
        return kind


@dataclass
class MatchGroup:
    match_id: str
    label: str
    created_at: float
    clips: list[ReplayEntry]
    photos: list[Clip] = field(default_factory=list)
    overview_title: str = ""


def encounter_media_order(entry: ReplayEntry, kind: str):
    """Choose the same recording for an event in the vault, overview and analysis room."""
    preferred = {"kill": "multikill", "death": "death"}.get(kind)
    return entry.clip.kind == "full_match", entry.clip.kind != preferred, entry.duration_ms, entry.clip_id


def _records(path: Path):
    try:
        with path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    record = json.loads(line)
                    if isinstance(record, dict):
                        yield record
                except (ValueError, TypeError):
                    # A process may currently be appending the last line.
                    continue
    except FileNotFoundError:
        return


def _finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _clip(record: dict, directory: Path) -> Clip | None:
    try:
        clip = Clip(**{field.name: record[field.name] for field in fields(Clip) if field.name in record})
        if not all(isinstance(value, str) and value for value in
                   (clip.id, clip.match_id, clip.path, clip.source)):
            return None
        if not all(_finite(value) for value in (clip.duration, clip.estimated_start, clip.estimated_end,
                                               clip.requested_at, clip.completed_at, clip.confidence)):
            return None
        if (not isinstance(clip.event_times, list) or not all(_finite(t) for t in clip.event_times)
                or not isinstance(clip.count, int) or isinstance(clip.count, bool) or clip.count < 0
                or type(clip.review_priority) is not int or clip.review_priority not in (-1, 0, 1)):
            return None
        if any(not isinstance(getattr(clip, key, ""), str)
               for key in ("source_epoch", "selection_parent_id", "superseded_by")):
            return None
        encounter_times = getattr(clip, "encounter_times", [])
        death_times = getattr(clip, "death_times", [])
        source_ids = getattr(clip, "source_clip_ids", [])
        if (not isinstance(encounter_times, list) or not all(_finite(t) for t in encounter_times)
                or not isinstance(death_times, list) or not all(_finite(t) for t in death_times)
                or not isinstance(source_ids, list) or not all(isinstance(key, str) for key in source_ids)):
            return None
        path = Path(clip.path).expanduser()
        clip.path = str((directory / path if not path.is_absolute() else path).resolve())
        return clip
    except (TypeError, ValueError, OSError):
        return None


def _describe(clip: Clip, events: list[dict], window: float) -> tuple[str, dict]:
    kills, deaths, uncertain, seen = [], [], 0, set()
    for event in events:
        kind, at, count = event.get("kind"), event.get("observed_at"), event.get("count", 1)
        if (kind not in {"kill", "death"} or event.get("source") != clip.source or not _finite(at)
                or (clip.source_epoch and event.get("source_epoch") and event["source_epoch"] != clip.source_epoch)
                or not clip.estimated_start <= at <= clip.estimated_end
                or not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= 32):
            continue
        key = kind, at, count
        if key in seen:
            continue
        seen.add(key)
        if event.get("uncertain") or not _finite(event.get("confidence", 0)) or event.get("confidence", 0) <= 0:
            uncertain += count
            continue
        (kills if kind == "kill" else deaths).extend([at] * count)
    # Older journals may omit detections; the saved candidate remains positive
    # evidence. Do not add it again to detections of the same encounter.
    if clip.kind == "multikill" and clip.count > len(kills):
        times = [t for t in (getattr(clip, "encounter_times", []) or clip.event_times)
                 if clip.estimated_start <= t <= clip.estimated_end]
        if len(times) >= clip.count:
            kills = sorted(times)
    if clip.kind == "death" and not deaths:
        deaths = [t for t in clip.event_times if clip.estimated_start <= t <= clip.estimated_end]
    if is_trade(clip) and not kills:
        kills = [t for t in clip.event_times if clip.estimated_start <= t <= clip.estimated_end]
    deaths = sorted(set(deaths) | {t for t in clip.death_times if clip.estimated_start <= t <= clip.estimated_end})
    kills.sort()
    deaths.sort()
    burst_count, burst_end, count, previous = 0, None, 0, None
    for at in kills:
        crossing = [death for death in deaths if previous is not None and previous <= death < at]
        trade = (len(crossing) == 1 and at-crossing[0] <= TRADE_CONFIRM_SECONDS + 1e-9
                 and crossing[0]-previous <= window+1e-9)
        broken = (previous is None or (at-previous > window+1e-9 and not trade)
                  or (bool(crossing) and not trade))
        count = 1 if broken else count+1
        if count >= burst_count:
            burst_count, burst_end = count, at
        previous = at
    after = bool(deaths and burst_end is not None and deaths[-1] >= burst_end-TRADE_CONFIRM_SECONDS)
    if burst_count >= 2 and after:
        result_kind = "multikill_death"
    elif is_trade(clip):
        result_kind = "trade"
    elif kills and deaths and deaths[-1] >= kills[0]:
        result_kind = "kill_death"
    elif burst_count >= 2:
        result_kind = "multikill"
    elif kills:
        result_kind = "kill"
    elif deaths:
        result_kind = "death"
    else:
        result_kind = "other"
    heading = CLIP_TYPE_LABELS[result_kind] if result_kind != "other" else "已保存片段"
    counts = []
    if kills:
        counts.append(f"{len(kills)} 杀")
    if deaths:
        counts.append(f"{len(deaths)} 次阵亡")
    title = heading + (" · 识别 " + " / ".join(counts) if counts else " · 计数未确认")
    if clip.kind == "full_match":
        title = "整局录像" + ("（中途结束）" if clip.reason else "")
        if counts:
            title += " · 识别 " + " / ".join(counts)
    return title, {"result_kind": result_kind, "kill_count": len(kills), "death_count": len(deaths), "multikill_count": burst_count,
                   "uncertain_count": uncertain, "basis": "片段时间范围内的确定事件及已保存候选",
                   "window_seconds": window}


def recover_recorded_trades(clips, events, window=8.):
    """Rescore older saved death clips when the journal confirms both events in the footage."""
    groups = {}
    for record in events:
        kind, at = record.get("kind"), record.get("observed_at")
        confidence, count = record.get("confidence"), record.get("count", 1)
        if (record.get("uncertain") or kind not in {"kill", "death", "player_alive"}
                or not _finite(at) or not _finite(confidence) or confidence <= 0
                or type(count) is not int or count < 1):
            continue
        key = (record.get("match_id"), record.get("source"), record.get("source_epoch", ""))
        if key not in groups:
            groups[key] = Aggregator(window)
        groups[key].add(key[0], key[1], kind, at, confidence, count,
                        environmental="death_environment" in (record.get("reason") or ""))
    recovered = {(key, candidate.death_times[0]): candidate
                 for key, aggregate in groups.items() for candidate in aggregate.candidates
                 if candidate.kind in {"kill", "death"} and candidate.death_times}
    for clip in clips:
        key = (clip.match_id, clip.source, clip.source_epoch)
        candidate = recovered.get((key, clip.event_times[0])) if clip.kind == "death" and len(clip.event_times) == 1 else None
        if (candidate is not None and candidate.kind == "kill"
                and clip.estimated_start <= candidate.first <= candidate.last <= clip.estimated_end):
            yield replace(clip, kind="kill", count=1, event_times=candidate.times, death_times=candidate.death_times,
                          confidence=candidate.confidence)
        elif candidate is not None:
            yield replace(clip, review_priority=candidate.review_priority)
        else:
            yield clip


def _recording_date(clip: Clip, archive: dict) -> float | None:
    """Use original saved-file time, including after its cache file is removed."""
    owned = archive["owned"].get(clip.id, {})
    identity = owned.get("identity", {})
    stamp = identity.get("mtime_ns") if isinstance(identity, dict) else None
    if owned.get("path") == clip.path and _finite(stamp) and stamp > 0:
        return stamp / 1_000_000_000
    # Favorite metadata remembers the original's display date, not copy time.
    favorite = archive["favorites"].get(clip.id, {})
    stamp = favorite.get("created_at")
    if _finite(stamp) and stamp > 0:
        return stamp
    try:
        stamp = Path(clip.path).stat().st_mtime
        return stamp if _finite(stamp) and stamp > 0 else None
    except OSError:
        return None


def load_library(data_dir: Path, multikill_window: float = 8.0, *, max_clips=3, max_seconds=45.,
                 max_clip_seconds=60., only_match: str | None = None, play_death_fillers=True,
                 history=None) -> list[MatchGroup]:
    """Return all journaled clips, latest match first; never scan the Movies folder."""
    directory = Path(data_dir).expanduser().resolve()
    records: dict[str, tuple[int, Clip]] = {}
    first_match: dict[str, int] = {}
    for index, raw in enumerate(_records(directory / "clips.jsonl")):
        if only_match is not None and raw.get("match_id") != only_match:
            continue
        clip = _clip(raw, directory)
        if clip is None:
            continue
        first_match.setdefault(clip.match_id, index)
        records[clip.id] = (index, clip)
    try:
        archive = read_archive_index(directory)
    except StorageError:
        # Reads remain available even when deletion has been disabled by a bad
        # index. Never interpret corrupt ownership data as permission to delete.
        archive = {"owned": {}, "favorites": {}}
        if history is not None:
            history.cleanup_allowed = False
    favorites = {key: value for key, value in archive["favorites"].items() if value.get("enabled")}
    if history is not None:
        for item in archive["owned"].values():
            meta = item.get("clip") or {}
            if meta.get("match_id") and meta.get("kind") != "screenshot" and isinstance(item.get("path"), str):
                history.video_evidence[meta["match_id"]].add(Path(item["path"]))
    for key, favorite in favorites.items():
        metadata = favorite.get("clip", {})
        if only_match is not None and (not isinstance(metadata, dict) or metadata.get("match_id") != only_match):
            continue
        original = _clip(metadata, directory)
        if history is not None and isinstance(favorite.get("path"), str) and favorite["path"]:
            favorite_clip = original or records.get(key, (None, None))[1]
            if favorite_clip:
                history.media(favorite_clip.match_id, favorite["path"], favorite=True)
        if original is not None and key not in records:
            index = len(records)
            records[key] = (index, original)
            first_match.setdefault(original.match_id, index)
    # Resolve dates before hiding superseded caches or substituting favorites.
    # A newly rendered highlight must not turn an old game into today's game.
    full_dates, original_dates = defaultdict(list), defaultdict(list)
    for _, clip in records.values():
        if history is not None and clip.status in {"saved", "not_playable", "superseded"}:
            history.registered_ids.add(clip.id)
            public = (not clip.superseded_by and not clip.selection_parent_id and clip.status != "superseded"
                      and not archive["owned"].get(clip.id, {}).get("deleted"))
            history.media(clip.match_id, clip.path, public=public, photo_id=clip.id if clip.kind == "screenshot" else None)
        original = not clip.source_clip_ids and not clip.selection_parent_id
        if clip.kind != "full_match" and not original:
            continue
        stamp = _recording_date(clip, archive)
        if stamp is not None:
            (full_dates if clip.kind == "full_match" else original_dates)[clip.match_id].append(stamp)
    for key, (index, clip) in list(records.items()):
        owned = archive["owned"].get(key, {})
        favorite = favorites.get(key)
        if getattr(clip, "selection_parent_id", "") and not favorite:
            records.pop(key)
            continue
        if favorite and _matches(favorite.get("path", ""), favorite.get("identity")):
            # A favorite always plays its independent permanent copy. Its clip
            # identity is unchanged so commands resolve through the trusted index.
            clip.path = favorite["path"]
            if clip.status == "superseded":
                clip.status = "saved"
        elif clip.status == "superseded":
            records.pop(key)
        elif owned.get("deleted") and not favorite:
            records.pop(key)
    # Both journal updates and duplicate paths are collapsed, last record wins.
    by_path = {}
    for index, clip in sorted(records.values()):
        by_path[clip.path] = (index, clip)
    wanted = {clip.match_id for _, clip in by_path.values()}
    events: dict[str, list[dict]] = defaultdict(list)
    selected: dict[str, list[str]] = {}
    captures = defaultdict(list)
    photos = defaultdict(list)
    for record in _records(directory / "events.jsonl"):
        if history is not None:
            history.event(record)
        if (record.get("type") == "detection" and record.get("match_id") in wanted
                and record.get("kind") in {"kill", "death", "player_alive"}):
            events[record["match_id"]].append(record)
        elif (record.get("type") == "switch_video_requested" and record.get("match_id") in wanted
              and _finite(record.get("observed_at")) and isinstance(record.get("capture_id"), str)):
            captures[record["match_id"]].append(record)
        elif record.get("type") == "playlist_selected" and record.get("match_id") in wanted:
            ids = record.get("clip_ids")
            if isinstance(ids, list) and all(isinstance(key, str) for key in ids):
                selected[record["match_id"]] = list(dict.fromkeys(ids))
    matches: dict[str, list[ReplayEntry]] = defaultdict(list)
    for _, clip in sorted(by_path.values()):
        try:
            modified = Path(clip.path).stat().st_mtime
            limit = FULL_MATCH_MAX_DURATION if clip.kind == "full_match" else 120
            available = readable(clip.path) and clip.status == "saved" and 0 < clip.duration <= limit
        except FileNotFoundError:
            # The journal is an audit trail, not a claim that a file still
            # exists. Hide externally deleted files without erasing history.
            continue
        except OSError:
            available, modified = False, 0.0
        if clip.kind == "screenshot":
            if clip.status == "saved" and readable(clip.path):
                photos[clip.match_id].append(clip)
            continue
        title, summary = _describe(clip, events[clip.match_id], max(.001, multikill_window))
        favorite = favorites.get(clip.id, {})
        if favorite and isinstance(favorite.get("title"), str) and isinstance(favorite.get("event_summary"), dict):
            title, summary = favorite["title"], favorite["event_summary"]
        matches[clip.match_id].append(ReplayEntry(clip, title, summary, available,
                                               favorite.get("created_at", modified) if favorite else modified,
                                               favorite=bool(favorite)))
    result = []
    for match_id in sorted(matches.keys() | photos.keys(), key=first_match.__getitem__, reverse=True):
        entries = sorted(matches[match_id], key=lambda entry: (entry.clip.kind != "full_match", entry.clip.estimated_start))
        for capture in captures[match_id]:
            at = capture["observed_at"]
            if "window_start" in capture:
                start = capture_start(capture)
                # A raw OBS buffer can contain the previous long press or time
                # after this press. Publish only cuts within the requested range.
                entries = [e for e in entries if e.favorite or e.clip.kind != "manual"
                           or e.clip.candidate_id != capture["capture_id"]
                           or matches_capture_window(e.clip, start, at, partial=True)]
                for entry in entries:
                    if (entry.clip.kind == "manual" and entry.clip.candidate_id == capture["capture_id"]
                            and entry.clip.estimated_start > start+CAPTURE_FRAME_TOLERANCE):
                        entry.event_summary["manual_partial_seconds"] = entry.clip.duration
            covered = next((e for e in entries if e.available and not e.clip.superseded_by
                            and not e.clip.selection_parent_id and e.clip.kind in {"multikill", "death", "kill"}
                            and (e.source, e.clip.source_epoch) == (capture.get("source"), capture.get("source_epoch"))
                            and reusable_capture(e.clip, capture)), None)
            if covered:
                covered.manual = True
                covered.manual_capture_ids.add(capture["capture_id"])
                entries = [e for e in entries if e.favorite or e.clip.kind != "manual"
                           or e.clip.candidate_id != capture["capture_id"]]
        for entry in entries:
            if entry.clip.kind == "manual" or entry.manual:
                entry.manual = True
                if not entry.title.startswith("手动记录"):
                    has_events = entry.event_summary.get("kill_count") or entry.event_summary.get("death_count")
                    entry.title = ("手动记录 · " + entry.title if has_events or entry.clip.kind != "manual"
                                   else "手动记录")
                partial = entry.event_summary.get("manual_partial_seconds")
                if _finite(partial) and "素材仅有" not in entry.title:
                    seconds = f"{partial:.1f}".removesuffix(".0")
                    entry.title += f" · 素材仅有 {seconds} 秒"
        ids = selected.get(match_id)
        basis = "当局自动精选"
        if ids is None:
            # Old logs have no authoritative selection record. Explicitly label
            # this as a recommendation, not a claim about what was broadcast.
            candidates = (replace(entry.clip, played=False) for entry in entries if entry.available)
            ids = [clip.id for clip in select_clips(list(recover_recorded_trades(candidates, events[match_id],
                   multikill_window)), match_id, max_clips, max_seconds, max_clip_seconds,
                   play_death_fillers=play_death_fillers)]
            basis = "按当前设置推荐"
        for entry in entries:
            entry.selection_basis = basis
            if entry.clip_id in ids:
                entry.selected_rank = ids.index(entry.clip_id) + 1
        dates = full_dates.get(match_id) or original_dates.get(match_id)
        created_at = (min(dates) if full_dates.get(match_id) else max(dates)) if dates else min(
            (entry.created_at for entry in entries), default=0.)
        date = datetime.fromtimestamp(created_at).strftime("%m月%d日 %H:%M") if created_at else "时间未知"
        full = sum(entry.clip.kind == "full_match" for entry in entries)
        parts = []
        if full:
            parts.append(f"{full} 场整局")
        if len(entries) > full:
            parts.append(f"{len(entries)-full} 段回放")
        if photos[match_id]:
            parts.append(f"{len(photos[match_id])} 张截图")
        description = " · ".join(parts)
        result.append(MatchGroup(match_id, f"{date} · {description} · {match_id[:6]}", created_at, entries,
                                 sorted(photos[match_id], key=lambda photo: photo.estimated_start),
                                 overview_title=f"{date} · {match_id[:6]}"))
    return result


def referenced_media_paths(data_dir: Path) -> set[str]:
    """Known journal/favorite paths only, including missing files (worker only)."""
    directory = Path(data_dir).expanduser().resolve()
    paths = set()
    for raw in _records(directory / "clips.jsonl"):
        clip = _clip(raw, directory)
        if clip is not None:
            paths.add(clip.path)
    try:
        favorites = read_archive_index(directory)["favorites"]
    except StorageError:
        favorites = {}
    for item in favorites.values():
        path = item.get("path")
        if isinstance(path, str) and path:
            paths.add(str(Path(path).expanduser().resolve()))
    return paths


def media_file_signature(paths) -> tuple:
    """Run off the UI thread; detects deletion/replacement and later restore."""
    result = []
    for path in sorted(paths):
        try:
            info = Path(path).stat()
            result.append((path, info.st_ino, info.st_size, info.st_mtime_ns, info.st_mode))
        except OSError as exc:
            result.append((path, "unavailable", exc.errno))
    return tuple(result)


def thumbnail_cache_path(entry: ReplayEntry, cache_dir: Path) -> Path:
    stat = entry.path.stat()
    digest = hashlib.sha256(f"{entry.path}|{stat.st_mtime_ns}|{stat.st_size}|thumb-v1".encode()).hexdigest()
    return Path(cache_dir) / f"{digest}.jpg"


def ensure_thumbnail(entry: ReplayEntry, cache_dir: Path) -> Path | None:
    """Decode one frame into a content-versioned 384 px JPEG cache (worker only)."""
    if not entry.available:
        return None
    import cv2

    try:
        target = thumbnail_cache_path(entry, cache_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file() and target.stat().st_size:
            return target
        capture = cv2.VideoCapture(str(entry.path))
        try:
            # An event-adjacent frame is more useful than a possibly black lead-in.
            offset = min(max(entry.clip.duration * .55, 0), max(0, entry.clip.duration - .1))
            capture.set(cv2.CAP_PROP_POS_MSEC, offset * 1000)
            ok, frame = capture.read()
            if not ok:
                capture.set(cv2.CAP_PROP_POS_MSEC, 0)
                ok, frame = capture.read()
            if not ok or frame is None:
                return None
            height, width = frame.shape[:2]
            frame = cv2.resize(frame, (384, max(1, round(height * 384 / width))), interpolation=cv2.INTER_AREA)
            ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 82])
            if not ok:
                return None
            temporary = target.with_suffix(".tmp")
            temporary.write_bytes(encoded.tobytes())
            temporary.replace(target)
            return target
        finally:
            capture.release()
    except (OSError, ValueError, cv2.error):
        return None
