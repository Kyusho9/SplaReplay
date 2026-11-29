"""Browse registered originals and send confirmed batches through the library's trash lease."""
from dataclasses import dataclass
from datetime import date
import math
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot
from PySide6.QtWidgets import QMessageBox

from .platform_labels import TRASH
from .clips import Clip
from .replay_library import ReplayEntry, _clip
from .storage import StorageError, _identity, _same_content_identity, read_archive_index


@dataclass(frozen=True)
class ManagedRecording:
    clip: Clip
    path: Path
    category: str
    saved_at: float
    identity: dict

    @property
    def title(self):
        return self.path.name

    @property
    def clip_id(self):
        return self.clip.id

    @property
    def match_id(self):
        return self.clip.match_id

    @property
    def size_bytes(self):
        return self.identity["size"]


def list_managed_recordings(directory):
    directory = Path(directory).resolve()
    index = read_archive_index(directory)
    favorite_files = {item["path"] for item in index["favorites"].values() if isinstance(item.get("path"), str)}
    rows = []
    for key, record in index["owned"].items():
        filename = record.get("path")
        if (record.get("deleted") or not isinstance(filename, str) or filename in favorite_files
                or not isinstance(record.get("identity"), dict)):
            continue
        saved_at = record.get("saved_at")
        if type(saved_at) not in (int, float) or not math.isfinite(saved_at):
            continue
        raw = record.get("clip")
        clip = _clip(raw, directory) if isinstance(raw, dict) else None
        if (not clip or clip.id != key or clip.protected or clip.selection_parent_id
                or clip.status not in {"saved", "superseded"}
                or clip.kind not in {"full_match", "manual", "death", "kill", "multikill"}):
            continue
        try:
            path = Path(filename)
            identity = _identity(path)
            date.fromtimestamp(saved_at)
        except (StorageError, KeyError, OSError, ValueError, TypeError, OverflowError):
            continue
        if str(path) == clip.path and _same_content_identity(identity, record.get("identity") or {}):
            category = "full" if clip.kind == "full_match" else "clip"
            rows.append(ManagedRecording(clip, path, category, saved_at, identity))
    return sorted(rows, key=lambda row: (row.saved_at, row.clip_id), reverse=True)


def format_size(size):
    amount = float(max(0, size))
    for unit in ("B", "KiB", "MiB", "GiB"):
        if amount < 1024:
            return f"{amount:.0f} {unit}" if unit == "B" else f"{amount:.1f} {unit}"
        amount /= 1024
    return f"{amount:.2f} TiB"


def filter_managed_recordings(rows, categories, start=None, end=None):
    """Include both ends of a date range in the user's local calendar."""
    return [row for row in rows if row.category in categories
            and (start is None or date.fromtimestamp(row.saved_at) >= start)
            and (end is None or date.fromtimestamp(row.saved_at) <= end)]


class _ScanSignals(QObject):
    finished = Signal(int, object, str)


class _Scan(QRunnable):
    def __init__(self, directory, generation):
        super().__init__()
        self.directory, self.generation = directory, generation
        self.signals = _ScanSignals()

    def run(self):
        try:
            rows = list_managed_recordings(self.directory)
        except (OSError, StorageError) as error:
            self.signals.finished.emit(self.generation, [], str(error))
        else:
            self.signals.finished.emit(self.generation, rows, "")


class StorageManagement(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.panel = window.replay_panel
        self.dialog = None
        self.directory = None
        self.generation = 0
        self.scanning = False
        self.refresh_again = False
        self.items = {}
        self.awaiting_result = False
        self.panel.trash_busy_changed.connect(self._trash_changed)

    def open(self):
        from .storage_manager_dialog import StorageManagerDialog
        if self.dialog is None:
            parent = self.window.settings_dialog if self.window.settings_dialog.isVisible() else self.window
            self.dialog = StorageManagerDialog(parent)
            self.dialog.refresh_requested.connect(self.refresh)
            self.dialog.preview_requested.connect(self.preview)
            self.dialog.delete_requested.connect(self.remove)
            self.dialog.finished.connect(self._closed)
            self.dialog.open()
            self.refresh()
        else:
            self.dialog.raise_()
            self.dialog.activateWindow()

    def _closed(self, _result):
        if self.dialog:
            self.panel.close_storage_preview(self.dialog)
            self.dialog.deleteLater()
        self.dialog = None
        self.items.clear()
        self.generation += 1
        self.scanning = False
        self.refresh_again = False
        self.awaiting_result = False

    def refresh(self):
        if not self.dialog:
            return
        if self.scanning:
            self.refresh_again = True
            return
        self.directory = Path(self.panel.directory).resolve()
        self.generation += 1
        self.scanning = True
        self.dialog.set_busy(True)
        task = _Scan(self.directory, self.generation)
        task.signals.finished.connect(self._loaded)
        QThreadPool.globalInstance().start(task)

    @Slot(int, object, str)
    def _loaded(self, generation, rows, error):
        if not self.dialog or generation != self.generation:
            return
        self.scanning = False
        if self.refresh_again or self.directory != Path(self.panel.directory).resolve():
            self.refresh_again = False
            self.refresh()
            return
        items = {row.clip_id: row for row in rows}
        preview_id = self.panel.private_preview_clip_id
        prior, current = self.items.get(preview_id), items.get(preview_id)
        if prior and (not current or current.path != prior.path or
                      not _same_content_identity(prior.identity, current.identity)):
            self.panel.close_storage_preview(self.dialog)
        self.items = items
        self.dialog.set_items(rows)
        if error:
            self.dialog.set_status("读取录像清单失败：" + error)
        self.dialog.set_busy(self.panel.trash_busy)

    @Slot(str)
    def preview(self, clip_id):
        if not self.dialog or self.scanning or self.panel.trash_busy:
            return
        row = self.items.get(clip_id)
        try:
            available = (self.directory == Path(self.panel.directory).resolve() and row is not None
                         and _same_content_identity(_identity(row.path), row.identity))
        except (StorageError, OSError, ValueError):
            available = False
        if not available:
            self.dialog.set_status("录像已移走或发生变化，请从刷新后的清单重新选择。")
            self.refresh()
            return
        entry = self.panel.entries.get(clip_id)
        if entry is None or entry.path != row.path or not entry.available:
            entry = ReplayEntry(row.clip, row.title, {}, True, row.saved_at)
        if not self.panel._open_private_preview(entry, window_parent=self.dialog):
            self.dialog.set_status("录像正在整理，暂时无法打开预览。")

    def remove(self, clip_ids):
        if not self.dialog or self.scanning or self.panel.trash_busy:
            return
        ids = list(dict.fromkeys(clip_ids))
        if not ids:
            return
        if self.directory != Path(self.panel.directory).resolve() or not all(key in self.items for key in ids):
            self.dialog.set_status("录像清单已变化，请重新选择。")
            self.refresh()
            return
        rows = [self.items[key] for key in ids]
        full = sum(row.category == "full" for row in rows)
        size = format_size(sum(row.size_bytes for row in rows))
        days = sorted(date.fromtimestamp(row.saved_at) for row in rows)
        message = (f"将 {full} 段整局录像和 {len(rows)-full} 段回放短片移至{TRASH}？\n"
                   f"保存日期 {days[0]} 至 {days[-1]}，共 {size}。\n"
                   f"收藏副本会保留。清空系统{TRASH}后才会释放磁盘空间。")
        if QMessageBox.question(self.dialog, f"移至{TRASH}", message,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
            return
        if not self.dialog or self.directory != Path(self.panel.directory).resolve():
            return
        self.awaiting_result = True
        if not self.panel.trash_recordings(rows):
            self.awaiting_result = False
            self.dialog.set_status("正在处理其他录像，请稍后重试。")

    def _trash_changed(self, busy):
        if not self.dialog:
            return
        self.dialog.set_busy(busy or self.scanning)
        if not busy:
            if self.awaiting_result:
                self.dialog.set_status(self.panel.favorite_status.text())
                self.awaiting_result = False
            self.refresh()
