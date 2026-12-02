"""Read the overview and replay vault from the same match journal and media identities."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time
from typing import TYPE_CHECKING

from .battle_attribution import OPPONENTS, RECORD_TYPE, annotated_encounters, journal_encounters, opponent_label, valid_choice
from .clips import journal_lock
from .monitor_presenter import _event_text, _number, _timestamp, presented_events
from .replay_library import encounter_media_order
from .storage import ArchiveStore, StorageError, _identity, _matches, _unlink_verified

if TYPE_CHECKING:
    from .replay_library import MatchGroup


RECENT_MATCH_LIMIT = 8


def _revision(directory):
    result = []
    for name in ("events.jsonl", "clips.jsonl", "archive-index.json"):
        try:
            info = (directory / name).lstat()
        except FileNotFoundError:
            result.append(None)
        else:
            result.append((info.st_ino, info.st_mtime_ns, info.st_size))
    return tuple(result)


def _confirmed_missing(path):
    """A missing recording is conclusive only while its volume or share is accessible."""
    if len(path.parts) >= 3 and path.parts[1] == "Volumes" and not Path(*path.parts[:3]).is_mount():
        return False
    try:
        path.stat()
    except FileNotFoundError:
        if os.name == "nt" and path.anchor:
            try:
                Path(path.anchor).stat()
            except OSError:
                return False
        return True
    except OSError:
        pass
    return False


class HistoryScan:
    """Filled during the existing background library scan; the GUI only sees a finished snapshot."""

    def __init__(self, directory):
        self.directory = Path(directory)
        self.revision = _revision(self.directory)
        self.cleanup_allowed = True
        self.events = {}
        self.analyses = {}
        self.self_weapons = {}
        self.attributions = defaultdict(dict)
        self.analysis_dirs = {}
        self.paths = defaultdict(set)
        self.public_paths = defaultdict(set)
        self.registered_ids = set()
        self.logged = set()
        self.cleared = set()
        self.photos = defaultdict(dict)
        self.photo_saves = defaultdict(set)
        self.video_evidence = defaultdict(set)
        self.favorites = set()
        self.started = {}
        self.ended = set()
        self.touched = {}
        self.pending = defaultdict(set)
        self.story_signals = defaultdict(list)

    def media(self, match_id, path, *, public=True, photo_id=None, favorite=False):
        self.paths[match_id].add(Path(path))
        if photo_id:
            self.photos[match_id][Path(path)] = photo_id
        if favorite:
            self.favorites.add(match_id)
        if public:
            self.public_paths[match_id].add(Path(path))

    def event(self, record):
        key = record.get("match_id")
        if isinstance(key, str) and key:
            kind = record.get("type")
            if kind == "player_weapon_recognized":
                name, stamp = record.get("main_weapon"), _number(record.get("recorded_at"))
                if isinstance(name, str) and name and stamp is not None:
                    self.self_weapons[key] = (stamp, name)
                return
            if kind == RECORD_TYPE:
                epoch, identity, choice = (record.get(field) for field in ("source_epoch", "encounter_key", "choice"))
                if (isinstance(epoch, str) and epoch and isinstance(identity, str) and
                        re.fullmatch(r"(kill|death):-?\d+:\d+", identity) and valid_choice(identity.split(":")[0], choice)):
                    choices = self.attributions[key].setdefault(epoch, {})
                    if choice == "reset":
                        choices.pop(identity, None)
                    else:
                        choices[identity] = choice
                return
            if kind == "match_start":
                self.started[key] = record.get("source_epoch")
            if kind in {"match_ended", "full_record_saved", "playlist_selected"}:
                self.ended.add(key)
            if (stamp := _number(record.get("recorded_at"))) is not None:
                self.touched[key] = max(stamp, self.touched.get(key, 0))
            if kind == "switch_photo_saved" and isinstance(record.get("path"), str):
                self.photo_saves[key].add(Path(record["path"]))
            media = record.get("clip") if kind == "save_completed" else record if kind == "full_record_saved" else None
            if isinstance(media, dict) and isinstance(media.get("path"), str) and media.get("path"):
                self.video_evidence[key].add(Path(media["path"]))
            if kind == "save_queued" and isinstance(record.get("candidate"), dict):
                self.pending[key].add(record["candidate"].get("id"))
            elif kind == "save_requested":
                self.pending[key].add(record.get("candidate_id"))
            elif kind in {"save_completed", "save_failed", "save_timeout", "save_cancelled", "save_skipped", "save_rejected"}:
                clip = record["clip"] if isinstance(record.get("clip"), dict) else {}
                self.pending[key].discard(clip.get("candidate_id") or record.get("candidate_id"))
            elif kind == "full_record_started":
                self.pending[key].add("full_match")
            elif kind in {"full_record_saved", "full_record_failed", "full_record_released"}:
                self.pending[key].discard("full_match")
            if kind in {"team_wipe", "equipment_roster"} or (kind == "detection" and record.get("kind") == "player_alive"):
                self.story_signals[key].append(record)
            if _event_text(record, {}) is not None:
                self.logged.add(key)
                self.events.setdefault(key, []).append(record)

    def empty_games(self, protected_match=None):
        """Return only retired match records and their verified, app-created screenshots."""
        if not self.cleanup_allowed:
            return {}
        shared = Counter(path for paths in self.paths.values() for path in paths)
        latest = next(reversed(self.started), None)
        result = {}
        for key in self.logged - self.favorites - {protected_match}:
            if not re.fullmatch("[0-9a-f]{32}", key):
                continue
            if key not in self.started and key not in self.ended:
                continue
            if self.pending.get(key):
                continue
            last = self.touched.get(key)
            if last and time.time() - last < 120:
                continue
            if key == latest and (key not in self.ended or last is None):
                continue
            if key not in self.ended and (not latest or not self.started.get(key) or
                    self.started.get(latest) == self.started[key]):
                continue
            photos = self.photos.get(key, {})
            paths = self.paths.get(key, set()) | self.photo_saves.get(key, set()) | self.video_evidence.get(key, set())
            if any(not _confirmed_missing(p) for p in paths - photos.keys()):
                continue
            existing = {}
            for path, identity in photos.items():
                if _confirmed_missing(path):
                    continue
                if (not re.fullmatch("[0-9a-f]{32}", identity) or shared[path] != 1
                        or path not in self.photo_saves.get(key, ())
                        or path.parent.name != key or path.parent.parent.name != "截图"
                        or path.parent.parent.parent.name.casefold() != "splareplay"
                        or not re.fullmatch(r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}_" + identity[:12] + r"\.jpg", path.name)):
                    break
                try:
                    existing[path] = _identity(path)
                except (OSError, StorageError):
                    break
            else:
                result[key] = existing
        return result

    def _retire_empty(self, plan):
        # Stage both files first. Publish events last, so a failed screenshot removal
        # or interrupted cleanup can safely retry from the same match/session evidence.
        staged = {}
        try:
            for filename in ("events.jsonl", "clips.jsonl"):
                target = self.directory / filename
                if not target.exists():
                    continue
                if not stat.S_ISREG(target.lstat().st_mode):
                    return False
                fd, name = tempfile.mkstemp(prefix=".empty-game-", dir=self.directory)
                staged[target] = Path(name)
                with os.fdopen(fd, "wb") as output, target.open("rb") as source:
                    for line in source:
                        try:
                            row = json.loads(line)
                        except (ValueError, UnicodeError):
                            row = None
                        if (isinstance(row, dict) and isinstance(row.get("match_id"), str)
                                and row["match_id"] in plan and
                                (filename == "events.jsonl" or row.get("kind") == "screenshot")):
                            continue
                        output.write(line)
                    output.flush()
                    os.fsync(output.fileno())
            with ArchiveStore(self.directory)._locked(), journal_lock(self.directory, exclusive=True):
                if self.revision != _revision(self.directory):
                    return False
                for key, pictures in plan.items():
                    known = self.paths.get(key, set()) | self.photo_saves.get(key, set()) | self.video_evidence.get(key, set())
                    if not all(_confirmed_missing(p) for p in known - pictures.keys()):
                        return False
                    if not all(_matches(p, ident) for p, ident in pictures.items()):
                        return False
                for pictures in plan.values():
                    for p, ident in pictures.items():
                        _unlink_verified(p, ident)
                for target, replacement in reversed(staged.items()):
                    os.replace(replacement, target)
                self.revision = _revision(self.directory)
            return True
        finally:
            for path in staged.values():
                path.unlink(missing_ok=True)

    def reconcile(self, groups, protected_match=None):
        if not self.cleanup_allowed:
            return
        plan = self.empty_games(protected_match)
        try:
            if plan and self._retire_empty(plan):
                self.cleared.update(plan)
                for key in plan:
                    self.events.pop(key, None)
                    self.logged.discard(key)
                groups[:] = [g for g in groups if g.match_id not in plan]
        except (OSError, StorageError):
            return
        # A sample report can enrich an existing archive. It cannot resurrect cleared games.
        available = {g.match_id for g in groups if g.match_id in self.events}
        for path in sorted((self.directory / "battle-samples").glob("*/*/encounters.json")):
            key = path.parent.name
            if key not in available or (key == protected_match and key not in self.ended):
                continue
            try:
                if path.stat().st_size > 2_000_000:
                    continue
                report = json.loads(path.read_text(encoding="utf-8"))
                epochs = {r.get("source_epoch") for r in self.events[key]}
                if (isinstance(report, dict) and report.get("match_id") == key
                        and report.get("source_epoch") in epochs and _number(report.get("first_observed_at")) is not None
                        and isinstance(report.get("players"), list) and isinstance(report.get("events"), list)):
                    self.analyses[key] = report
                    self.analysis_dirs[key] = path.parent
            except (OSError, ValueError):
                continue
        for key in available & self.attributions.keys():
            if key != protected_match or key in self.ended:
                self._apply_attributions(key)
        candidates = self.paths.keys() - {g.match_id for g in groups} - {protected_match} - self.cleared - {
            k for k in self.started.keys() | self.pending.keys() if re.fullmatch("[0-9a-f]{32}", k) and k in self.logged}
        hidden = {key for key in candidates if all(map(_confirmed_missing, self.public_paths[key]))}
        if not hidden:
            return
        missing = {key for key in hidden if all(map(_confirmed_missing, self.paths[key]))}
        try:
            if self.revision != _revision(self.directory):
                return
            if missing & self.logged and not self._prune(missing & self.logged):
                return
        except (OSError, StorageError):
            # A read-only archive or an inconclusive scan must remain recoverable.
            return
        self.cleared.update(hidden)
        for key in hidden:
            self.events.pop(key, None)

    def _apply_attributions(self, key):
        original = self.analyses.get(key, {})
        records = self.events[key]
        epoch = original.get("source_epoch") or self.started.get(key) or next(
            (r["source_epoch"] for r in records if r.get("source_epoch")), None)
        choices = self.attributions[key].get(epoch)
        if not choices:
            return
        records = [r for r in records if r.get("source_epoch") == epoch and not r.get("uncertain")]
        zero = original.get("first_observed_at")
        if zero is None:
            zero = next((_timestamp(r) for r in records if r.get("type") == "match_start" and _timestamp(r) is not None),
                        min((_timestamp(r) for r in records if _timestamp(r) is not None), default=None))
        if zero is None:
            return
        rows = original.get("events")
        if rows is None:
            rows = journal_encounters(records, zero)
            # The room can enrich these journal detections from the full recording.
            original = {**original, "journal_only_events": True}
        self.analyses[key] = {**original, "match_id": key, "source_epoch": epoch, "first_observed_at": zero,
                              "players": original.get("players", []),
                              "events": list(annotated_encounters(rows, zero, choices, records))}

    def _prune(self, keys):
        path = self.directory / "events.jsonl"
        if not stat.S_ISREG(path.lstat().st_mode):
            return False
        fd, name = tempfile.mkstemp(prefix=".match-events-", dir=self.directory)
        try:
            with os.fdopen(fd, "wb") as output, path.open("rb") as source:
                for line in source:
                    try:
                        record = json.loads(line)
                    except (ValueError, UnicodeDecodeError):
                        record = None
                    if not (isinstance(record, dict) and isinstance(record.get("match_id"), str)
                            and record["match_id"] in keys and (record.get("type") == RECORD_TYPE
                                                               or _event_text(record, {}) is not None)):
                        output.write(line)
                output.flush()
                os.fsync(output.fileno())
            # No writing is blocked while the old journal is filtered. Revalidate the
            # snapshot, favorites and missing files immediately before publishing it.
            with ArchiveStore(self.directory)._locked(), journal_lock(self.directory, exclusive=True):
                if self.revision != _revision(self.directory):
                    return False
                if not all(_confirmed_missing(path) for key in keys for path in self.paths[key]):
                    return False
                os.replace(name, path)
                return True
        finally:
            Path(name).unlink(missing_ok=True)


@dataclass(frozen=True)
class MediaTarget:
    match_id: str
    media_id: str
    offset_ms: int = 0
    photo: bool = False


@dataclass(frozen=True)
class OverviewRow:
    time: str
    title: str
    detail: str
    target: MediaTarget | None


@dataclass(frozen=True)
class OverviewView:
    match_id: str
    group: MatchGroup | None
    title: str
    offset: int
    total: int
    locked: bool
    rows: tuple[OverviewRow, ...]
    summary: tuple[str, ...]
    history_breakdown: str = ""
    battle_story: dict | None = None


def record_kind(match_id, group, live_id=None):
    if match_id.startswith("free-"):
        return "自由操作"
    if group and any(entry.available for entry in group.clips):
        return "有录像"
    if group and group.photos:
        return "仅截图"
    if match_id == live_id:
        return "进行中"
    if group and group.clips:
        return "录像不可用"
    return "仅事件"


def record_breakdown(ids, groups, live_id=None):
    by_id = {group.match_id: group for group in groups}
    counts = Counter(record_kind(mid, by_id.get(mid), live_id) for mid in ids)
    return " · ".join(f"{counts[k]} {unit}{k}" for k, unit in (
        ("有录像", "场"), ("仅截图", "场"), ("仅事件", "场"), ("进行中", "场"),
        ("录像不可用", "场"), ("自由操作", "组")) if counts[k])


def _compatible(event, clip):
    return (not event.get("source") or event["source"] == clip.source) and (
        not event.get("source_epoch") or not clip.source_epoch or event["source_epoch"] == clip.source_epoch)


def _target(event, group):
    if not group:
        return None
    at = _timestamp(event)
    kind = event.get("type")
    if kind == "switch_photo_saved":
        photos = [p for p in group.photos if _compatible(event, p)]
        photo = next((p for p in photos if p.id == event.get("photo_id") or p.path == event.get("path")), None)
        if photo is None:
            matches = [p for p in photos if p.estimated_start == at]
            photo = matches[0] if len(matches) == 1 else None
        return MediaTarget(group.match_id, photo.id, photo=True) if photo else None

    meta = event.get("clip") if isinstance(event.get("clip"), dict) else {}
    key = meta.get("id") or event.get("clip_id") or event.get("capture_id")
    choices = [entry for entry in group.clips if entry.available and _compatible(event, entry.clip)]
    if key:
        exact = next((entry for entry in choices if entry.clip_id == key), None)
        entry = exact or next((e for e in choices if key in e.clip.source_clip_ids
                               or e.clip.candidate_id == key or key in e.manual_capture_ids), None)
        if not entry:
            return None
        # A completed save / later playback is often logged after the action.
        if kind in {"save_completed", "play_started", "play_finished"}:
            moments = meta.get("event_times") or entry.clip.event_times
            at = _number(moments[-1]) if isinstance(moments, (list, tuple)) and moments else None
    else:
        if at is None or kind not in {"detection", "match_start", "match_ended"}:
            return None
        choices = [e for e in choices if e.clip.estimated_start <= at <= e.clip.estimated_end]
        if not event.get("source_epoch") and len({e.clip.source_epoch for e in choices if e.clip.source_epoch}) > 1:
            return None
        if not event.get("source") and len({e.source for e in choices}) > 1:
            return None
        entry = min(choices, key=lambda e: encounter_media_order(e, event.get("kind")), default=None)
        if not entry:
            return None
    offset = round((at - entry.clip.estimated_start) * 1000) if at is not None else 0
    return MediaTarget(group.match_id, entry.clip_id, max(0, min(offset, entry.duration_ms - 1)))


def _analyzed_history(events, analysis):
    zero, epoch = analysis["first_observed_at"], analysis["source_epoch"]
    players = {p["id"]: p for p in analysis["players"] if isinstance(p, dict) and isinstance(p.get("id"), str)}
    details, extra = defaultdict(list), []
    source = next((e.get("source") for e in events if e.get("source_epoch") == epoch and e.get("source")), None)
    for item in analysis["events"]:
        if not isinstance(item, dict) or item.get("kind") not in ("death", "kill") or _number(item.get("at")) is None:
            continue
        kind, delta = item["kind"], item["at"]
        pid = item.get("opponent")
        player = players.get(pid, {})
        name = opponent_label(player.get("name"), pid)
        weapon = player.get("main_weapon")
        opponent = f"{name}（{weapon}）" if weapon else name
        if kind == "kill":
            text = f"击倒了{opponent}"
        elif item.get("cause_type") == "environment":
            text = f"环境阵亡 · {item.get('cause') or '环境原因'}"
        else:
            text = f"被{opponent}击倒"
            if item.get("cause"):
                text += f"，致因是{item['cause']}"
        if item.get("manualAttribution"):
            text += "（手动标记）"
        marker = (epoch, kind, round(delta, 3))
        details[marker].append(text)
        if item.get("origin") == "movie_recheck" and _number(item.get("confidence")):
            extra.append({"type": "detection", "match_id": analysis["match_id"], "source_epoch": epoch,
                          "observed_at": zero + delta, "source": source, "kind": kind, "confidence": item["confidence"], "count": 1})
    return [*events, *extra], details


def match_report(match_id, events, group, analysis=None):
    rows, encounters, kills, deaths = [], set(), 0, 0
    life_kills = longest_life = 0
    last_death = quickest_return = None
    last_source = None
    details = {}
    if analysis and analysis.get("match_id") == match_id:
        events, details = _analyzed_history(events, analysis)
    for raw, when, title, detail in presented_events(events, match_id):
        at = _timestamp(raw)
        if raw["type"] == "detection" and at is not None and details:
            annotations = details.get((raw.get("source_epoch"), raw.get("kind"), round(at-analysis["first_observed_at"], 3)))
            if annotations:
                detail = "、".join(annotations) + "。"
        rows.append(OverviewRow(when, title, detail, _target(raw, group)))
        if raw["type"] == "detection" and raw.get("kind") in {"kill", "death"}:
            encounter = (raw.get("source"), raw.get("source_epoch"), raw["kind"], _timestamp(raw))
            if encounter[3] is not None and encounter in encounters:
                continue
            encounters.add(encounter)
            source = encounter[:2]
            if source != last_source:
                life_kills, last_death, last_source = 0, None, source
            if raw["kind"] == "kill":
                kills += int(raw["count"])
                life_kills += int(raw["count"])
                longest_life = max(longest_life, life_kills)
                if last_death is not None and encounter[:2] == last_death[:2] and encounter[3] is not None:
                    elapsed = encounter[3] - last_death[3]
                    # A simultaneous trade is not evidence that the player returned to combat.
                    if elapsed > 2:
                        quickest_return = elapsed if quickest_return is None else min(quickest_return, elapsed)
                        last_death = None
            else:
                deaths += 1
                last_death = encounter if encounter[3] is not None else None
                life_kills = 0
    summary = []
    if encounters:
        summary.append(f"已识别击倒 {kills} 次 · 本人阵亡 {deaths} 次")
        if longest_life > 1 and deaths:
            summary.append(f"最长一段累计击倒 {longest_life} 次，期间未记录到本人阵亡")
        if quickest_return is not None:
            summary.append(f"从阵亡到再次击倒对手，最短间隔 {quickest_return:.0f} 秒")
    if analysis and details:
        opponents = {p["id"]: p for p in analysis["players"] if isinstance(p, dict) and p.get("team") == "enemy" and p.get("id")}
        for event in analysis["events"]:
            pid = event.get("opponent") if isinstance(event, dict) else None
            if pid in OPPONENTS and pid not in opponents:
                opponents[pid] = {}
        for pid, player in opponents.items():
            duels = [e for e in analysis["events"] if isinstance(e, dict) and e.get("opponent") == pid]
            if duels:
                our = sum(e.get("kind") == "kill" for e in duels)
                their = sum(e.get("kind") == "death" for e in duels)
                name = opponent_label(player.get("name"), pid)
                summary.append(f"{name} · {player.get('main_weapon') or '主武器未知'} · 我击倒 {our} 次，被对方击倒 {their} 次")
    if group:
        bursts = [e.clip.count for e in group.clips if e.clip.kind == "multikill"]
        if bursts:
            summary.append(f"已保存的最长连杀为 {max(bursts)} 杀")
        if not rows:
            # Older/imported media may have no recognizer log. Retain what the files prove.
            media = [(e.clip.estimated_start, e.title, MediaTarget(match_id, e.clip_id) if e.available else None)
                     for e in group.clips]
            media += [(p.estimated_start, "手柄截图", MediaTarget(match_id, p.id, photo=True)) for p in group.photos]
            for _, title, target in sorted(media, key=lambda item: item[0]):
                rows.append(OverviewRow("时间未记录", "媒体已归档", title, target))
    return tuple(rows), tuple(summary)


def merge_events(saved, live):
    if not live:
        return saved
    # The controller and the journal contain the same records. Overlap should count once.
    def identity(event):
        return json.dumps(event, ensure_ascii=False, sort_keys=True)
    known = {identity(event) for event in saved}
    return [*saved, *(event for event in live if identity(event) not in known)]


def recent_ids(groups, history, live_id):
    """Merge two ordered sources; monotonic timestamps never become calendar dates."""
    dated_media = {g.match_id: g.created_at for g in groups}
    stamped, previous = [], 0.
    for key, records in history.items():
        if key.startswith("free-") or key == live_id:
            continue
        date = _number(records[0].get("recorded_at")) if records else None
        # For undated older records keep journal order, anchored by the previous
        # game when interleaving media-only imports. This date is never displayed.
        previous = date or dated_media.get(key) or previous
        stamped.append((key, previous))
    imports = iter(g for g in groups if g.match_id not in history and g.match_id != live_id
                   and not g.match_id.startswith("free-"))
    media = next(imports, None)
    recent = [live_id] if live_id else []
    while len(recent) < RECENT_MATCH_LIMIT and (stamped or media is not None):
        if media is not None and (not stamped or media.created_at > stamped[-1][1]):
            recent.append(media.match_id)
            media = next(imports, None)
        else:
            recent.append(stamped.pop()[0])
    return tuple(recent)


def event_only_title(match_id, events):
    for event in events:
        stamp = event.get("recorded_at")
        if isinstance(stamp, (int, float)) and stamp > 0:
            try:
                return datetime.fromtimestamp(stamp).strftime("%m月%d日 %H:%M") + " · " + match_id[:6]
            except (OverflowError, ValueError, OSError):
                continue
    return "对局记录 · " + match_id[:6]
