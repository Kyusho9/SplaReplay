"""Explicit library deletion through the OS trash, never permanent file removal.

Both functions run on a worker. Between prepare and trash the caller must hold
its runtime deletion lease for ``plan.clip_ids`` and ``plan.paths``; that lease
excludes playback, preview, export, consolidation, and automatic cleanup.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import os
from pathlib import Path
import stat
import time
import uuid

from .platform_labels import TRASH
from .replay_library import _clip, _records
from .storage import ArchiveStore, StorageError, _identity, _matches, _path, _same_content_identity, quarantined_file


@dataclass(frozen=True)
class TrashResult:
    clip_id: str
    moved: bool
    reason: str
    path: str = ""
    trashed_path: str = ""
    favorite_kept: bool = False


@dataclass(frozen=True)
class TrashItem:
    clip_id: str
    title: str
    path: Path
    identity: dict
    clip: dict
    favorite_kept: bool = False


@dataclass(frozen=True)
class TrashPlan:
    directory: Path
    items: tuple[TrashItem, ...]
    results: tuple[TrashResult, ...] = ()

    @property
    def clip_ids(self):
        return frozenset(item.clip_id for item in self.items)

    @property
    def paths(self):
        return frozenset(str(item.path) for item in self.items)


def _original_path(value, directory):
    path = Path(value).expanduser()
    # Historic encoder paths contain config/../data. Normalize spelling only;
    # _path must still reject actual symlinks in the resulting filesystem path.
    original = path if path.is_absolute() else directory/path
    normalized = _path(Path(os.path.abspath(original)))
    if original.resolve() != normalized:
        raise StorageError("原片路径包含符号链接，未移动")
    return normalized


def _original(directory, index, records, entry):
    owned = index["owned"].get(entry.clip_id)
    raw = records.get(entry.clip_id) or (owned or {}).get("clip")
    clip = _clip(raw, directory) if isinstance(raw, dict) else None
    if clip is None or clip.status not in {"saved", "superseded"}:
        raise StorageError("找不到可信的原片保存记录，未移动文件")
    if clip.protected or (owned or {}).get("clip", {}).get("protected"):
        raise StorageError(f"片段已保护，不能移至{TRASH}")
    # UI entries may point at a permanent favorite. Resolve the original from
    # the journal/index rather than trusting the displayed path as a target.
    path = _original_path(raw["path"], directory)
    if any(getattr(entry.clip, key) != getattr(clip, key) for key in
           ("id", "candidate_id", "match_id", "source", "source_epoch", "estimated_start", "estimated_end", "duration")):
        raise StorageError("片段记录已变化，请刷新回放资料库后重试")
    favorite = index["favorites"].get(entry.clip_id, {})
    favorite_kept = bool(favorite.get("enabled"))
    if favorite_kept and not _matches(favorite.get("path", ""), favorite.get("identity")):
        raise StorageError("收藏副本不可用，先修复收藏后再移走原片")
    if favorite_kept and Path(favorite["path"]) == path:
        raise StorageError("该文件是唯一的收藏副本，已保留")
    if entry.path != path:
        if not favorite_kept or str(entry.path) != favorite.get("path"):
            raise StorageError("所选文件已变化，请刷新回放资料库后重试")
    if owned and owned.get("deleted"):
        raise StorageError("原片已经移除；收藏副本仍保留" if favorite_kept else "原片已经移除")
    identity = _identity(path)
    snapshot = getattr(entry, "identity", None)
    if snapshot is not None and (not owned or not _same_content_identity(identity, snapshot)):
        raise StorageError("原片与存储管理清单不一致，请刷新后重新选择")
    if owned:
        if (_original_path(owned.get("path", ""), directory) != path
                or not _same_content_identity(identity, owned.get("identity") or {})):
            raise StorageError("文件身份已变化，未移动替换后的文件")
        # Explicit deletion authorizes this current snapshot if only ctime
        # changed (e.g. a rename). Every later file check includes this ctime.
    return TrashItem(entry.clip_id, entry.title, path, identity, asdict(clip), favorite_kept)


def prepare_trash(data_dir, entries, *, protected_clip_ids=(), protected_paths=()) -> TrashPlan:
    """Snapshot only selected, journaled original files; do not move anything."""
    store = ArchiveStore(data_dir)
    protected_ids = set(protected_clip_ids)
    protected_files = {str(Path(value).expanduser().resolve()) for value in protected_paths}
    records = {row["id"]: row for row in _records(store.directory/"clips.jsonl") if isinstance(row.get("id"), str)}
    items, results, seen = [], [], set()
    with store._locked() as index:
        for entry in entries:
            if entry.clip_id in seen:
                continue
            seen.add(entry.clip_id)
            try:
                if entry.clip_id in protected_ids:
                    raise StorageError("片段正在播放、预览或处理，请稍后重试")
                item = _original(store.directory, index, records, entry)
                if str(item.path) in protected_files:
                    raise StorageError("这个文件正在使用，请稍后重试")
                items.append(item)
            except (OSError, StorageError, ValueError, TypeError, AttributeError) as error:
                reason = "原片文件已不存在；请刷新回放资料库" if isinstance(error, FileNotFoundError) else str(error)
                results.append(TrashResult(entry.clip_id, False, reason, str(entry.path)))
    return TrashPlan(store.directory, tuple(items), tuple(results))


def _qt_move_to_trash(path):
    from PySide6.QtCore import QFile
    file = QFile(str(path))
    if not file.moveToTrash():
        raise StorageError(f"无法移至{TRASH}：" + file.errorString())
    return True, file.fileName()


def _fd_identity(info):
    if not stat.S_ISREG(info.st_mode):
        raise StorageError("文件类型已变化，未移动")
    return {"device": info.st_dev, "inode": info.st_ino, "size": info.st_size,
            "mtime_ns": info.st_mtime_ns, "ctime_ns": info.st_ctime_ns}


def _move_verified(item, mover):
    """Quarantine by rename, verify the exact inode, then give it to OS trash.

    Staging closes the source-name replacement race: if a different file wins
    the rename, it is restored and never passed to the trash operation. There
    is no unlink of media and failure never overwrites a newly created source.
    """
    path = item.path
    if not _matches(path, item.identity):
        raise StorageError("文件身份已变化，未移动替换后的文件")
    if os.name == "nt":
        with quarantined_file(path, item.identity) as staged:
            result = mover(staged)
            moved, destination = result if isinstance(result, tuple) else (bool(result), "")
            if not moved or os.path.lexists(staged):
                raise StorageError("系统未确认文件已移入回收站，原片已保留")
            return str(destination or "")
    parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    staging_fd = None
    staging_name = ".splareplay-trash-" + uuid.uuid4().hex
    staged = path.parent/staging_name/path.name
    renamed = False
    try:
        if _fd_identity(os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)) != item.identity:
            raise StorageError("文件身份已变化，未移动")
        os.mkdir(staging_name, 0o700, dir_fd=parent_fd)
        staging_fd = os.open(staging_name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
        os.rename(path.name, path.name, src_dir_fd=parent_fd, dst_dir_fd=staging_fd)
        renamed = True
        identity = _fd_identity(os.stat(path.name, dir_fd=staging_fd, follow_symlinks=False))
        if not _same_content_identity(identity, item.identity) or not _matches(staged, identity):
            raise StorageError(f"文件在操作期间被替换，未送入{TRASH}")
        result = mover(staged)
        moved, destination = result if isinstance(result, tuple) else (bool(result), "")
        if not moved:
            raise StorageError(f"系统未能移至{TRASH}，原片已保留")
        if staged.exists() or staged.is_symlink():
            raise StorageError(f"系统未确认文件已移入{TRASH}，原片已保留")
        renamed = False
        return str(destination or "")
    finally:
        restore_error = None
        if renamed and staging_fd is not None:
            try:
                os.stat(path.name, dir_fd=staging_fd, follow_symlinks=False)
                try:
                    os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
                except FileNotFoundError:
                    os.rename(path.name, path.name, src_dir_fd=staging_fd, dst_dir_fd=parent_fd)
                else:
                    # Another application created a new file at the old name.
                    # Preserve both files; never overwrite the replacement.
                    restore_error = StorageError(f"原位置出现新文件，未覆盖；待恢复原片保留在：{staged}")
            except FileNotFoundError:
                pass
            except OSError as error:
                restore_error = StorageError(f"原片恢复未完成，文件保留在：{staged}（{error}）")
        if staging_fd is not None:
            os.close(staging_fd)
        try:
            os.rmdir(staging_name, dir_fd=parent_fd)
        except (FileNotFoundError, OSError):
            pass
        os.close(parent_fd)
        if restore_error:
            raise restore_error


def trash_prepared(data_dir, plan: TrashPlan, *, move_to_trash=None, cancelled=None,
                   protected_clip_ids=(), protected_paths=()) -> list[TrashResult]:
    """Move a leased prepared batch; commit each success and preserve favorites.

    Inject ``move_to_trash(Path) -> bool | (bool, trash_path)`` in tests. A failed
    item does not stop the remaining batch. Cancellation only stops future items.
    """
    store = ArchiveStore(data_dir)
    if store.directory != plan.directory:
        raise StorageError("回放资料库目录已变化，请重新选择片段")
    mover = move_to_trash or _qt_move_to_trash
    protected_ids = set(protected_clip_ids)
    protected_files = {str(Path(value).expanduser().resolve()) for value in protected_paths}
    results = list(plan.results)
    with store._locked() as index:
        records = {row["id"]: row for row in _records(store.directory/"clips.jsonl")
                   if isinstance(row.get("id"), str)}
        for item in plan.items:
            favorite_kept = bool(index["favorites"].get(item.clip_id, {}).get("enabled"))
            try:
                if cancelled and cancelled():
                    raise StorageError("已取消，原片未移动")
                if item.clip_id in protected_ids or str(item.path) in protected_files:
                    raise StorageError("片段正在播放、预览或处理，请稍后重试")
                current = records.get(item.clip_id)
                if current is not None and (current.get("protected") or any(
                        current.get(key, "" if key == "source_epoch" else None) != item.clip.get(key)
                        for key in ("candidate_id", "match_id", "source", "source_epoch", "duration",
                                    "estimated_start", "estimated_end"))):
                    raise StorageError("片段记录或保护状态已变化，请刷新后重试")
                if current is not None:
                    if _original_path(current.get("path", ""), store.directory) != item.path:
                        raise StorageError("原片路径已变化，请刷新后重试")
                owned = index["owned"].get(item.clip_id)
                if owned and (owned.get("deleted") or _original_path(owned.get("path", ""), store.directory) != item.path
                              or not _same_content_identity(owned.get("identity") or {}, item.identity)
                              or owned.get("clip", {}).get("protected")):
                    raise StorageError("存储记录或保护状态已变化，请刷新后重试")
                favorite = index["favorites"].get(item.clip_id, {})
                if favorite_kept and (favorite.get("path") == str(item.path)
                                      or not _matches(favorite.get("path", ""), favorite.get("identity"))):
                    raise StorageError("收藏副本不可用，原片已保留")
                destination = _move_verified(item, mover)
            except (OSError, StorageError, ValueError, TypeError) as error:
                # Failed trash attempts restore by rename, which updates ctime.
                # Refresh ownership only if it is still the very same file.
                owned = index["owned"].get(item.clip_id)
                if owned:
                    try:
                        restored = _identity(item.path)
                        if _same_content_identity(restored, item.identity):
                            owned["identity"] = restored
                            store._write(index)
                    except (OSError, StorageError):
                        pass
                results.append(TrashResult(item.clip_id, False, str(error), str(item.path),
                                           favorite_kept=favorite_kept))
                continue
            original = index["owned"].setdefault(item.clip_id, {
                "path": str(item.path), "identity": item.identity, "clip": item.clip, "saved_at": time.time()})
            original.update(path=str(item.path), deleted=True, deleted_at=time.time(), trashed=True, trash_path=destination)
            reason = f"原片已移至{TRASH}；收藏副本保留" if favorite_kept else f"已移至{TRASH}"
            try:
                store._write(index)
            except (OSError, StorageError) as error:
                reason += f"；索引暂未更新，刷新时将按实际文件同步：{error}"
            results.append(TrashResult(item.clip_id, True, reason, str(item.path), destination, favorite_kept))
    return results
