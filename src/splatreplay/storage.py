"""Owned replay retention and durable favorites; never scan or purge a folder.

Call registration only for a newly completed save, after Journal.clip. Slow copy
and cleanup work belongs on a background worker. The index lock serializes it
with favorite changes from the library UI.
"""
from __future__ import annotations

from collections import defaultdict
import copy
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
import ctypes
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time

from .file_locks import lock_file, open_lock, unlock_file

from .obs import OBSError


from .config import managed_media_root

_SELECTION_CACHE = Path("private", "runtime", "selection-cache")


class StorageError(RuntimeError):
    pass


def storage_layout(cfg) -> dict:
    """Display the effective root and managed media folders without creating them.

    OBS initially writes to the root shared with ordinary manual recordings.
    Only completed saves owned by this application are filed into subfolders.
    An unset root stays explicit instead of implying the journal stores media.
    """
    root = cfg.recording_directory
    managed = managed_media_root(root) if root is not None else None
    return {"root": root,
            "raw_cache": managed / "原始缓存" if managed else None,
            "full_matches": managed / "整局" if managed else None,
            "highlights": managed / "片段" if managed else None,
            "favorites": cfg.favorite_directory}


def _rename_exclusive(source, destination):
    """Same-volume move, with no overwrite and no second copy of video bytes."""
    if os.name == "nt":
        # Windows rename is exclusive, including on exFAT.
        os.rename(_path(source), _path(destination))
        return
    source_fd = os.open(source.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    target_fd = None
    try:
        target_fd = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        if sys.platform == "darwin":
            # macOS SDK sys/stdio.h: RENAME_EXCL=4, renameatx_np is available
            # since macOS 10.12. It also supports non-hardlink volumes such as
            # exFAT, unlike a link/unlink implementation of exclusive rename.
            rename = ctypes.CDLL(None, use_errno=True).renameatx_np
            rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            rename.restype = ctypes.c_int
            if rename(source_fd, os.fsencode(source.name), target_fd, os.fsencode(destination.name), 4):
                error = ctypes.get_errno()
                raise OSError(error, os.strerror(error))
        else:
            # Portable POSIX fallback: both names reference the same inode,
            # never a second media copy. O_EXCL semantics are provided by link.
            os.link(source.name, destination.name, src_dir_fd=source_fd,
                    dst_dir_fd=target_fd, follow_symlinks=False)
            try:
                os.unlink(source.name, dir_fd=source_fd)
            except OSError:
                os.unlink(destination.name, dir_fd=target_fd)
                raise
    finally:
        if target_fd is not None:
            os.close(target_fd)
        os.close(source_fd)


def organize_saved_media(cfg, path, match_id, clip_id, *, full_match=False) -> Path:
    """File a newly completed, positively owned OBS save before journaling it.

    Callers keep and register the original path if this fails. Never call this
    on startup, historical entries, ambiguous replay completions, or recordings
    started manually. Existing files and cross-volume destinations are refused.
    """
    source = _path(path)
    root = cfg.recording_directory
    if root is None:
        # Offline/legacy callers have not verified OBS's recording directory.
        return source
    root = _path(root)
    if source.parent != root:
        raise StorageError("文件不在本次确认的 OBS 保存目录，已保留原位置")
    if not str(match_id) or not str(clip_id):
        raise StorageError("录像缺少对局或文件标识，已保留原位置")
    def safe(value):
        return re.sub(r"[^\w\-]+", "_", str(value), flags=re.UNICODE).strip("_")[:80] or "录像"
    category = "full_matches" if full_match else "raw_cache"
    directory = storage_layout(cfg)[category] / safe(match_id)
    identity = _identity(source)
    _path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    _path(directory)
    if directory.stat().st_dev != identity["device"]:
        raise StorageError("分类目录与 OBS 录像不在同一磁盘，已保留原位置")
    label = "整局" if full_match else "缓存"
    filename = f"{source.stem}_{safe(match_id)[:6]}_{label}_{safe(clip_id)[:12]}{source.suffix}"
    destination = directory / filename
    if _identity(source) != identity:
        raise StorageError("录像仍在写入或已变化，已保留原位置")
    try:
        _rename_exclusive(source, destination)
    except OSError as exc:
        raise StorageError("录像分类归档暂未完成，已保留原位置（检查权限、重名或磁盘状态）") from exc
    return destination


def media_output_path(cfg, source_path, match_id, clip_id, *, kind, selection=False) -> Path:
    """Name library clips beside the recordings and temporary cuts in app data.

    Offline repair can derive the root from an original source. A derived source
    under our own layout is unwrapped, so repeated selection variants cannot
    create nested SplaReplay directories. No source file is moved or copied.
    """
    source = Path(source_path).expanduser().resolve()
    if not str(match_id) or not str(clip_id):
        raise StorageError("片段缺少对局或文件标识，无法确定保存位置")

    def safe(value):
        return re.sub(r"[^\w\-]+", "_", str(value), flags=re.UNICODE).strip("_")[:80] or "片段"

    safe_match = safe(match_id)
    root = cfg.recording_directory if not selection else None
    if not selection and root is None:
        if source.is_relative_to(cfg.path(cfg.data_dir).resolve() / "highlights"):
            raise StorageError("旧成片位于项目记录目录；请先选择录像保存位置，或连接 OBS 读取当前位置")
        root = source.parent
        if (root.parent.name in {"片段", "选播", "原始缓存", "整局"}
                and root.parent.parent.name == "SplaReplay"):
            root = root.parent.parent.parent
    output_folder = (cfg.path(cfg.data_dir).resolve() / _SELECTION_CACHE
                     if selection else managed_media_root(_path(root)) / "片段" / safe_match)
    # The source modification time is the recorded wall-clock time. Monotonic
    # event times cannot supply a meaningful date in a filename.
    try:
        modified = source.stat().st_mtime
    except OSError as exc:
        raise StorageError("原片已不可读，未创建新的片段文件") from exc
    original_stamp = re.search(r"(\d{4}-\d{2}-\d{2})[ _](\d{2}-\d{2}-\d{2})", source.stem)
    stamp = ("_".join(original_stamp.groups()) if original_stamp else
             datetime.fromtimestamp(modified).strftime("%Y-%m-%d_%H-%M-%S"))
    labels = {"multikill": "连续击倒", "kill": "击倒", "death": "阵亡复盘", "full_match": "整局"}
    label = labels.get(str(kind), str(kind))
    if selection:
        label += "_选播"
    filename = f"{stamp}_{safe_match[:6]}_{safe(label)}_{safe(clip_id)[:12]}.mp4"
    destination = output_folder / filename
    _path(destination.parent)
    return destination


def prepare_recording_directory(obs, cfg) -> Path:
    """Run only during explicit automatic-mode preparation, before ownership.

    Merely connecting/observing is read-only. An already matching directory is
    harmless even with active outputs. A mismatch may be set only while all
    outputs are idle; this path never clears a live replay buffer.
    """
    actual = read_record_directory(obs)
    target = cfg.recording_directory or actual
    if actual != target:
        actual = set_record_directory(obs, target, restart_buffer=False)
    _path(actual)
    actual.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".splareplay-write-check-", dir=actual)
    os.close(fd)
    Path(name).unlink()
    cfg._observed_replay_dir = actual
    return actual


def _path(value) -> Path:
    path = Path(value).expanduser().absolute()
    # Refuse symlink aliases, including parent replacements. /var is a system
    # symlink on macOS; callers may canonicalize a chosen directory beforehand.
    if path.resolve() != path:
        raise StorageError("路径含符号链接或已被替换，请重新选择真实目录")
    return path


def _identity(path: Path) -> dict:
    path = _path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
        raise StorageError("片段不是可读取的普通文件")
    return {"device": info.st_dev, "inode": info.st_ino, "size": info.st_size,
            "mtime_ns": info.st_mtime_ns, "ctime_ns": info.st_ctime_ns}


def _matches(path, identity) -> bool:
    try:
        return _identity(Path(path)) == identity
    except (OSError, ValueError, StorageError):
        return False


def _same_content_identity(first, second):
    # A rename or hard link can change ctime without changing the media.
    return all(first.get(key) == second.get(key) for key in ("device", "inode", "size", "mtime_ns"))


def _file_digest(path, cancelled=None):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while block := stream.read(1024*1024):
            if cancelled and cancelled():
                raise StorageError("文件校验已取消，保留原缓存")
            digest.update(block)
    return digest.hexdigest()


def _verified_identity(item, cancelled=None, cache=None):
    """A ctime-only metadata update needs the original registered byte hash."""
    current = _identity(Path(item["path"]))
    recorded = item.get("identity", {})
    if any(current.get(key) != recorded.get(key) for key in ("device", "inode", "size", "mtime_ns")):
        raise StorageError("已登记文件身份变化，保留原缓存")
    digest = item.get("sha256")
    if not isinstance(digest, str) or len(digest) != 64:
        raise StorageError("缺少完整性登记，保留原缓存")
    key = item["path"], tuple(current.items())
    actual = cache.get(key) if cache is not None else None
    if actual is None:
        actual = _file_digest(item["path"], cancelled)
        if cache is not None:
            cache[key] = actual
    if actual != digest or _identity(Path(item["path"])) != current:
        raise StorageError("文件内容变化，保留原缓存")
    return current


def _same_capture(first, second):
    return all(first.get(key) == second.get(key) and isinstance(first.get(key), str) and first.get(key)
               for key in ("match_id", "source", "source_epoch"))


def _raw_cache(clip):
    return ((clip.get("kind") in {"death", "multikill", "manual"}
             or clip.get("kind") == "kill" and bool(clip.get("death_times"))) and not clip.get("source_clip_ids")
            and not clip.get("selection_parent_id") and not clip.get("protected"))


@contextmanager
def quarantined_file(path, identity):
    """Claim a verified Windows file by exclusive rename before trashing or unlinking."""
    if not _matches(path, identity):
        raise StorageError("文件身份变化，已保留原片")
    folder = Path(tempfile.mkdtemp(prefix=".splareplay-trash-", dir=_path(path.parent)))
    staged = folder / path.name
    claimed = False
    try:
        os.rename(path, staged)
        claimed = True
        if not _same_content_identity(_identity(staged), identity):
            raise StorageError("文件在操作期间已被替换，已停止处理")
        yield staged
    finally:
        if claimed and os.path.lexists(staged):
            try:
                # On Windows an existing target is never overwritten.
                os.rename(staged, path)
            except OSError as exc:
                raise StorageError(f"原片已保存在 {staged}，未覆盖原位置") from exc
        folder.rmdir()


def _unlink_verified(path, identity):
    """Delete only the exact verified file through its still-open directory."""
    if os.name == "nt":
        with quarantined_file(path, identity) as staged:
            staged.unlink()
        return
    parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
        actual = {"device": info.st_dev, "inode": info.st_ino, "size": info.st_size,
                  "mtime_ns": info.st_mtime_ns, "ctime_ns": info.st_ctime_ns}
        if not stat.S_ISREG(info.st_mode) or actual != identity:
            raise StorageError("文件身份变化，未删除")
        os.unlink(path.name, dir_fd=parent_fd)
    finally:
        os.close(parent_fd)


def _empty_index():
    return {"version": 1, "owned": {}, "favorites": {}}


def read_archive_index(data_dir: Path) -> dict:
    path = Path(data_dir) / "archive-index.json"
    try:
        if path.is_symlink():
            raise StorageError("存储索引被替换，已停止自动清理")
        value = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(value, dict) or value.get("version") != 1
                or not isinstance(value.get("owned"), dict) or not isinstance(value.get("favorites"), dict)
                or not all(isinstance(v, dict) for group in ("owned", "favorites") for v in value[group].values())):
            raise ValueError
        return value
    except FileNotFoundError:
        return _empty_index()
    except (ValueError, OSError) as exc:
        raise StorageError("存储索引无法读取，已停止自动清理；现有录像不会删除") from exc


def managed_cache_bytes(data_dir: Path) -> int:
    """Measure registered originals on disk, including retained superseded clips."""
    files = set()
    total = 0
    for entry in read_archive_index(data_dir)["owned"].values():
        filename = entry.get("path")
        expected = entry.get("identity")
        if entry.get("deleted") or not isinstance(filename, str) or not isinstance(expected, dict):
            continue
        try:
            actual = _identity(Path(filename))
        except (OSError, ValueError, StorageError):
            continue
        if not _same_content_identity(actual, expected):
            continue
        key = (actual["device"], actual["inode"])
        if key not in files:
            files.add(key)
            total += actual["size"]
    return total


class ArchiveStore:
    def __init__(self, data_dir: Path):
        self.directory = Path(data_dir).expanduser().resolve()

    @contextmanager
    def _locked(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        lock = self.directory / ".archive-index.lock"
        with open_lock(lock) as stream:
            lock_file(stream)
            try:
                yield read_archive_index(self.directory)
            finally:
                unlock_file(stream)

    def _write(self, index):
        fd, name = tempfile.mkstemp(prefix=".archive-", suffix=".json", dir=self.directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(index, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            Path(name).replace(self.directory / "archive-index.json")
        finally:
            Path(name).unlink(missing_ok=True)

    def register_saved(self, clip, *, now=None, verify_redundant=False, cancelled=None) -> bool:
        """Claim one NEW successful journaled save, never import old logs wholesale."""
        if clip.status != "saved":
            return False
        path = _path(clip.path)
        snapshot = asdict(clip)
        stable = ("id", "path", "candidate_id", "match_id", "source", "source_epoch", "requested_at",
                  "completed_at", "duration", "estimated_start", "estimated_end")
        def same_completion(row):
            return all(row.get(key, "" if key == "source_epoch" else None) == snapshot.get(key)
                       for key in stable)
        # Journal presence is required in addition to the runtime's save callback.
        latest = None
        saved_evidence = False
        replacements = {}
        try:
            with (self.directory / "clips.jsonl").open(encoding="utf-8") as stream:
                for line in stream:
                    try:
                        row = json.loads(line)
                        if row.get("id") == clip.id:
                            latest = row
                            if row.get("status") == "saved" and same_completion(row):
                                saved_evidence = True
                        parents = row.get("source_clip_ids")
                        # Track the latest state of a claimed replacement,
                        # including later rows which revoke its earlier claim.
                        if (isinstance(row.get("id"), str) and
                                (row["id"] in replacements or isinstance(parents, list) and clip.id in parents)):
                            replacements[row["id"]] = row
                    except (ValueError, AttributeError):
                        continue
        except FileNotFoundError:
            pass
        valid = bool(latest and same_completion(latest) and latest.get("status") == "saved")
        if latest and same_completion(latest) and latest.get("status") == "superseded" and saved_evidence:
            successor_id = latest.get("superseded_by")
            successor = replacements.get(successor_id) if isinstance(successor_id, str) else None
            valid = bool(successor_id and successor_id != clip.id and successor
                         and successor.get("status") == "saved" and successor.get("path") != clip.path
                         and isinstance(successor.get("source_clip_ids"), list)
                         and clip.id in successor["source_clip_ids"]
                         and all(successor.get(key, "" if key == "source_epoch" else None) == snapshot.get(key)
                                 for key in ("candidate_id", "match_id", "source", "source_epoch")))
        if not valid:
            raise StorageError("片段尚未登记保存完成，不能加入自动清理")
        # An encoder may finish before this queued registration runs. Preserve
        # its verified successor and any played/protected updates, without
        # accepting another file or a failed save as a newly owned recording.
        registered = {**snapshot, "status": latest["status"],
                      "superseded_by": latest.get("superseded_by", ""),
                      "played": bool(latest.get("played", clip.played)),
                      "protected": bool(clip.protected or latest.get("protected", False))}
        identity = _identity(path)
        with self._locked() as index:
            if clip.id in index["owned"]:
                return False
            if any(item.get("path") == str(path) for item in index["owned"].values()):
                raise StorageError("片段路径已被其他保存记录占用")
            digest = _file_digest(path, cancelled)
            current = _identity(path)
            if current != identity:
                # Finder/Spotlight can finish metadata updates just after OBS.
                # Retry only a ctime-only change, requiring identical bytes and
                # a stable second pass; never accept growing/replaced media.
                if (any(current[key] != identity[key] for key in ("device", "inode", "size", "mtime_ns"))
                        or _file_digest(path, cancelled) != digest or _identity(path) != current):
                    raise StorageError("登记校验期间文件变化，保留录像但不加入自动清理")
                identity = current
            index["owned"][clip.id] = {"path": str(path), "identity": identity, "sha256": digest,
                                       "clip": registered, "saved_at": time.time() if now is None else now,
                                       "deleted": False}
            if clip.source_clip_ids and not clip.selection_parent_id:
                # Only a newly registered verified merge queues reduction. Old
                # journals are never retroactively treated as deletion consent.
                index["owned"][clip.id]["redundancy_pending"] = list(dict.fromkeys(clip.source_clip_ids))
            self._write(index)
        if verify_redundant and (clip.kind == "full_match" or clip.source_clip_ids and not clip.selection_parent_id):
            self.prepare_redundant(cancelled=cancelled)
        return True

    def release_auto_favorite_holds(self, clip_ids):
        with self._locked() as index:
            changed = False
            for key in clip_ids:
                owned = index["owned"].get(key, {})
                if owned.pop("auto_favorite_pending", False):
                    changed = True
            if changed:
                self._write(index)

    def prepare_redundant(self, *, cancelled=None, verifier=None) -> dict:
        """Prove queued cache coverage without taking the GUI deletion lease.

        Registration calls this only after a new merge/full recording. Unchanged
        failures are memoized, so old video is not repeatedly decoded on ticks.
        """
        from types import SimpleNamespace
        from .media_coverage import verify_containment, verify_completed_render
        from .share_export import ExportError
        verifier = verifier or verify_containment
        with self._locked() as index:
            snapshot = copy.deepcopy(index)
        owned = snapshot["owned"]
        report = {"verified": [], "kept": []}
        digest_cache, render_checks = {}, {}
        for successor_id, successor in owned.items():
            pending = successor.get("redundancy_pending", [])
            if not pending or successor.get("deleted"):
                continue
            merged = successor.get("clip", {})
            if not merged.get("source_clip_ids") or merged.get("selection_parent_id"):
                continue
            for source_id in pending:
                if cancelled and cancelled():
                    return {**report, "cancelled": True}
                source = owned.get(source_id, {})
                raw = source.get("clip", {})
                if (not source or source.get("deleted") or not _raw_cache(raw)
                        or source_id not in merged["source_clip_ids"] or not _same_capture(raw, merged)):
                    continue
                if source.get("redundancy_proof"):
                    continue
                keepers = [(key, row) for key, row in owned.items() if key != source_id and not row.get("deleted")
                           and _same_capture(raw, row.get("clip", {}))
                           and (row.get("clip", {}).get("kind") == "full_match" or key == successor_id)
                           and row.get("clip", {}).get("duration", 0)+.04 >= raw.get("duration", float("inf"))]
                keepers.sort(key=lambda pair: pair[1]["clip"]["kind"] != "full_match")
                attempts = source.get("redundancy_attempts", {})
                reason = "成片只覆盖事件范围，尚无保留录像覆盖原缓存全部画面"
                for keeper_id, keeper in keepers:
                    signature = [source.get("identity"), keeper.get("identity"), successor.get("identity")]
                    if attempts.get(keeper_id, {}).get("signature") == signature:
                        reason = attempts[keeper_id]["reason"]
                        continue
                    try:
                        identities = {key: _verified_identity(row, cancelled, digest_cache)
                                      for key, row in ((source_id, source), (keeper_id, keeper),
                                                       (successor_id, successor))}
                        if successor_id not in render_checks:
                            render_checks[successor_id] = verify_completed_render(SimpleNamespace(**merged), cancelled=cancelled)
                        # Reading original/retained videos is non-destructive;
                        # the current UI may continue previewing either file.
                        evidence = verifier(SimpleNamespace(**raw), SimpleNamespace(**keeper["clip"]),
                                            cancelled=cancelled)
                        if bool(evidence.get("audio_checked")) != bool(render_checks[successor_id]["has_audio"]):
                            raise StorageError("合成片段缺少原缓存音轨，保留原片")
                        if not all(_matches(owned[key]["path"], identity) for key, identity in identities.items()):
                            raise StorageError("覆盖校验期间录像发生变化")
                        proof = {"successor_id": successor_id, "keeper_id": keeper_id,
                                 "identities": identities, "evidence": evidence,
                                 "completed_render": render_checks[successor_id], "verified_at": time.time()}
                        with self._locked() as latest:
                            if any(latest["owned"].get(key) != owned[key] for key in identities):
                                raise StorageError("覆盖校验期间登记变化，暂保留原缓存")
                            latest["owned"][source_id]["redundancy_proof"] = proof
                            self._write(latest)
                        owned[source_id]["redundancy_proof"] = proof
                        report["verified"].append(source_id)
                        break
                    except (OSError, ValueError, StorageError, ExportError) as exc:
                        reason = str(exc)
                        if cancelled and cancelled():
                            return {**report, "cancelled": True}
                        failure = {"signature": signature, "reason": reason}
                        with self._locked() as latest:
                            live = latest["owned"].get(source_id, {})
                            if live.get("identity") == source.get("identity") and not live.get("deleted"):
                                live.setdefault("redundancy_attempts", {})[keeper_id] = failure
                                self._write(latest)
                        source.setdefault("redundancy_attempts", {})[keeper_id] = failure
                if not source.get("redundancy_proof"):
                    report["kept"].append({"id": source_id, "reason": reason})
        return report

    def cleanup_redundant(self, *, protected_clip_ids=(), protected_match_ids=(), protected_paths=(),
                          cancelled=None) -> dict:
        """Permanently remove only newly queued raw caches with full coverage."""
        protected_ids, matches = set(protected_clip_ids), set(protected_match_ids)
        protected_files = {str(Path(value).expanduser().resolve()) for value in protected_paths if value}
        report = {"deleted": [], "skipped": [], "bytes_freed": 0, "deferred": False}
        digest_cache = {}
        with self._locked() as index:
            # Alias leases protect the same underlying file even under another ID.
            for clip_id in protected_ids:
                for group in ("owned", "favorites"):
                    row = index[group].get(clip_id, {})
                    if row.get("path"):
                        protected_files.add(str(Path(row["path"]).resolve()))
            for source_id, source in index["owned"].items():
                if cancelled and cancelled():
                    report["cancelled"] = True
                    break
                proof = source.get("redundancy_proof")
                if not proof or source.get("deleted"):
                    continue
                if source.get("auto_favorite_pending"):
                    report["skipped"].append({"id": source_id, "reason": "收藏副本尚未写入"})
                    continue
                raw = source.get("clip", {})
                if not _raw_cache(raw):
                    continue
                if source_id in protected_ids or raw.get("match_id") in matches or source.get("path") in protected_files:
                    report["skipped"].append({"id": source_id, "reason": "原缓存正在使用，延后释放"})
                    report["deferred"] = True
                    continue
                keeper_id, successor_id = proof.get("keeper_id"), proof.get("successor_id")
                keeper, successor = index["owned"].get(keeper_id), index["owned"].get(successor_id)
                favorite = index["favorites"].get(source_id, {})
                try:
                    if not keeper or not successor or keeper.get("deleted") or successor.get("deleted"):
                        raise StorageError("保留录像或合成片段已不存在")
                    if (source_id not in successor.get("redundancy_pending", [])
                            or source_id not in successor.get("clip", {}).get("source_clip_ids", [])
                            or not _same_capture(raw, keeper.get("clip", {}))
                            or not _same_capture(raw, successor.get("clip", {}))):
                        raise StorageError("合成来源登记已变化")
                    if favorite.get("enabled") and not _matches(favorite.get("path", ""), favorite.get("identity")):
                        raise StorageError("收藏副本需修复，保留原缓存")
                    identities = {key: _verified_identity(row, cancelled, digest_cache)
                                  for key, row in ((source_id, source), (keeper_id, keeper), (successor_id, successor))}
                    if any(any(identity.get(field) != proof.get("identities", {}).get(key, {}).get(field)
                               for field in ("device", "inode", "size", "mtime_ns"))
                           for key, identity in identities.items()):
                        raise StorageError("覆盖证据对应的录像身份已变化")
                    # Check the saved replacement before touching the raw cache.
                    for key, identity in identities.items():
                        if not _matches(index["owned"][key]["path"], identity):
                            raise StorageError("删除前录像发生变化")
                    _unlink_verified(Path(source["path"]), identities[source_id])
                    source["deleted"], source["deleted_at"] = True, time.time()
                    source["delete_reason"] = "已由保留录像完整覆盖，合成片段确认成功"
                    source["retained_video_id"] = keeper_id
                    successor["redundancy_pending"].remove(source_id)
                    report["deleted"].append(source_id)
                    report["bytes_freed"] += identities[source_id]["size"]
                    self._write(index)
                except (OSError, ValueError, StorageError) as exc:
                    report["skipped"].append({"id": source_id, "reason": str(exc)})
        return report

    def cleanup_selections(self, *, protected_clip_ids=(), protected_paths=(), cancelled=None):
        """Remove only registered temporary cuts whose playback references have ended."""
        ids = set(protected_clip_ids)
        paths = {str(Path(path).resolve()) for path in protected_paths if path}
        report = {"deleted": [], "skipped": [], "bytes_freed": 0, "deferred": False}
        private_cache = self.directory / _SELECTION_CACHE
        with self._locked() as index:
            paths.update(row.get("path") for row in index["favorites"].values())
            paths.update(index["owned"].get(clip_id, {}).get("path") for clip_id in ids)
            for clip_id, row in index["owned"].items():
                if cancelled and cancelled():
                    break
                clip = row.get("clip", {})
                parent = clip.get("selection_parent_id")
                if row.get("deleted") or not parent or clip.get("source_clip_ids") != [parent]:
                    continue
                path = Path(row["path"])
                if (not (path.parent == private_cache or path.parent.parent.name == "选播")
                        or "_选播_" not in path.name or clip.get("kind") == "full_match"):
                    continue
                if clip_id in ids or str(path) in paths:
                    report["deferred"] = True
                    continue
                if clip.get("protected") or row.get("auto_favorite_pending"):
                    continue
                try:
                    identity = _verified_identity(row, cancelled)
                    _unlink_verified(path, identity)
                except (OSError, ValueError, StorageError) as exc:
                    report["skipped"].append({"id": clip_id, "reason": str(exc)})
                    continue
                row.update(deleted=True, deleted_at=time.time(), delete_reason="选播结束，清理临时裁剪副本")
                self._write(index)
                report["deleted"].append(clip_id)
                report["bytes_freed"] += identity["size"]
        return report

    def maintain(self, *, cleanup_merged_cache=True, redundant_protection=None, selection_protection=None, **retention):
        """One archive task: reduce proven copies, then honor retention limits."""
        protection = (redundant_protection if redundant_protection is not None else
                      {key: retention.get(key, ()) for key in
                       ("protected_clip_ids", "protected_match_ids", "protected_paths")})
        reduced = (self.cleanup_redundant(cancelled=retention.get("cancelled"), **protection)
                   if cleanup_merged_cache else {"deleted": [], "skipped": [], "bytes_freed": 0, "deferred": False})
        selections = (self.cleanup_selections(cancelled=retention.get("cancelled"), **selection_protection)
                      if selection_protection is not None else
                      {"deleted": [], "skipped": [], "bytes_freed": 0, "deferred": False})
        report = self.cleanup(**retention, protect_selections=selection_protection is None)
        report["redundant"] = reduced
        report["selections"] = selections
        for result in (selections, reduced):
            report["deleted"] = [*result["deleted"], *report["deleted"]]
            report["bytes_freed"] += result["bytes_freed"]
            report["skipped"] = [*result["skipped"], *report["skipped"]]
        return report

    def cleanup(self, *, max_matches=50, max_gb=0, max_days=0, policy="oldest", protected_clip_ids=(),
                protected_match_ids=(), protected_paths=(), now=None, cancelled=None,
                protect_selections=False) -> dict:
        """Remove oldest managed matches; 0 disables an optional size/age limit.

        Call only between operations; pass every preview/playback/save reference.
        No folder traversal, unregistered files, or permanent favorite copies are
        removed. If protection prevents meeting a limit, report that honestly.
        """
        if (not isinstance(max_matches, int) or isinstance(max_matches, bool) or max_matches < 1
                or policy not in ("oldest", "full_first")
                or any(isinstance(n, bool) or not isinstance(n, (int, float)) or not math.isfinite(n) or n < 0
                       for n in (max_gb, max_days))):
            raise StorageError("清理限制无效")
        protected_ids, protected_matches = set(protected_clip_ids), set(protected_match_ids)
        protected_files = {str(Path(p).expanduser().resolve()) for p in protected_paths if p}
        report = {"deleted": [], "skipped": [], "bytes_freed": 0, "remaining_bytes": 0,
                  "remaining_matches": 0, "over_limit": False, "cancelled": False}
        current = time.time() if now is None else now
        with self._locked() as index:
            groups = defaultdict(list)
            for clip_id, item in index["owned"].items():
                if item.get("deleted"):
                    continue
                clip = item.get("clip", {})
                if not isinstance(clip, dict) or not isinstance(item.get("saved_at"), (int, float)):
                    report["skipped"].append({"id": clip_id, "reason": "存储记录不完整"})
                    continue
                groups[clip.get("match_id")].append((clip_id, item))
            newest = {match: max(row["saved_at"] for _, row in items) for match, items in groups.items()}
            ordered = sorted(groups, key=newest.get)
            remaining = {match: len(items) for match, items in groups.items()}
            total = sum(row["identity"]["size"] for items in groups.values() for _, row in items)
            limit = int(max_gb * 1024 ** 3) if max_gb else 0
            cutoff = current - max_days * 86400 if max_days else None
            blocked = protected_matches | {match for match, items in groups.items() if any(
                clip_id in protected_ids or row.get("path") in protected_files or row["clip"].get("protected")
                or (protect_selections and row["clip"].get("selection_parent_id"))
                for clip_id, row in items)}
            reported_blocks = set()
            attempted = set()

            def remove(match, items, *, until_fits=False):
                nonlocal total
                if match in blocked:
                    if match not in reported_blocks:
                        reported_blocks.add(match)
                        report["skipped"].append({"match_id": match, "reason": "正在使用或已保护"})
                    return
                for clip_id, item in items:
                    if cancelled and cancelled():
                        report["cancelled"] = True
                        return
                    if until_fits and total <= limit:
                        return
                    if clip_id in attempted:
                        continue
                    attempted.add(clip_id)
                    if item.get("auto_favorite_pending"):
                        report["skipped"].append({"id": clip_id, "reason": "收藏副本尚未写入"})
                        continue
                    path = Path(item["path"])
                    favorite = index["favorites"].get(clip_id, {})
                    if favorite.get("enabled") and (favorite.get("path") == str(path) or
                            not _matches(favorite.get("path", ""), favorite.get("identity"))):
                        report["skipped"].append({"id": clip_id, "reason": "收藏副本需修复，保留原片"})
                        continue
                    try:
                        if not _matches(path, item.get("identity")):
                            raise StorageError("文件身份变化，未删除")
                        _unlink_verified(path, item["identity"])
                    except (OSError, StorageError) as exc:
                        report["skipped"].append({"id": clip_id, "reason": str(exc)})
                        continue
                    item.update(deleted=True, deleted_at=current)
                    self._write(index)
                    size = item["identity"]["size"]
                    total -= size
                    report["bytes_freed"] += size
                    report["deleted"].append(clip_id)
                    remaining[match] -= 1
                    if not remaining[match]:
                        del remaining[match]

            # Age and match-count limits apply to whole matches under either policy.
            for match in ordered:
                if cancelled and cancelled():
                    report["cancelled"] = True
                    break
                expired = cutoff is not None and newest[match] < cutoff
                if expired or len(remaining) > max_matches or (policy == "oldest" and limit and total > limit):
                    remove(match, groups[match])
            # For size alone, spend the minimum number of old full recordings before shorts.
            if policy == "full_first" and limit:
                for full in (True, False):
                    for match in ordered:
                        if total <= limit or report["cancelled"]:
                            break
                        candidates = [(key, row) for key, row in groups[match]
                                      if (row["clip"].get("kind") == "full_match") == full and key not in attempted]
                        if candidates:
                            remove(match, candidates, until_fits=True)
            report.update(remaining_bytes=total, remaining_matches=len(remaining),
                          over_limit=len(remaining) > max_matches or bool(limit and total > limit)
                          or (cutoff is not None and any(newest[match] < cutoff for match in remaining)))
        return report


def set_favorite(data_dir, entry, favorites_dir=None, enabled=True, *, automatic=False) -> dict:
    """Copy once to a private unique file, commit only after full verification.

    Removing a heart only removes the favorite designation, not the copied file.
    Re-adding uses its intact copy even if the original cache has expired.
    """
    store = ArchiveStore(data_dir)
    target_dir = Path(favorites_dir).expanduser().resolve() if favorites_dir else store.directory / "favorites"
    with store._locked() as index:
        old = index["favorites"].get(entry.clip_id, {})
        owned = index["owned"].get(entry.clip_id, {})
        if not enabled:
            pending = owned.pop("auto_favorite_pending", False)
            if old:
                old["enabled"] = False
            if old or pending:
                store._write(index)
            return {"favorite": False, "path": old.get("path", ""), "file_kept": bool(old)}
        if automatic and old and not old.get("enabled"):
            # A later delivery of a save must respect the viewer removing the heart.
            return {"favorite": False, "path": old.get("path", "")}
        if old and _matches(old.get("path", ""), old.get("identity")):
            pending = owned.pop("auto_favorite_pending", False)
            if not old.get("enabled") or pending:
                old["enabled"] = True
                store._write(index)
            return {"favorite": True, "path": old["path"]}
        source = _path(entry.path)
        source_identity = _identity(source)
        if automatic:
            if (owned.get("deleted") or owned.get("path") != str(source)
                    or not _same_content_identity(source_identity, owned.get("identity", {}))):
                raise StorageError("原片与自动保存记录不符，未加入收藏")
            # A disconnected favorites drive or a full disk must not let routine
            # retention erase the only copy. Recover just this intent on next start.
            if not owned.get("auto_favorite_pending"):
                owned["auto_favorite_pending"] = True
                store._write(index)
        target_dir.mkdir(parents=True, exist_ok=True)
        _path(target_dir)
        suffix = source.suffix if source.suffix.lower() in {".mp4", ".mov", ".mkv", ".avi", ".flv", ".ts"} else ".video"
        fd, name = tempfile.mkstemp(prefix="SplaReplay-", suffix=suffix, dir=target_dir)
        destination = Path(name)
        try:
            digest = hashlib.sha256()
            source_fd = os.open(_path(source), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
            with os.fdopen(source_fd, "rb") as src, os.fdopen(fd, "wb") as dst:
                fd = None
                while block := src.read(1024 * 1024):
                    dst.write(block)
                    digest.update(block)
                dst.flush()
                os.fsync(dst.fileno())
            if not _matches(source, source_identity):
                raise StorageError("原片正在变化，请等待保存完成后再收藏")
            actual = hashlib.sha256()
            with destination.open("rb") as stream:
                while block := stream.read(1024 * 1024):
                    actual.update(block)
            if actual.digest() != digest.digest():
                raise StorageError("收藏复制未通过校验，原片已保留")
            if automatic and actual.hexdigest() != owned.get("sha256"):
                raise StorageError("片段内容与原保存记录不符，原片已保留")
            index["favorites"][entry.clip_id] = {
                "enabled": True, "path": str(destination), "identity": _identity(destination),
                "clip": asdict(entry.clip), "title": entry.title, "event_summary": entry.event_summary,
                "created_at": entry.created_at, "favorited_at": time.time(), "sha256": actual.hexdigest()}
            owned.pop("auto_favorite_pending", None)
            store._write(index)
            return {"favorite": True, "path": str(destination)}
        except Exception:
            destination.unlink(missing_ok=True)
            raise
        finally:
            if fd is not None:
                os.close(fd)


def read_record_directory(obs) -> Path:
    try:
        value = obs.request("GetRecordDirectory").get("recordDirectory")
        if not isinstance(value, str) or not value.strip() or "\0" in value:
            raise StorageError("OBS 未返回有效的保存位置")
        return Path(value).expanduser().resolve()
    except OBSError as exc:
        raise StorageError("无法读取 OBS 保存位置，请检查连接或在 OBS 中确认") from exc


def _buffer_state(obs, active, *, restart=False):
    deadline = time.monotonic() + 5
    next_retry = 0.
    while time.monotonic() < deadline:
        actual = obs.request("GetReplayBufferStatus").get("outputActive")
        if actual is active:
            return
        if restart and actual is False and time.monotonic() >= next_retry:
            obs.request("StartReplayBuffer")
            next_retry = time.monotonic() + .5
        time.sleep(.1)
    raise StorageError("回放缓冲状态未得到确认，请检查 OBS")


def set_record_directory(obs, path, *, restart_buffer=False) -> Path:
    """Explicit action only. OBS shares this directory with normal recordings.

    Official SetRecordDirectory (5.3+) sets both SimpleOutput/FilePath and
    AdvOut/RecFilePath. Older versions are left unchanged, not edited on disk.
    """
    target = Path(path).expanduser().resolve()
    available = set(obs.request("GetVersion").get("availableRequests", []))
    if "SetRecordDirectory" not in available:
        raise StorageError("当前 OBS 不支持直接设置目录；请在其录制设置中修改，再读取核对")
    for request, label in (("GetRecordStatus", "录制"), ("GetStreamStatus", "直播")):
        state = obs.request(request)
        if state.get("outputActive") is not False:
            raise StorageError(f"请先停止 OBS 的{label}，再修改保存位置")
    buffer_active = obs.request("GetReplayBufferStatus").get("outputActive")
    if not isinstance(buffer_active, bool):
        raise StorageError("无法确认回放缓冲状态，未修改保存位置")
    if buffer_active and not restart_buffer:
        raise StorageError("回放缓冲正在运行；需先确认重启缓冲并清空当前缓存，才能修改位置")
    target.mkdir(parents=True, exist_ok=True)
    _path(target)
    fd, probe = tempfile.mkstemp(prefix=".splareplay-write-check-", dir=target)
    os.close(fd)
    Path(probe).unlink()
    failure = None
    actual = None
    try:
        if buffer_active:
            obs.request("StopReplayBuffer")
            _buffer_state(obs, False)
            # Frontend reports inactive before the encoder teardown completes.
            time.sleep(.2)
        obs.request("SetRecordDirectory", {"recordDirectory": str(target)})
        actual = read_record_directory(obs)
        if actual != target:
            raise StorageError(f"OBS 保存位置未确认：当前为 {actual}，请重新读取核对")
    except (OBSError, StorageError, OSError) as exc:
        failure = exc
    finally:
        if buffer_active:
            try:
                _buffer_state(obs, True, restart=True)
            except (OBSError, StorageError) as exc:
                detail = f"{failure}；" if failure else "保存位置已修改，但"
                raise StorageError(detail + "回放缓冲未确认恢复，请在 OBS 检查") from exc
    if failure:
        raise StorageError(str(failure)) from failure
    return actual
