"""Local archive browsing and explicit, separately confirmed live review controls."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import json
import os
import sys
import threading
import time

from PySide6.QtCore import (QDir, QEvent, QItemSelectionModel, QObject, QPoint, QProcess, QRectF, QRunnable, QSignalBlocker, QSize, Qt,
                            QThreadPool, QTimer, QUrl, Signal)
from PySide6.QtGui import (QActionGroup, QColor, QDesktopServices, QFont, QFontMetrics, QIcon, QImage, QKeySequence, QPainter,
                           QPainterPath, QPen, QPixmap, QShortcut)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QCheckBox, QDialog, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit,
    QPushButton, QSizePolicy, QSlider, QSplitter, QStackedWidget, QTextEdit, QToolButton, QVBoxLayout, QWidget, QWidgetAction,
)

from .platform_labels import FILE_MANAGER, PRIMARY_MODIFIER, TRASH
from .choice_controls import ChoiceComboBox as QComboBox
from .cast_preview import CastPreview
from .match_history import HistoryScan, record_breakdown, record_kind
from .replay_library import (CLIP_TYPE_LABELS, MatchGroup, ReplayEntry, ensure_thumbnail, load_library,
                             referenced_media_paths, media_file_signature)
from .match_timeline import MatchTimeline
from .match_timeline_slider import MatchTimelineSlider
from .export_scope_dialog import ScopeChoice, choose_scope
from .audio_controls import LocalAudioControl
from .player_icons import icon
from .room_chrome import _ChromeButton
from .timeline_buttons import RangeMarkButton, TransportPill
from .vault_deaths import death_clip_categories
from .ui_theme import (CARD_INSET, CARD_RADIUS, CONTROL_GAP, CONTROL_RADIUS, INNER_RADIUS, ROW_GAP, SECTION_GAP,
                       chevron_path, is_dark_theme, primary_button_styles, slider_styles, theme_colors, watch_theme)


def _time(milliseconds: int) -> str:
    seconds = max(0, int(milliseconds)) // 1000
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def _precise_time(milliseconds: int) -> str:
    return f"{_time(milliseconds)}.{max(0, int(milliseconds)) % 1000:03d}"


def _compact_time(milliseconds: int, *, tenths: bool = False) -> str:
    if tenths:
        total_tenths = round(max(0, int(milliseconds)) / 100)
        seconds, frac = divmod(total_tenths, 10)
        return f"{seconds // 60:02d}:{seconds % 60:02d}.{frac}"
    return _time(milliseconds)


def _rgba(color: str, alpha: float) -> str:
    """A translucent stylesheet color derived from one palette token."""
    value = QColor(color)
    return f"rgba({value.red()}, {value.green()}, {value.blue()}, {max(0, min(255, round(alpha * 255)))})"


def _entry_stats(entry) -> str:
    """Recognized kills/deaths inside the clip range; empty when not recorded."""
    summary = getattr(entry, "event_summary", None)
    if not isinstance(summary, dict):
        return ""
    parts = []
    for key, unit in (("kill_count", "杀"), ("death_count", "死")):
        value = summary.get(key)
        if type(value) is int and value >= 0:
            parts.append(f"{value}{unit}")
    return " ".join(parts)


class _Signals(QObject):
    loaded = Signal(int, object)
    thumbnail = Signal(int, str, str)
    failed = Signal(int, str)
    finished = Signal(int)


class _FavoriteSignals(QObject):
    completed = Signal(int, object)
    failed = Signal(int, str)
    finished = Signal(int)


class _MatchupSignals(QObject):
    loaded = Signal(str, object, object)


class _ReadMatchups(QRunnable):
    def __init__(self, group, history, scope):
        super().__init__()
        self.group, self.history, self.scope = group, history, scope
        self.signals = _MatchupSignals()

    def run(self):
        from .battle_room_data import match_evidence
        try:
            report, _, _ = match_evidence(self.group, self.history, self.history.directory)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError):
            report = None
        self.signals.loaded.emit(self.group.match_id, self.scope, report)


def _set_favorite(directory, entry, favorites_dir, enabled):
    from .storage import set_favorite
    return set_favorite(directory, entry, favorites_dir, enabled)


class _FavoriteJob(QRunnable):
    def __init__(self, token, directory, entry, favorites_dir, enabled):
        super().__init__()
        self.token, self.directory, self.entry = token, directory, entry
        self.favorites_dir, self.enabled = favorites_dir, enabled
        self.signals = _FavoriteSignals()

    def run(self):
        try:
            result = _set_favorite(self.directory, self.entry, self.favorites_dir, self.enabled)
            self.signals.completed.emit(self.token, result)
        except Exception as error:
            self.signals.failed.emit(self.token, str(error)[:500])
        finally:
            self.signals.finished.emit(self.token)


class _TrashJob(QRunnable):
    def __init__(self, token, directory, values, *, prepare):
        super().__init__()
        self.token, self.directory, self.values, self.prepare = token, directory, values, prepare
        self.signals = _FavoriteSignals()
        self.cancelled = threading.Event()

    def run(self):
        from .library_actions import prepare_trash, trash_prepared
        try:
            if self.cancelled.is_set():
                return
            result = (prepare_trash(self.directory, self.values) if self.prepare else
                      trash_prepared(self.directory, self.values, cancelled=self.cancelled.is_set))
            self.signals.completed.emit(self.token, result)
        except Exception as error:
            self.signals.failed.emit(self.token, str(error)[:500])
        finally:
            self.signals.finished.emit(self.token)


class _ArchiveStatus(QLabel):
    """Reserve every wrapped line inside the horizontal media splitter."""

    def _fit_lines(self):
        height = self.heightForWidth(self.width())
        if height >= 0 and height != self.minimumHeight():
            self.setMinimumHeight(height)

    def setText(self, text):
        super().setText(text)
        self._fit_lines()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._fit_lines()


class _ReplayListItem(QListWidgetItem):
    SECTION_ORDER = {kind: rank for rank, kind in enumerate(CLIP_TYPE_LABELS)}

    def __init__(self, number):
        super().__init__()
        self.number = number  # Stable chronological card number, also breaks sorting ties.
        self.sort_key = (number,)

    def __lt__(self, other):
        return self.sort_key < other.sort_key

    def set_order(self, entry, mode):
        kills = entry.event_summary.get("kill_count", 0)
        kills = kills if type(kills) is int and kills > 0 else 0
        if mode == "kills":
            self.sort_key = (-kills, self.number)
        elif mode == "type":
            kind = entry.section_kind
            self.sort_key = (self.SECTION_ORDER[kind], 0 if kind in ("full_match", "manual") else -kills, self.number)
            return kind
        elif mode == "featured":
            self.sort_key = (entry.selected_rank is None, entry.selected_rank or 0, self.number)
        else:
            self.sort_key = (self.number,)


class _ReplaySectionItem(_ReplayListItem):
    """A nonselectable, full-width heading in the same scrolling list as its clips."""

    def __init__(self, kind, view):
        super().__init__(0)
        self.kind = kind
        self.sort_key = (self.SECTION_ORDER[kind],)
        self.setFlags(Qt.ItemFlag.NoItemFlags)
        self.heading = QWidget()
        self.heading.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout = QHBoxLayout(self.heading)
        layout.setContentsMargins(_ReplayCard._PAD_X, 8, _ReplayCard._PAD_X, 3)
        layout.setSpacing(CONTROL_GAP)
        title = QLabel(CLIP_TYPE_LABELS[kind])
        title.setObjectName("clipSectionTitle")
        self.count_label = QLabel()
        self.count_label.setObjectName("clipSectionCount")
        rule = QWidget()
        rule.setObjectName("clipSectionRule")
        rule.setFixedHeight(1)
        layout.addWidget(title)
        layout.addWidget(self.count_label)
        layout.addWidget(rule, 1)
        view.addItem(self)
        view.setItemWidget(self, self.heading)

    def set_count(self, count):
        text = f"{count} 段"
        if self.count_label.text() != text:
            self.count_label.setText(text)
            self.setData(Qt.ItemDataRole.AccessibleTextRole, f"{CLIP_TYPE_LABELS[self.kind]}，{text}")


class _ReplayCard(QWidget):
    selected = Signal(str, object)
    favorite_clicked = Signal(str)
    preview_clicked = Signal(str)
    double_clicked = Signal(str)
    context_requested = Signal(str, QPoint)
    _PAD_X = 6
    _PAD_Y = 6

    def __init__(self, entry, number, parent=None, *, cover_width=240):
        super().__init__(parent)
        self.clip_id = entry.clip_id
        self.cover_width = cover_width
        self.compact = False
        self._selected = False
        self._busy = False
        self._picture = QPixmap()
        self._duration_text = _time(entry.duration_ms) + ("" if entry.available else " · 文件缺失")
        self.setObjectName("replayCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setAccessibleName(entry.title)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(self._PAD_X, self._PAD_Y, self._PAD_X, self._PAD_Y)
        layout.setSpacing(3)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.cover = QLabel()
        self.cover.setObjectName("cardCover")
        self.cover.setFixedSize(cover_width, round(cover_width * 9 / 16))
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.cover, 0, Qt.AlignmentFlag.AlignHCenter)
        self.badge = QLabel(self.cover)
        self.badge.setObjectName("coverBadge")
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.badge.move(6, 6)
        self.heart = QPushButton(self.cover)
        self.heart.setObjectName("coverHeart")
        self.heart.setCheckable(True)
        self.heart.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.heart.setAutoDefault(False)
        self.heart.setDefault(False)
        self.heart.setCursor(Qt.CursorShape.PointingHandCursor)
        self.heart.setFixedSize(24, 24)
        self.heart.move(cover_width - 30, 6)
        self.heart.clicked.connect(self._on_heart_clicked)
        self.preview = QPushButton(self.cover)
        self.preview.setObjectName("coverPlay")
        self.preview.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.preview.setAutoDefault(False)
        self.preview.setDefault(False)
        self.preview.setCursor(Qt.CursorShape.PointingHandCursor)
        self.preview.setIcon(icon("play", color="#ffffff", size=16))
        self.preview.setAccessibleName("本地预览：" + entry.title)
        self.preview.setFixedSize(24, 24)
        self.preview.setToolTip("本地播放；投放期间另开私密预览，不改变播出")
        self.preview.clicked.connect(lambda: self.preview_clicked.emit(self.clip_id))
        self._caption_text = f"{number:02d}  {entry.title}"
        self.caption = QLabel(self._caption_text)
        self.caption.setMinimumWidth(0)
        self.caption.setContentsMargins(0, 3, 0, 0)
        self.caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.caption.setWordWrap(False)
        self.caption.setFixedHeight(self.caption.fontMetrics().lineSpacing() + 5)
        self.caption.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.caption.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.caption)
        # One quiet meta line under the title: recognized kills/deaths, then length.
        self._meta_box = QWidget()
        self._meta_box.setMinimumWidth(0)
        self._meta_box.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._meta_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        meta = QHBoxLayout(self._meta_box)
        meta.setContentsMargins(0, 0, 0, 0)
        meta.setSpacing(0)
        meta.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.stats = QLabel()
        self.stats.setMinimumWidth(0)
        self.stats.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.stats.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.stats.hide()
        meta.addWidget(self.stats)
        self.duration = QLabel(self._duration_text)
        self.duration.setMinimumWidth(0)
        self.duration.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.duration.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.duration.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        meta.addWidget(self.duration, 1)
        layout.addWidget(self._meta_box)
        self.set_entry(entry)
        self._theme_binding = watch_theme(self, self._apply_theme)

    def _apply_theme(self):
        colors = theme_colors()
        selected = self._selected
        self.cover.setStyleSheet("QLabel#cardCover { background: transparent; border: none; }")
        self.caption.setStyleSheet("color:" + (colors["accent"] if selected else colors["text"]) +
                                   "; font-size:13px; font-weight:" + ("600" if selected else "500") + ";")
        for label in (self.stats, self.duration):
            label.setStyleSheet("color:" + colors["muted"] + "; font-size:11.5px;")
        # Grid cards show selection on the cover ring; the title list uses a row tint.
        fill = colors["selection"] if selected and self.compact else "transparent"
        hover = colors["selection"] if selected and self.compact else _rgba(colors["text"], .05)
        self.setStyleSheet(f"#replayCard {{ border:none; border-radius:{INNER_RADIUS}px; background:{fill}; }}"
                           f"#replayCard:hover {{ background:{hover}; }}")
        self._style_overlays()
        self._layout_badge()
        if not self.compact:
            self._render_cover()
        self._update_caption()

    def _on_heart_clicked(self):
        entry = getattr(self, "_entry", None)
        if entry is not None:
            self.heart.setChecked(bool(entry.favorite))
        self.favorite_clicked.emit(self.clip_id)

    def _style_overlays(self):
        colors = theme_colors()
        small = self.cover_width < 124 and not self.compact
        entry = getattr(self, "_entry", None)
        favorite = bool(entry and entry.favorite)
        busy = bool(getattr(self, "_busy", False))
        size = 20 if small else 24
        if self.compact:
            base, hover, play_ink = "transparent", colors["hover"], colors["text"]
            play_disabled = colors["disabled"]
            heart_ink = colors["muted"] if busy else (colors["pink"] if favorite else colors["muted"])
            heart_disabled = colors["muted"] if busy else colors["disabled"]
            focus_ring = colors["accent"]
        else:
            # Overlays sit on video pixels, so they keep one dark scrim in both themes.
            base, hover, play_ink = "rgba(12, 16, 26, 175)", "rgba(12, 16, 26, 232)", "#ffffff"
            play_disabled = "#8c96aa"
            heart_ink = "#eef0fa" if busy else ("#ff8caf" if favorite else "#ffffff")
            heart_disabled = "#d0d7e6" if busy else "#8c96aa"
            focus_ring = theme_colors(dark=True)["accent"]
        for button, name in ((self.heart, "coverHeart"), (self.preview, "coverPlay")):
            button.setFixedSize(size, size)
            button.setStyleSheet(
                f"QPushButton#{name}, QPushButton#{name}:checked {{ background:{base}; padding:0;"
                f" border:1.5px solid transparent; border-radius:{size // 2}px; min-width:0; min-height:0; }}"
                f"QPushButton#{name}:hover, QPushButton#{name}:checked:hover {{ background:{hover}; }}"
                f"QPushButton#{name}:focus, QPushButton#{name}:checked:focus {{ border:1.5px solid {focus_ring};"
                f" background:{hover}; }}"
                f"QPushButton#{name}:disabled, QPushButton#{name}:checked:disabled {{ background:{base};"
                f" border-color:transparent; }}")
        heart_name = "busy" if busy else ("heart_filled" if favorite else "heart_outline")
        self.heart.setProperty("replayIconName", heart_name)
        self.heart.setIcon(icon(heart_name, color=heart_ink, size=16, disabled_color=heart_disabled))
        self.heart.setIconSize(QSize(12, 12) if small else QSize(14, 14))
        self.preview.setProperty("replayIconName", "play")
        self.preview.setIcon(icon("play", color=play_ink, size=16, disabled_color=play_disabled))
        self.preview.setIconSize(QSize(9, 9) if small else QSize(11, 11))
        if self._selected and entry is not None and entry.clip.kind != "full_match":
            fill, ink, border = colors["accent_fill"], colors["on_accent"], colors["accent_border"]
        else:
            # Keep labels readable even on a bright or purple video frame.
            fill, ink = "rgba(20, 25, 35, 232)", "#f3f6fb"
            border = "#6b778c" if is_dark_theme(colors) else "#4a5362"
        self.badge.setStyleSheet(f"QLabel#coverBadge {{ background:{fill}; color:{ink}; font-weight:700;"
                                 f" border:1px solid {border}; border-radius:{8 if small else 9}px;"
                                 + (" padding:1px 6px; font-size:10px; }" if small else " padding:2px 8px; font-size:11px; }"))

    def _layout_badge(self):
        entry = getattr(self, "_entry", None)
        if self.compact or entry is None:
            return
        small = self.cover_width < 124
        pad = 5 if small else 6
        self.heart.move(self.cover_width - self.heart.width() - pad, pad)
        self.preview.move(self.cover_width - self.preview.width() - pad,
                          self.cover.height() - self.preview.height() - pad)
        candidates = []
        if entry.clip.kind == "full_match":
            candidates = ["整局录像", "整局"]
        elif entry.selected_rank:
            recommended = "推荐" in entry.selection_basis
            prefix = "建议" if recommended else "精选"
            candidates = [f"{prefix} {entry.selected_rank}", f"{prefix}{entry.selected_rank}"]
        if not candidates:
            self.badge.hide()
            return
        avail = max(24, self.cover_width - self.heart.width() - pad * 3)
        badge_font = QFont(self.badge.font())
        badge_font.setPixelSize(10 if small else 11)
        badge_font.setWeight(QFont.Weight.Bold)
        fm = QFontMetrics(badge_font)
        h_pad = 12 if small else 16
        v_pad = 4 if small else 6
        chosen = candidates[-1]
        for text in candidates:
            if fm.horizontalAdvance(text) + h_pad + 2 <= avail:
                chosen = text
                break
        if fm.horizontalAdvance(chosen) + h_pad + 2 > avail:
            chosen = fm.elidedText(chosen, Qt.TextElideMode.ElideRight, max(12, avail - h_pad))
        self.badge.setText(chosen)
        width = min(avail, fm.horizontalAdvance(chosen) + h_pad + 2)
        height = max(17 if small else 20, fm.height() + v_pad)
        self.badge.setMaximumWidth(16777215)
        self.badge.setFixedSize(width, height)
        self.badge.move(pad, pad)
        self.badge.show()

    def set_entry(self, entry, busy=False):
        self._entry = entry
        self._busy = bool(busy)
        favorite = bool(entry.favorite)
        self.heart.setText("")
        self.heart.setChecked(favorite)
        self.heart.setProperty("favorite", favorite)
        self.heart.setProperty("busy", self._busy)
        self.heart.setEnabled(entry.available or favorite)
        self.preview.setEnabled(entry.available)
        label = "取消收藏" if favorite else "收藏片段"
        self.heart.setAccessibleName(label + "：" + entry.title)
        self.heart.setAccessibleDescription(
            "正在更新收藏状态" if self._busy else
            "已收藏，点击或按空格移出收藏夹" if favorite else
            "未收藏，点击或按空格复制到收藏目录"
        )
        self.heart.setToolTip("正在更新收藏状态…" if self._busy else
                              "移出收藏夹，已保存的收藏副本会保留。" if favorite else
                              "复制到收藏目录，自动缓存清理不会删除收藏副本。")
        stats = _entry_stats(entry)
        self.stats.setText(stats + " · " if stats else "")
        self.stats.setVisible(bool(stats))
        self._duration_text = _time(entry.duration_ms) + ("" if entry.available else " · 文件缺失")
        self.duration.setText(self._duration_text)
        if entry.clip.kind == "full_match":
            self.badge.setToolTip("完整比赛录像；可本地播放、手动投放或导出，不加入自动精选。")
        elif entry.selected_rank:
            recommended = "推荐" in entry.selection_basis
            self.badge.setToolTip(f"建议第 {entry.selected_rank} 个播放" if recommended
                                  else f"自动精选 · 第 {entry.selected_rank} 段")
        explanation = ("旧记录没有当时的选播名单；这里是按当前规则建议的播放顺序，不是击杀数。"
                       if entry.selected_rank and "推荐" in entry.selection_basis else
                       "这是当局自动选出的片段和播放顺序，不是击杀数。" if entry.selected_rank else "")
        self.setToolTip(f"{entry.title}\n{entry.selection_basis if entry.selected_rank else ''}\n{explanation}\n"
                        "计数来自片段范围内的识别，不等于赛后战绩总数。")
        self.set_cover(entry.thumbnail_path)
        self._update_caption()

    def set_cover(self, path):
        self._picture = QPixmap(str(path)) if path else QPixmap()
        self._scale_cover()

    def set_cover_width(self, width):
        if self.cover_width == width:
            return
        self.cover_width = width
        self.cover.setFixedSize(width, round(width * 9 / 16))
        self._scale_cover()
        self._update_caption()

    def set_compact(self, compact):
        if self.compact == compact:
            return
        self.compact = compact
        layout = self.layout()
        layout.setDirection(QBoxLayout.Direction.LeftToRight if compact else QBoxLayout.Direction.TopToBottom)
        layout.setContentsMargins(10, 4, 8, 4) if compact else layout.setContentsMargins(
            self._PAD_X, self._PAD_Y, self._PAD_X, self._PAD_Y)
        layout.setSpacing(CONTROL_GAP if compact else 3)
        layout.setAlignment(Qt.AlignmentFlag.AlignVCenter if compact else Qt.AlignmentFlag.AlignTop)
        self.cover.setVisible(not compact)
        self.caption.setContentsMargins(0, 0, 0, 0) if compact else self.caption.setContentsMargins(0, 3, 0, 0)
        self.caption.setWordWrap(False)
        self.caption.setFixedHeight(self.caption.fontMetrics().lineSpacing() + (3 if compact else 5))
        self.caption.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.caption.setText(self._caption_text)
        self._meta_box.setSizePolicy(
            QSizePolicy.Policy.Maximum if compact else QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )
        self.duration.setSizePolicy(
            QSizePolicy.Policy.Maximum if compact else QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Fixed,
        )
        layout.setStretch(1, 1 if compact else 0)
        for button in (self.preview, self.heart):
            if compact:
                button.setParent(self)
                layout.addWidget(button)
                button.show()
            else:
                layout.removeWidget(button)
                button.setParent(self.cover)
                button.show()
        self._apply_theme()
        if not compact:
            self._scale_cover()
        self._update_caption()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_caption()

    def _update_caption(self):
        caption_font = QFont(self.caption.font())
        caption_font.setPixelSize(13)
        caption_font.setWeight(QFont.Weight.DemiBold if self._selected else QFont.Weight.Medium)
        metrics = QFontMetrics(caption_font)
        avail = self.caption.width() if self.compact else (
            min(self.caption.width(), self.cover_width) if self.caption.width() > 0 else self.cover_width)
        width = max(10, avail - 2)
        text = metrics.elidedText(self._caption_text, Qt.TextElideMode.ElideRight, width)
        self.caption.setText(text)
        self.caption.setToolTip(self._caption_text)
        if self.compact:
            self.duration.setText(self._duration_text)
        else:
            meta_font = QFont(self.duration.font())
            meta_font.setPixelSize(12)
            meta_fm = QFontMetrics(meta_font)
            stats_w = meta_fm.horizontalAdvance(self.stats.text()) if self.stats.isVisible() else 0
            rem = max(16, self.cover_width - stats_w - 2)
            dur_text = meta_fm.elidedText(self._duration_text, Qt.TextElideMode.ElideRight, rem)
            self.duration.setText(dur_text)
            self.duration.setToolTip(self._duration_text if dur_text != self._duration_text else "")

    def _render_cover(self):
        w, h = self.cover.width(), self.cover.height()
        if w <= 0 or h <= 0:
            return
        colors = theme_colors()
        scale = 2
        canvas = QPixmap(w * scale, h * scale)
        canvas.setDevicePixelRatio(scale)
        canvas.fill(Qt.GlobalColor.transparent)
        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        radius = float(CONTROL_RADIUS)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), radius, radius)
        painter.save()
        painter.setClipPath(clip)
        painter.fillRect(QRectF(0, 0, w, h), QColor("#0c101a" if not self._picture.isNull() else colors["raised"]))
        if not self._picture.isNull():
            scaled = self._picture.size().scaled(w, h, Qt.AspectRatioMode.KeepAspectRatio)
            x = (w - scaled.width()) / 2.0
            y = (h - scaled.height()) / 2.0
            painter.drawPixmap(QRectF(x, y, scaled.width(), scaled.height()),
                               self._picture, QRectF(self._picture.rect()))
        painter.restore()
        if self._selected:
            painter.setPen(QPen(QColor(colors["accent"]), 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), radius - 0.5, radius - 0.5)
        else:
            edge = QColor(colors["border"])
            edge.setAlpha(110)
            painter.setPen(QPen(edge, 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), radius, radius)
        painter.end()
        self.cover.setPixmap(canvas)

    def _scale_cover(self):
        self._style_overlays()
        self._layout_badge()
        if not self.compact:
            self._render_cover()

    def set_selected(self, selected):
        if self._selected == bool(selected):
            return
        self._selected = bool(selected)
        self._apply_theme()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.selected.emit(self.clip_id, event.modifiers())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            self.double_clicked.emit(self.clip_id)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        self.context_requested.emit(self.clip_id, event.globalPos())
        event.accept()


class _CirclePlayButton(QPushButton):
    """Fixed circular play/pause button immune to ancestor QPushButton QSS."""

    _SIZE = 40

    def __init__(self, parent=None, *, size=None):
        super().__init__(parent)
        self._size = int(size) if size is not None else self._SIZE
        self._hovered = False
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFixedSize(self._size, self._size)

    def sizeHint(self):
        return QSize(self._size, self._size)

    def minimumSizeHint(self):
        return QSize(self._size, self._size)

    def event(self, event):
        kind = event.type()
        if kind == QEvent.Type.HoverEnter:
            self._hovered = True
            self.update()
        elif kind in (QEvent.Type.HoverLeave, QEvent.Type.Leave):
            self._hovered = False
            self.update()
        elif kind in (QEvent.Type.EnabledChange, QEvent.Type.FocusIn, QEvent.Type.FocusOut,
                      QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange):
            if not self.isEnabled():
                self._hovered = False
            self.update()
        return super().event(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        from .ui_surfaces import surface_tokens
        c = theme_colors()
        t = surface_tokens(c)
        side = float(min(self.width(), self.height()))
        rect = QRectF((self.width() - side) / 2.0, (self.height() - side) / 2.0, side, side)
        enabled = self.isEnabled()
        focused = enabled and self.hasFocus()
        if not enabled:
            fill, border = c["primary_disabled_bg"], t["input_border"]
        elif self.isDown():
            fill, border = c["primary_pressed"], c["primary_pressed_border"]
        elif self._hovered or self.underMouse():
            fill, border = c["primary_hover"], c["primary_hover_border"]
        else:
            fill, border = c["primary_fill"], c["primary_border"]
        if focused:
            painter.setPen(QPen(QColor(c["primary_focus"]), 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(rect.adjusted(1.0, 1.0, -1.0, -1.0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(fill))
            painter.drawEllipse(rect.adjusted(3.5, 3.5, -3.5, -3.5))
        else:
            painter.setPen(QPen(QColor(border), 1.0))
            painter.setBrush(QColor(fill))
            painter.drawEllipse(rect.adjusted(0.5, 0.5, -0.5, -0.5))
        if not self.icon().isNull():
            icon_size = self.iconSize()
            iw, ih = icon_size.width(), icon_size.height()
            ix = round((self.width() - iw) / 2)
            iy = round((self.height() - ih) / 2)
            self.icon().paint(painter, ix, iy, iw, ih, Qt.AlignmentFlag.AlignCenter, QIcon.Mode.Normal)


class _Poster(QWidget):
    """A sharp, letterboxed cover while the local player has not started."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = QPixmap()
        self.message = "选择对局或片段后，在这里查看画面"
        self.setMinimumSize(200, 112)

    def set_cover(self, path: Path | None):
        self.image = QPixmap(str(path)) if path else QPixmap()
        self.update()

    def set_frame(self, frame, message=""):
        self.message = message or "等待投放监控画面…"
        if frame is None:
            self.image = QPixmap()
        else:
            data = frame.copy(order="C")
            height, width = data.shape[:2]
            self.image = QPixmap.fromImage(QImage(data.data, width, height, data.strides[0],
                                                  QImage.Format.Format_BGR888).copy())
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        colors = theme_colors()
        dark = QColor(colors["window"]).lightness() < 128
        radius = float(INNER_RADIUS)
        rect = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
        painter.save()
        painter.setClipPath(clip)
        painter.fillRect(rect, QColor("#0c101a"))
        if self.image.isNull():
            painter.setPen(QColor("#9da8c6"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.message)
        else:
            size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            x, y = (self.width() - size.width()) / 2.0, (self.height() - size.height()) / 2.0
            painter.drawPixmap(QRectF(x, y, size.width(), size.height()),
                               self.image, QRectF(self.image.rect()))
        painter.restore()
        edge = QColor(255, 255, 255, 22) if dark else QColor(colors["border"])
        if not dark:
            edge.setAlpha(90)
        painter.setPen(QPen(edge, 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)


class _LoadJob(QRunnable):
    def __init__(self, generation: int, directory: Path, options=None, protected_match=None):
        super().__init__()
        self.generation, self.directory = generation, directory
        self.signals = _Signals()
        self.cancelled = threading.Event()
        self.options = dict(options or {})
        self.protected_match = protected_match
        self.history = None
        self.media_paths = set()
        self.media_stamp = ()

    def run(self):
        try:
            self.media_paths = referenced_media_paths(self.directory)
            self.media_stamp = media_file_signature(self.media_paths)
            self.history = HistoryScan(self.directory)
            groups = load_library(self.directory, history=self.history, **self.options)
            if self.cancelled.is_set():
                return
            self.history.reconcile(groups, self.protected_match)
            self.signals.loaded.emit(self.generation, groups)
            for group in groups:
                for entry in group.clips:
                    if self.cancelled.is_set():
                        return
                    thumbnail = ensure_thumbnail(entry, self.directory / "cache" / "replay-thumbnails")
                    if thumbnail:
                        self.signals.thumbnail.emit(self.generation, entry.clip_id, str(thumbnail))
        except Exception as error:
            self.signals.failed.emit(self.generation, str(error)[:500])
        finally:
            self.signals.finished.emit(self.generation)


class _FileCheckJob(QRunnable):
    def __init__(self, generation, paths):
        super().__init__()
        self.generation, self.paths = generation, set(paths)
        self.signals = _Signals()

    def run(self):
        try:
            self.signals.loaded.emit(self.generation, media_file_signature(self.paths))
        finally:
            self.signals.finished.emit(self.generation)


class _PreviewWindow(QDialog):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel

    def done(self, result):
        self.panel._close_private_preview()
        super().done(result)


class ReplayPanel(QWidget):
    """Selecting or playing a local file never sends a broadcast command."""

    command_requested = Signal(str, dict)
    analyze_moment = Signal()
    selection_changed = Signal(str)
    match_choices_changed = Signal()
    review_location_changed = Signal(str, int)
    exports_changed = Signal(object)
    private_preview_changed = Signal(str)
    monitor_request_changed = Signal()
    trash_busy_changed = Signal(bool)

    def __init__(self, data_dir: Path, parent=None):
        super().__init__(parent)
        self.directory = Path(data_dir)
        self.favorites_dir = self.directory / "favorites"
        self._library_options = {}
        self.groups: list[MatchGroup] = []
        self.overview_history = None
        self.entries: dict[str, ReplayEntry] = {}
        self.selected: ReplayEntry | None = None
        self.review: dict = {}
        self.current_match = None
        self.connected = False
        self._generation = 0
        self._jobs = {}
        self._favorite_jobs = {}
        self._death_reports = {}
        self._favorite_sequence = 0
        self._favorite_pending = set()
        self._trash_jobs = {}
        self._trash_reservations = {}
        self._trash_sequence = 0
        self._trash_gate = self._trash_release = None
        self._trash_closing = False
        self._close_pending = False
        self._refresh_pending = False
        self._card_widgets = {}
        self._loading = False
        self._signature = None
        self._media_paths = set()
        self._media_stamp = ()
        self._file_check = None
        self._closed = False
        self._command_pending = False
        self._pending_revision = None
        self._command_sequence = 0
        self._pending_message = None
        self._pending_loop = None
        self._seek_context = None
        self._review_preparing = False
        self._entry_allowed = False
        self._phase = "unknown"
        self._control_generation = None
        self._storage_busy = False
        self._preview_gate = None
        self._export_gate = None
        self._export_dialogs = {}
        self._export_sequence = 0
        self.timeline = MatchTimeline()
        self._review_location = ("", 0)
        self._setting_location = False
        self._browse_gap = False
        self._preview_entry = None
        self._private_entry = None
        self._private_seek_pending = None
        self._private_preview_gate = None
        self._monitor_kind = ""
        self.needs_obs_frames = False
        self._runtime_mode = "observe"
        self._key_direction = 0
        self._key_target = self._key_context = None
        self._key_pending = False
        self._local_in = self._local_out = None
        self._local_loop = False
        self._local_loop_mode = "off"
        self._local_clip_loop_id = None
        self._manual_range_memory = None
        self._range_drag_context = None
        self._cover_layout_pending = False
        self._last_grid_layout = None
        self._reveal_selected_on_layout = False
        self._local_seek_pending = None
        self._handoff_audio_tail = False
        self._local_range_adjusting = False
        self._local_message = ""
        self._cover_width = self._read_cover_width()
        self.setObjectName("replayLibrary")
        self.setAccessibleName("回放资料库")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QVBoxLayout(self)
        self._main_layout = layout
        layout.setContentsMargins(SECTION_GAP, ROW_GAP, SECTION_GAP, 0)
        layout.setSpacing(SECTION_GAP)
        self.refresh_button = QToolButton()
        self.refresh_button.setAccessibleName("刷新对战与片段")
        self.refresh_button.setToolTip("重新读取已保存的对战与片段")
        self.refresh_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.refresh_button.setObjectName("refreshMatches")
        self.refresh_button.setFixedSize(36, 36)
        self.refresh_button.setIconSize(QSize(18, 18))
        self.refresh_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.refresh_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_button.clicked.connect(self.refresh_library)
        self.archive_status = _ArchiveStatus("正在读取已保存片段…")
        self.archive_status.setContentsMargins(6, 0, 6, 0)
        self.archive_status.setTextFormat(Qt.TextFormat.PlainText)
        self.archive_status.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.recording_status = QLabel()
        self.recording_status.hide()
        self.favorite_status = QLabel()
        self.favorite_status.hide()
        for label in (self.archive_status, self.recording_status, self.favorite_status):
            label.setMinimumWidth(0)
            label.setWordWrap(True)
            label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        selector = QVBoxLayout()
        selector.setContentsMargins(6, 0, 6, 0)
        selector.setSpacing(CONTROL_GAP)
        self.library_filter = QComboBox()
        self.library_filter.setAccessibleName("回放资料库范围")
        self.library_filter.setIconSize(QSize(14, 14))
        self.library_filter.view().setIconSize(QSize(14, 14))
        self.library_filter.addItem("全部对局（0 段）", "all")
        self.library_filter.addItem("收藏夹（0 段）", "favorites")
        self.library_filter.setAccessibleDescription("全部对局与收藏夹显示全库录像数。阵亡来源显示当前对局匹配的短片数。")
        self.library_filter.setMinimumContentsLength(4)
        self.library_filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.library_filter.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.library_filter.setMinimumWidth(96)
        self.library_filter.view().setMinimumWidth(208)
        self.library_filter.currentIndexChanged.connect(self._filter_changed)
        self.matches = QComboBox()
        self.matches.setMinimumWidth(120)
        self.matches.setMinimumContentsLength(6)
        self.matches.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.matches.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.matches.currentTextChanged.connect(self.matches.setToolTip)
        self.matches.setAccessibleName("选择历史对局")
        self.matches.currentIndexChanged.connect(self._show_match)
        self._standalone_match_row = QWidget()
        self._standalone_match_row.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        standalone_row_layout = QHBoxLayout(self._standalone_match_row)
        standalone_row_layout.setContentsMargins(0, 0, 0, 0)
        standalone_row_layout.setSpacing(8)
        match_label = QLabel("选择对战", self._standalone_match_row)
        match_label.setBuddy(self.matches)
        standalone_row_layout.addWidget(match_label)
        standalone_row_layout.addWidget(self.matches, 1)
        standalone_row_layout.addWidget(self.refresh_button)
        layout.addWidget(self._standalone_match_row)
        library_actions = QHBoxLayout()
        library_actions.setSpacing(CONTROL_GAP)
        self.library_actions_layout = library_actions
        self.cover_scale_title = QLabel("封面大小")
        library_actions.addWidget(self.cover_scale_title)
        self.cover_scale = QSlider(Qt.Orientation.Horizontal)
        self.cover_scale.setObjectName("coverScaleSlider")
        self.cover_scale.setAccessibleName("封面大小")
        self.cover_scale.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.cover_scale.setRange(90, 420)
        self.cover_scale.setSingleStep(10)
        self.cover_scale.setPageStep(30)
        self.cover_scale.setValue(self._cover_width)
        self.cover_scale.setFixedWidth(124)
        self.cover_scale.setToolTip("拖动调整所有封面的大小，松手后记住设置。")
        self.cover_scale.valueChanged.connect(self._resize_covers)
        self.cover_scale.sliderReleased.connect(self._save_cover_width)
        library_actions.addWidget(self.cover_scale)
        self.cover_scale_label = QLabel(f"{self._cover_width} px")
        self.cover_scale_label.setMinimumWidth(54)
        self.cover_scale_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        library_actions.addWidget(self.cover_scale_label)
        self.view_button = QToolButton()
        self.view_button.setText("视图")
        self.view_button.setAccessibleName("视图选项")
        self.view_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.view_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.view_button.setToolTip("片段排序、封面大小与标题列表")
        self.view_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        view_menu = QMenu(self.view_button)
        view_menu.addSection("片段排序")
        self.sort_actions = QActionGroup(view_menu)
        for key, label in (("time", "时间顺序"), ("kills", "击杀数优先"),
                           ("type", "类型分组"), ("featured", "自动精选顺序")):
            action = view_menu.addAction(label)
            action.setData(key)
            action.setCheckable(True)
            self.sort_actions.addAction(action)
            action.setChecked(key == "time")
        self.sort_actions.triggered.connect(self._sort_cards)
        view_menu.addSeparator()
        view_controls = QWidget()
        view_controls.setObjectName("viewMenuControls")
        view_controls.setLayout(library_actions)
        library_actions.setContentsMargins(14, 10, 14, 10)
        view_action = QWidgetAction(view_menu)
        view_action.setDefaultWidget(view_controls)
        view_menu.addAction(view_action)
        self.photo_menu = view_menu.addMenu("本局截图")
        self.photo_menu.menuAction().setVisible(False)
        self.view_button.setMenu(view_menu)
        self.open_button = QPushButton("开始选片（显示等待页）")
        self.open_button.setToolTip("可选：先在 OBS 显示等待页再慢慢选片。已选好片段时可直接点投放。")
        self.open_button.clicked.connect(lambda: self._emit("review_open"))
        self.cancel_button = QPushButton("结束手动回放")
        self.cancel_button.clicked.connect(lambda: self._emit("review_cancel"))
        self.cards = QListWidget()
        self.cards.setViewMode(QListWidget.ViewMode.IconMode)
        self.cards.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.cards.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.cards.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.cards.setMinimumWidth(200)
        self.cards.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.cards.setMovement(QListWidget.Movement.Static)
        self.cards.setIconSize(QSize(self._cover_width, round(self._cover_width * 9 / 16)))
        self.cards.setGridSize(self._card_grid_size())
        self.cards.setSpacing(0)
        self.cards.setWordWrap(True)
        self.cards.setAccessibleName("本局全部已保存片段封面")
        self.cards.setToolTip("精选数字表示播放顺序；旧记录缺少名单时显示建议顺序。双击跳转时间轴，右键可导出或删除。")
        self.cards.currentItemChanged.connect(self._select_item)
        self.cards.itemDoubleClicked.connect(lambda item: self._clip_double_clicked(item.data(Qt.ItemDataRole.UserRole)))
        self.cards.itemSelectionChanged.connect(self._cards_selection_changed)
        self.cards.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.cards.customContextMenuRequested.connect(self._cards_context_menu)
        self.media_split = QSplitter(Qt.Orientation.Horizontal)
        self.media_split.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout.addWidget(self.media_split, 1)
        monitor = QWidget()
        monitor_layout = QVBoxLayout(monitor)
        self._monitor_layout = monitor_layout
        monitor_layout.setContentsMargins(CARD_INSET, 12, CARD_INSET, 12)
        monitor_layout.setSpacing(CONTROL_GAP)
        self.monitor_caption = QLabel("本地预览 · 仅在本窗口播放")
        self.monitor_caption.setMinimumWidth(0)
        self.monitor_caption.setWordWrap(True)
        monitor_header = QHBoxLayout()
        monitor_header.setContentsMargins(0, 0, 0, 0)
        monitor_header.setSpacing(CONTROL_GAP)
        monitor_header.addWidget(self.monitor_caption, 1)
        self.monitor_mode = QComboBox()
        self.monitor_mode.setAccessibleName("投放预览方式")
        self.monitor_mode.addItem("流畅预览", "local")
        self.monitor_mode.addItem("OBS 低帧率", "obs")
        self.monitor_mode.addItem("本地浏览", "browse")
        self._preferred_monitor_mode = "obs" if self._view_settings().get("monitor_mode") == "obs" else "local"
        self.monitor_mode.setCurrentIndex(self.monitor_mode.findData(self._preferred_monitor_mode))
        self.monitor_mode.currentIndexChanged.connect(self._monitor_mode_changed)
        self.monitor_mode.hide()
        monitor_header.addWidget(self.monitor_mode)
        self.analyze_button = _ChromeButton("分析此刻", "arrow_right", parent=self)
        self.analyze_button.setObjectName("replayAnalyzeMomentButton")
        self.analyze_button.setAutoDefault(False)
        self.analyze_button.setDefault(False)
        self.analyze_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.analyze_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.analyze_button.setAccessibleName("在对战分析室中查看当前时刻")
        self.analyze_button.setAccessibleDescription("跳转到对战分析室中当前对局与当前播放时间点对应的事件位置")
        self.analyze_button.setToolTip("跳转到对战分析室，定位到当前对局与此刻时间点")
        self.analyze_button.setEnabled(False)
        self.analyze_button.clicked.connect(self.analyze_moment.emit)
        standalone_row_layout.addStretch()
        standalone_row_layout.addWidget(self.analyze_button)
        monitor_layout.addLayout(monitor_header)
        self.browser = QWidget()
        self.browser.setObjectName("clipBrowser")
        self.browser.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.browser.setMinimumWidth(236)
        browser_layout = QVBoxLayout(self.browser)
        self._browser_layout = browser_layout
        browser_layout.setContentsMargins(max(4, CARD_INSET - _ReplayCard._PAD_X), CARD_INSET,
                                          max(4, CARD_INSET - _ReplayCard._PAD_X), max(8, CARD_INSET - 4))
        browser_layout.setSpacing(12)
        tools = QHBoxLayout()
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(CONTROL_GAP)
        tools.addWidget(self.library_filter, 1)
        tools.addWidget(self.view_button)
        selector.addLayout(tools)
        selector.addWidget(self.recording_status)
        selector.addWidget(self.favorite_status)
        browser_layout.addLayout(selector)
        browser_layout.addWidget(self.cards, 1)
        browser_layout.addWidget(self.archive_status)
        self.media_split.addWidget(self.browser)
        self.media_split.addWidget(monitor)
        self.media_split.setSizes([472, 668])
        self.media_split.setChildrenCollapsible(False)
        self.media_split.setHandleWidth(SECTION_GAP)
        self.monitor_panel = monitor
        monitor.setObjectName("libraryMonitor")
        monitor.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.video = QVideoWidget()
        self.video.setMinimumSize(220, 124)
        self.local_view = QStackedWidget()
        self.local_view.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.poster = _Poster()
        self.remote_monitor = _Poster()
        self.cast_video = CastPreview(self)
        self.local_view.addWidget(self.poster)
        self.local_view.addWidget(self.video)
        self.local_view.addWidget(self.remote_monitor)
        self.local_view.addWidget(self.cast_video)
        monitor_layout.addWidget(self.local_view, 1)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setVideoOutput(self.video)
        self.video.videoSink().videoFrameChanged.connect(self._local_video_frame)
        self.selection_label = QLabel("")
        self.selection_label.setMinimumWidth(0)
        self.selection_label.setWordWrap(True)
        monitor_layout.addWidget(self.selection_label)
        self.local_sound = LocalAudioControl(self.player, self.audio, self)
        self._sound_save = QTimer(self)
        self._sound_save.setSingleShot(True)
        self._sound_save.setInterval(250)
        self._sound_save.timeout.connect(self._save_cover_width)
        self.local_sound.preferences_changed.connect(self._sound_save.start)
        self._restore_local_sound()
        self._build_private_preview()
        self.cast_button = QPushButton("投放到 OBS")
        self.cast_button.setObjectName("castButton")
        self.cast_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cast_button.clicked.connect(self.confirm_cast)
        share_controls = QHBoxLayout()
        share_controls.setContentsMargins(0, 0, 0, 0)
        share_controls.setSpacing(CONTROL_GAP)
        self.share_controls = share_controls
        self.gif_button = QPushButton("转换为 GIF…")
        self.gif_button.setToolTip("把所选片段导出为便于分享的 GIF；可设置时间范围和帧率。")
        self.gif_button.clicked.connect(lambda: self.open_export("gif"))
        self.compress_button = QPushButton("压缩视频…")
        self.compress_button.setToolTip("另存为较小的 MP4，支持整局录像；保留原片。")
        self.compress_button.clicked.connect(lambda: self.open_export("video"))
        self.export_menu_button = QToolButton()
        self.export_menu_button.setText("导出")
        self.export_menu_button.setAccessibleName("导出选项")
        self.export_menu_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.export_menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.export_menu = QMenu(self.export_menu_button)
        self.gif_action = self.export_menu.addAction("转换为 GIF…", self.gif_button.click)
        self.compress_action = self.export_menu.addAction("压缩视频…", self.compress_button.click)
        self.export_menu.aboutToShow.connect(lambda: (
            self.gif_action.setEnabled(self.gif_button.isEnabled()),
            self.compress_action.setEnabled(self.compress_button.isEnabled())))
        self.export_menu_button.setMenu(self.export_menu)
        for button in (self.open_button, self.cancel_button, self.gif_button,
                       self.compress_button, self.export_menu_button):
            button.setProperty("toolbarAction", True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        share_controls.addWidget(self.cast_button)
        self.open_button.setText("显示等待页")
        share_controls.addWidget(self.open_button)
        share_controls.addWidget(self.cancel_button)
        share_controls.addStretch()
        share_controls.addWidget(self.gif_button)
        share_controls.addWidget(self.compress_button)
        share_controls.addWidget(self.export_menu_button)
        self.player.positionChanged.connect(self._local_position)
        self.player.durationChanged.connect(self._local_duration)
        self.player.seekableChanged.connect(
            lambda ready: self._local_duration(self.player.duration()) if ready else None)
        self.player.playbackStateChanged.connect(self._local_play_state)
        self.player.mediaStatusChanged.connect(self._local_media_status)
        self.player.errorOccurred.connect(lambda error, text: self.selection_label.setText("本地预览无法播放：" + text))
        self.broadcast = QGroupBox("整局时间轴")
        controls = QVBoxLayout(self.broadcast)
        self._broadcast_layout = controls
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(ROW_GAP)
        self.broadcast.setTitle("")
        self.timeline_card = QWidget()
        self.timeline_card.setObjectName("timelineCard")
        self.timeline_card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        card_layout = QVBoxLayout(self.timeline_card)
        self._timeline_card_layout = card_layout
        pad_x = int(MatchTimelineSlider._PAD_X)
        card_layout.setContentsMargins(max(2, CARD_INSET - pad_x), 12, max(2, CARD_INSET - pad_x), 10)
        card_layout.setSpacing(CONTROL_GAP)
        self.timeline_header = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.timeline_header.setContentsMargins(pad_x, 0, pad_x, 0)
        self.timeline_header.setSpacing(CONTROL_GAP)
        timeline_heading = QLabel("整局时间轴")
        self.timeline_heading = timeline_heading
        timeline_heading.setMinimumWidth(0)
        timeline_heading.setProperty("role", "cardTitle")
        timeline_heading.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.timeline_header.addWidget(timeline_heading)
        range_row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        range_row.setContentsMargins(0, 0, 0, 0)
        range_row.setSpacing(6)
        self.range_row = range_row
        self.in_button = RangeMarkButton("入点")
        self.in_button.setProperty("ioChip", True)
        self.in_button.setProperty("ioRole", "in")
        self.in_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.in_button.setAccessibleName("设置入点")
        self.in_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.in_button.setToolTip("以当前已确认的播放位置设入点；再点清除。键盘 I 可重新设置入点。")
        self.in_button.clicked.connect(lambda: self._current_boundary("in", toggle=True))
        self.out_button = RangeMarkButton("出点")
        self.out_button.setProperty("ioChip", True)
        self.out_button.setProperty("ioRole", "out")
        self.out_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.out_button.setAccessibleName("设置出点")
        self.out_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.out_button.setToolTip("以当前已确认的播放位置设出点；再点清除。键盘 O 可重新设置出点。")
        self.out_button.clicked.connect(lambda: self._current_boundary("out", toggle=True))
        self.clear_range_button = QPushButton("清除")
        self.clear_range_button.setProperty("ioChip", True)
        self.clear_range_button.setObjectName("clearRangeButton")
        self.clear_range_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.clear_range_button.setAccessibleName("清除范围")
        self.clear_range_button.setToolTip("清除已设置的 I／O 入出点范围")
        self.clear_range_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_range_button.clicked.connect(lambda: self._set_range(None, None))
        self.clear_range_button.hide()
        self.range_label = QLabel("")
        self.range_label.setMinimumWidth(0)
        self.range_label.setWordWrap(False)
        self.range_label.hide()
        range_row.addWidget(self.in_button)
        range_row.addWidget(self.out_button)
        range_row.addWidget(self.clear_range_button)
        range_row.addWidget(self.range_label)
        range_row.addSpacing(4)
        range_row.addStretch(1)
        self.reset_zoom_button = QToolButton()
        self.reset_zoom_button.setProperty("transportGhost", True)
        self.reset_zoom_button.setProperty("ghostSize", "28")
        self.reset_zoom_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.reset_zoom_button.setFixedSize(28, 28)
        self.reset_zoom_button.setIconSize(QSize(14, 14))
        self.reset_zoom_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_zoom_button.setIcon(icon("fit"))
        self.reset_zoom_button.setToolTip("还原全局时间轴")
        self.reset_zoom_button.setAccessibleName("还原全局时间轴")
        self.reset_zoom_button.clicked.connect(lambda: self.progress.reset_zoom())
        range_row.addWidget(self.reset_zoom_button)
        self.shortcuts_button = QToolButton()
        self.shortcuts_button.setProperty("transportGhost", True)
        self.shortcuts_button.setProperty("ghostSize", "30")
        self.shortcuts_button.setFixedSize(30, 30)
        self.shortcuts_button.setIconSize(QSize(17, 17))
        self.shortcuts_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.shortcuts_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.shortcuts_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.shortcuts_button.setToolTip("快捷键说明")
        self.shortcuts_button.setAccessibleName("播放器快捷键")
        self.shortcuts_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        shortcuts = QMenu(self.shortcuts_button)
        shortcuts.setObjectName("shortcutsMenu")
        for text in ("空格：播放／暂停", "← / →：后退／前进 5 秒", "↑ / ↓：调整本地音量",
                     "Z / X / C：原速／减速／加速", "I / O：设入点／出点",
                     "双击片段放大；双击空白还原全局", "Shift＋单击：放大该处",
                     "Shift＋拖动：全局框选放大／局部平移", f"{PRIMARY_MODIFIER}＋滚轮：以指针为中心缩放"):
            shortcuts.addAction(text).setEnabled(False)
        self.shortcuts_button.setMenu(shortcuts)
        range_row.addWidget(self.shortcuts_button)
        self.range_container = QWidget()
        self.range_container.setLayout(range_row)
        self.range_container.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.timeline_header.addWidget(self.range_container)
        card_layout.addLayout(self.timeline_header)
        self.broadcast_status = QLabel("尚未投放。浏览回放资料库不会改变直播画面。")
        self.broadcast_status.setMinimumWidth(0)
        self.broadcast_status.setContentsMargins(pad_x, 0, pad_x, 0)
        self.broadcast_status.setWordWrap(True)
        self.broadcast_status.hide()
        card_layout.addWidget(self.broadcast_status)
        self.timeline_note = QLabel("选择对局后显示已保存范围；时间对应为近似值。")
        self.timeline_note.setWordWrap(True)
        self.timeline_note.hide()
        self.progress = MatchTimelineSlider()
        self.progress.clip_clicked.connect(self._select_card)
        self.progress.photo_clicked.connect(self._open_photo)
        self.progress.clip_double_clicked.connect(self._clip_double_clicked)
        self.progress.setAccessibleName("整局时间轴与入出点")
        self.progress.sliderPressed.connect(self._seek_started)
        self.progress.valueChanged.connect(self._scrub_cast)
        self.progress.sliderReleased.connect(self._seek_released)
        self.progress.middle_clicked.connect(self._range_middle_clicked)
        self.progress.view_changed.connect(self._show_axis_heading)
        self.progress.range_drag_started.connect(self._range_drag_started)
        self.progress.range_dragged.connect(self._range_drag_finished)
        card_layout.addWidget(self.progress)
        row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        row.setContentsMargins(pad_x, 2, pad_x, 0)
        row.setSpacing(0)
        self.transport_row = row
        self.transport_cluster = QWidget()
        self.transport_cluster.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        grid = QGridLayout(self.transport_cluster)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(2, 1)
        self._dock_start = QHBoxLayout()
        self._dock_play = QHBoxLayout()
        self._dock_end = QHBoxLayout()
        self._dock_mode = None
        for group in (self._dock_start, self._dock_play, self._dock_end):
            group.setContentsMargins(0, 0, 0, 0)
            group.setSpacing(6)
        self.broadcast_time = QLabel("00:00 / 00:00")
        self.broadcast_time.setObjectName("transportTime")
        self.broadcast_time.setMinimumWidth(90)
        self.broadcast_time.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.broadcast_time.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._dock_start.addWidget(self.broadcast_time)
        for attr, name, label, handler in (
            ("previous_button", "previous", "上一片段", lambda: self._navigate_clip(-1)),
            ("play_button", "play", "播放", self._toggle_play),
            ("next_button", "next", "下一片段", lambda: self._navigate_clip(1)),
        ):
            button = _CirclePlayButton() if attr == "play_button" else QPushButton()
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.clicked.connect(handler)
            if attr == "play_button":
                button.setObjectName("playButton")
                button.setIcon(icon(name))
                button.setIconSize(QSize(18, 18))
                button.setFixedSize(40, 40)
            else:
                button.setProperty("transportGhost", True)
                button.setProperty("ghostSize", "32")
                button.setIcon(icon(name))
                button.setIconSize(QSize(16, 16))
                button.setFixedSize(32, 32)
            setattr(self, attr, button)
            self._dock_play.addWidget(button)
        self.local_sound.button.setProperty("transportGhost", True)
        self.local_sound.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.local_sound.button.setProperty("ghostSize", "30")
        self.local_sound.button.setFixedSize(30, 30)
        self.local_sound.button.setIconSize(QSize(17, 17))
        self.local_sound.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.local_sound.slider.setObjectName("localVolumeSlider")
        self.local_sound.slider.setFixedWidth(86)
        self.speed = QComboBox(self)
        self.speed.hide()
        self.speed_button = TransportPill("0.25×")
        self.speed_button.setObjectName("speedButton")
        self.speed_button.setProperty("transportPill", True)
        self.speed_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.speed_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.speed_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.speed_button.setToolTip("播放速度")
        self.speed_button.setAccessibleName("播放速度")
        self.speed_menu = QMenu(self.speed_button)
        self.speed_actions = {}
        speed_group = QActionGroup(self)
        speed_group.setExclusive(True)
        for value in (.25, .5, .75, 1., 1.5, 2.):
            self.speed.addItem(f"{value:g}×", value)
            action = self.speed_menu.addAction(f"{value:g}×")
            action.setCheckable(True)
            speed_group.addAction(action)
            action.triggered.connect(lambda checked=False, value=value: self._select_speed(value))
            self.speed_actions[value] = action
        self.speed.setCurrentIndex(3)
        self.speed.activated.connect(self._speed_changed)
        self.speed_button.setMenu(self.speed_menu)
        from .ui_surfaces import menu_button
        for button in (self.view_button, self.export_menu_button):
            menu_button(button)
        self._dock_end.addWidget(self.speed_button)
        self.loop = QCheckBox(self)
        self.loop.hide()
        self.loop.clicked.connect(self._loop_changed)
        self.loop_button = TransportPill("循环")
        self.loop_button.setObjectName("loopButton")
        self.loop_button.setProperty("transportPill", True)
        self.loop_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.loop_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.loop_button.setCheckable(True)
        self.loop_button.set_glyph("loop_whole", False)
        self.loop_button.setAccessibleName("循环播放")
        self.loop_button.clicked.connect(self._loop_changed)
        self._dock_end.addWidget(self.loop_button)
        self._fit_transport_dock()
        row.addWidget(self.transport_cluster, 1)
        card_layout.addLayout(row)
        controls.addWidget(self.timeline_card)
        self.range_help = QLabel("I / O 标记当前播放位置；中键先后点进度条也可选范围，点标记可清除。"
                                 "入点可能按视频关键帧调整，以显示的位置为准。")
        self.range_help.setWordWrap(True)
        self.range_help.hide()
        self.broadcast.setToolTip(self.range_help.text())
        self.range_shortcuts = []
        for key, boundary in (("I", "in"), ("O", "out")):
            shortcut = QShortcut(QKeySequence(key), self.broadcast)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.setAutoRepeat(False)
            shortcut.activated.connect(lambda name=boundary: self._current_boundary(name, toggle=False))
            self.range_shortcuts.append(shortcut)
        controls.addLayout(share_controls)
        layout.addWidget(self.broadcast)
        self._key_hold_timer = QTimer(self)
        self._key_hold_timer.setSingleShot(True)
        self._key_hold_timer.setInterval(400)
        self._key_hold_timer.timeout.connect(self._begin_key_repeat)
        self._key_repeat_timer = QTimer(self)
        self._key_repeat_timer.setInterval(150)
        self._key_repeat_timer.timeout.connect(self._repeat_key_seek)
        # The transport handles widgets in the vault. A Python application-wide
        # event filter would also wrap internal Chromium objects on other pages.
        self.installEventFilter(self)
        for child in self.findChildren(QWidget):
            child.installEventFilter(self)
        app = QApplication.instance()
        app.focusChanged.connect(self._watch_focused_control)
        app.applicationStateChanged.connect(self._application_state_changed)
        self._update_controls()
        self._poll = QTimer(self)
        self._poll.setInterval(4000)
        self._poll.timeout.connect(self._refresh_if_changed)
        self._poll.start()
        # QMediaPlayer positionChanged can be much slower than a short I/O
        # interval. Check the actual decoder clock independently of UI refresh.
        self._range_poll = QTimer(self)
        self._range_poll.setInterval(20)
        self._range_poll.timeout.connect(self._enforce_local_range)
        self._range_poll.start()
        self._responsive_narrow = None
        self._responsive_tier = None
        self._theme_binding = watch_theme(self, self._apply_theme)
        self._responsive_layout()
        QTimer.singleShot(0, self._responsive_layout)
        QTimer.singleShot(0, self.refresh_library)

    def showEvent(self, event):
        super().showEvent(event)
        if hasattr(self, "_responsive_tier"):
            self._responsive_layout()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_responsive_tier"):
            self._responsive_layout()

    def _responsive_layout(self, width=None):
        width = self.width() if width is None else int(width)
        tier = "compact" if width < 700 else ("narrow" if width < 1000 else "wide")
        prev_tier = self._responsive_tier
        if tier == prev_tier:
            return
        self._responsive_tier = tier
        narrow = tier != "wide"
        compact = tier == "compact"
        self._responsive_narrow = narrow
        pad_x = int(MatchTimelineSlider._PAD_X)
        self._broadcast_layout.setSpacing(CONTROL_GAP if compact else ROW_GAP)
        if compact:
            self._main_layout.setContentsMargins(14, 10, 14, 0)
            self._main_layout.setSpacing(ROW_GAP)
            self._browser_layout.setContentsMargins(8, 12, 8, 10)
            self._browser_layout.setSpacing(CONTROL_GAP)
            self._monitor_layout.setContentsMargins(14, 12, 14, 12)
            self._monitor_layout.setSpacing(CONTROL_GAP)
            self._timeline_card_layout.setContentsMargins(max(2, 14 - pad_x), 11, max(2, 14 - pad_x), 9)
            self._timeline_card_layout.setSpacing(CONTROL_GAP)
            self.timeline_header.setSpacing(CONTROL_GAP)
            self.transport_row.setContentsMargins(pad_x, 2, pad_x, 0)
            self.cards.setMinimumWidth(180)
            self.browser.setMinimumWidth(220)
            self.media_split.setHandleWidth(14)
            self.media_split.setSizes([248, 320])
            self.local_sound.slider.setFixedWidth(56)
            self.broadcast_time.setMinimumWidth(80)
        elif narrow:
            self._main_layout.setContentsMargins(SECTION_GAP, ROW_GAP, SECTION_GAP, 0)
            self._main_layout.setSpacing(ROW_GAP)
            self._browser_layout.setContentsMargins(max(6, 18 - _ReplayCard._PAD_X), 16,
                                                    max(6, 18 - _ReplayCard._PAD_X), 12)
            self._browser_layout.setSpacing(ROW_GAP)
            self._monitor_layout.setContentsMargins(18, 14, 18, 14)
            self._monitor_layout.setSpacing(CONTROL_GAP)
            self._timeline_card_layout.setContentsMargins(max(4, 18 - pad_x), 12,
                                                          max(4, 18 - pad_x), 10)
            self._timeline_card_layout.setSpacing(CONTROL_GAP)
            self.timeline_header.setSpacing(CONTROL_GAP)
            self.transport_row.setContentsMargins(pad_x, 3, pad_x, 0)
            self.cards.setMinimumWidth(200)
            self.browser.setMinimumWidth(236)
            self.media_split.setHandleWidth(SECTION_GAP)
            self.media_split.setSizes([350, 420])
            self.local_sound.slider.setFixedWidth(68)
            self.broadcast_time.setMinimumWidth(86)
        else:
            self._main_layout.setContentsMargins(SECTION_GAP, ROW_GAP, SECTION_GAP, 0)
            self._main_layout.setSpacing(SECTION_GAP)
            self._browser_layout.setContentsMargins(max(6, 18 - _ReplayCard._PAD_X), 16,
                                                    max(6, 18 - _ReplayCard._PAD_X), 12)
            self._browser_layout.setSpacing(ROW_GAP)
            self._monitor_layout.setContentsMargins(18, 14, 18, 14)
            self._monitor_layout.setSpacing(CONTROL_GAP)
            self._timeline_card_layout.setContentsMargins(max(4, 18 - pad_x), 12,
                                                          max(4, 18 - pad_x), 10)
            self._timeline_card_layout.setSpacing(CONTROL_GAP)
            self.timeline_header.setSpacing(CONTROL_GAP)
            self.transport_row.setContentsMargins(pad_x, 4, pad_x, 0)
            self.cards.setMinimumWidth(200)
            self.browser.setMinimumWidth(236)
            self.media_split.setHandleWidth(SECTION_GAP)
            self.media_split.setSizes([472, 668])
            self.local_sound.slider.setFixedWidth(86)
            self.broadcast_time.setMinimumWidth(90)
        self.media_split.setOrientation(Qt.Orientation.Horizontal)
        self.timeline_header.setDirection(QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight)
        self.range_container.setSizePolicy(
            QSizePolicy.Policy.Expanding if narrow else QSizePolicy.Policy.Maximum,
            QSizePolicy.Policy.Fixed,
        )
        self._fit_transport_dock()
        self.cancel_button.setText("取消准备" if self._review_preparing else "结束投放")
        self.gif_button.setText("转换为 GIF…")
        self.gif_button.setVisible(not narrow)
        self.compress_button.setVisible(not narrow)
        self.export_menu_button.setVisible(narrow)
        self.cast_button.setText("投放到 OBS")
        self.browser.setMinimumHeight(210 if compact else (224 if narrow else 240))
        self.monitor_panel.setMinimumHeight(180 if compact else 190)
        self.updateGeometry()
        tier_changed = prev_tier is not None and tier != prev_tier
        self._layout_covers(reveal_selected=tier_changed)
        if tier_changed:
            self._reveal_selected_on_layout = True
            QTimer.singleShot(0, self._finish_layout_reveal)

    def _fit_transport_dock(self):
        """Keep play centred; move audio across the row before spending a second row."""
        grid = self.transport_cluster.layout()
        spacing = self._dock_end.spacing()
        clock = max(self.broadcast_time.minimumWidth(), self.broadcast_time.sizeHint().width())
        modes = self.speed_button.sizeHint().width() + spacing + self.loop_button.sizeHint().width()
        audio = 0 if self.local_sound.isHidden() else self.local_sound.sizeHint().width() + spacing
        side = (self.transport_cluster.width() - self._dock_play.sizeHint().width()) / 2 - grid.horizontalSpacing()
        if max(clock, modes + audio) <= side:
            mode = "wide"
        elif max(clock + audio, modes) <= side:
            mode = "balanced"
        else:
            mode = "wrapped"
        if self._dock_mode == mode:
            return
        if self._dock_mode is not None:
            for group in (self._dock_start, self._dock_play, self._dock_end):
                grid.removeItem(group)
            previous = self._dock_end if self._dock_mode == "wide" else self._dock_start
            previous.removeWidget(self.local_sound)
        self._dock_mode = mode
        if mode == "wide":
            self._dock_end.insertWidget(0, self.local_sound)
        else:
            self._dock_start.addWidget(self.local_sound)
        tools_row = 1 if mode == "wrapped" else 0
        grid.addLayout(self._dock_start, tools_row, 0, Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter)
        grid.addLayout(self._dock_end, tools_row, 2, Qt.AlignmentFlag.AlignTrailing | Qt.AlignmentFlag.AlignVCenter)
        if mode == "wrapped":
            grid.addLayout(self._dock_play, 0, 0, 1, 3, Qt.AlignmentFlag.AlignCenter)
        else:
            grid.addLayout(self._dock_play, 0, 1, Qt.AlignmentFlag.AlignCenter)

    def _play_icon_color(self):
        c = theme_colors()
        if not self.play_button.isEnabled():
            return c["disabled"]
        return c["primary_ink"]

    def _apply_theme(self):
        if self._closed:
            return
        from .ui_surfaces import menu_styles, surface_tokens
        c = theme_colors()
        t = surface_tokens(c)
        dark = QColor(c["window"]).lightness() < 128
        card_border = t["card_border"]
        input_border = t["input_border"]
        ghost_hover = _rgba(c["text"], 0.09)
        ghost_pressed = _rgba(c["text"], 0.15)
        play_ink = c["primary_ink"]
        io_in_bg = _rgba(c["accent"], 0.16) if dark else _rgba(c["accent_fill"], 0.50)
        io_in_hover = _rgba(c["accent"], 0.24) if dark else _rgba(c["accent_fill"], 0.68)
        io_in_border = _rgba(c["accent"], 0.30) if dark else _rgba(c["accent"], 0.26)
        io_out_bg = _rgba(c["warning"], 0.17) if dark else "#faeac9"
        io_out_hover = _rgba(c["warning"], 0.25) if dark else "#f5deb0"
        io_out_border = _rgba(c["warning"], 0.32) if dark else _rgba(c["warning"], 0.28)
        self.setStyleSheet(f"""
            #replayLibrary {{ background: {c['window']}; color: {c['text']}; }}
            #replayLibrary QLabel, #replayLibrary QCheckBox, #replayLibrary QGroupBox {{ color: {c['text']}; }}
            #replayLibrary QGroupBox {{ background: transparent; border: none; border-radius: 0;
                margin: 0; padding: 0; font-weight: 600; }}
            #replayLibrary QGroupBox::title {{ color: transparent; font-size: 1px; }}
            #replayLibrary QSplitter::handle {{ background: transparent; }}
            #clipBrowser, #libraryMonitor, #timelineCard {{
                background: {c['surface']}; border: 1px solid {card_border}; border-radius: {CARD_RADIUS}px; }}
            #clipBrowser QLabel#clipSectionTitle {{ color: {c['text']}; font-size: 14px; font-weight: 600; }}
            #clipBrowser QLabel#clipSectionCount {{ color: {c['muted']}; font-size: 12px; }}
            #clipBrowser QWidget#clipSectionRule {{ background: {c['border']}; }}
            #replayLibrary QGroupBox[liveControl="true"] #timelineCard {{ border: 1px solid {c['accent_border']}; }}
            #replayLibrary QListWidget {{ background: transparent; border: none; outline: none; color: {c['text']}; }}
            #replayLibrary QListWidget::item,
            #replayLibrary QListWidget::item:hover,
            #replayLibrary QListWidget::item:selected,
            #replayLibrary QListWidget::item:selected:active,
            #replayLibrary QListWidget::item:selected:!active {{
                padding: 0; margin: 0; background: transparent; border: none; outline: none; }}
            #replayLibrary QScrollBar:vertical {{ width: 6px; background: transparent; margin: 2px 0; }}
            #replayLibrary QScrollBar::handle:vertical {{ background: {c['border']}; border-radius: 3px; min-height: 28px; }}
            #replayLibrary QScrollBar::add-line:vertical, #replayLibrary QScrollBar::sub-line:vertical {{ height: 0; }}
            #replayLibrary QToolButton, #replayLibrary QPushButton {{ color: {c['text']};
                background: {c['raised']}; border: 1px solid {input_border};
                border-radius: {CONTROL_RADIUS}px; padding: 7px 14px; min-height: 20px; }}
            #replayLibrary QPushButton:hover, #replayLibrary QToolButton:hover {{
                background: {c['hover']}; border-color: {c['border']}; }}
            #replayLibrary QPushButton:focus, #replayLibrary QToolButton:focus {{
                border: 2px solid {c['accent']}; padding: 6px 13px; }}
            #replayLibrary QPushButton:disabled, #replayLibrary QToolButton:disabled {{
                background: {c['raised']}; color: {c['disabled']}; font-weight: 400; border-color: transparent; }}
            #replayLibrary QToolButton::menu-indicator {{ image: none; width: 0px; }}
            #replayLibrary QLabel#transportTime {{ color: {c['text']}; font-size: 13px; font-weight: 600; padding: 0 2px; }}
            #replayLibrary QPushButton#playButton,
            #replayLibrary QPushButton#playButton:hover,
            #replayLibrary QPushButton#playButton:pressed,
            #replayLibrary QPushButton#playButton:focus,
            #replayLibrary QPushButton#playButton:disabled {{
                background: transparent; color: {play_ink};
                border: none; border-radius: 20px; margin: 0px; padding: 0px;
                min-width: 40px; max-width: 40px; min-height: 40px; max-height: 40px; }}
            #replayLibrary QPushButton[transportGhost="true"],
            #replayLibrary QToolButton[transportGhost="true"] {{
                background: transparent; color: {c['text']}; border: 1px solid transparent;
                border-radius: 16px; padding: 0; min-height: 0; }}
            #replayLibrary QPushButton[transportGhost="true"][ghostSize="32"] {{
                min-width: 30px; max-width: 30px; min-height: 30px; max-height: 30px; border-radius: 16px; }}
            #replayLibrary QPushButton[transportGhost="true"][ghostSize="30"],
            #replayLibrary QToolButton[transportGhost="true"][ghostSize="30"] {{
                min-width: 28px; max-width: 28px; min-height: 28px; max-height: 28px; border-radius: 15px; }}
            #replayLibrary QToolButton[transportGhost="true"][ghostSize="28"] {{
                min-width: 26px; max-width: 26px; min-height: 26px; max-height: 26px; border-radius: 14px; }}
            #replayLibrary QPushButton[transportGhost="true"]:hover,
            #replayLibrary QToolButton[transportGhost="true"]:hover {{
                background: {ghost_hover}; color: {c['text']}; border-color: transparent; }}
            #replayLibrary QPushButton[transportGhost="true"]:pressed,
            #replayLibrary QToolButton[transportGhost="true"]:pressed {{
                background: {ghost_pressed}; border-color: transparent; }}
            #replayLibrary QToolButton[transportGhost="true"]:checked {{ background: transparent; }}
            #replayLibrary QToolButton[transportGhost="true"]:checked:hover {{ background: {ghost_hover}; }}
            #replayLibrary QPushButton[transportGhost="true"]:focus,
            #replayLibrary QToolButton[transportGhost="true"]:focus {{
                border: 1px solid {c['accent']}; padding: 0; }}
            #replayLibrary QPushButton[transportGhost="true"]:disabled,
            #replayLibrary QToolButton[transportGhost="true"]:disabled {{
                background: transparent; color: {c['disabled']}; border-color: transparent; }}
            #replayLibrary QToolButton[transportPill="true"] {{
                background: {c['raised']}; color: {c['text']};
                border: 1px solid {input_border}; border-radius: 12px;
                padding: 0; min-height: 0; font-size: 12px; font-weight: 600; }}
            #replayLibrary QToolButton[transportPill="true"]:hover {{
                background: {c['hover']}; border-color: {c['border']}; }}
            #replayLibrary QToolButton#speedButton[transportActive="true"],
            #replayLibrary QToolButton#loopButton[transportActive="true"] {{
                background: {c['accent_soft']}; color: {c['accent_text']};
                border: 1px solid {c['accent_border']}; }}
            #replayLibrary QToolButton#speedButton[transportActive="true"]:hover,
            #replayLibrary QToolButton#loopButton[transportActive="true"]:hover {{
                background: {c['accent_soft']}; border-color: {c['accent']}; }}
            #replayLibrary QToolButton[transportPill="true"]:focus,
            #replayLibrary QToolButton#speedButton:focus {{
                border: 2px solid {c['accent']}; padding: 0; }}
            #replayLibrary QToolButton[transportPill="true"]:disabled {{
                background: {c['raised']}; color: {c['disabled']}; border-color: transparent; }}
            #replayLibrary QPushButton[ioChip="true"] {{
                background: transparent; color: {c['muted']};
                border: 1px solid {input_border}; border-radius: 10px;
                padding: 0; min-height: 0; font-size: 12px; font-weight: 500; }}
            #replayLibrary QPushButton#clearRangeButton {{ padding: 0 9px; min-height: 28px; }}
            #replayLibrary QPushButton[ioChip="true"]:hover {{
                background: {ghost_hover}; color: {c['text']}; border-color: {c['border']}; }}
            #replayLibrary QPushButton[ioChip="true"][ioRole="in"][ioActive="true"] {{
                background: {io_in_bg}; color: {c['accent']};
                border: 1px solid {io_in_border}; padding: 0; font-weight: 600; }}
            #replayLibrary QPushButton[ioChip="true"][ioRole="in"][ioActive="true"]:hover {{
                background: {io_in_hover}; color: {c['accent']}; border-color: {io_in_border}; }}
            #replayLibrary QPushButton[ioChip="true"][ioRole="out"][ioActive="true"] {{
                background: {io_out_bg}; color: {c['warning']};
                border: 1px solid {io_out_border}; padding: 0; font-weight: 600; }}
            #replayLibrary QPushButton[ioChip="true"][ioRole="out"][ioActive="true"]:hover {{
                background: {io_out_hover}; color: {c['warning']}; border-color: {io_out_border}; }}
            #replayLibrary QPushButton[ioChip="true"]:focus {{
                border: 2px solid {c['accent']}; padding: 3px 9px; }}
            #replayLibrary QPushButton[ioChip="true"][ioRole="in"][ioActive="true"]:focus {{
                border: 2px solid {c['accent']}; padding: 0; }}
            #replayLibrary QPushButton[ioChip="true"][ioRole="out"][ioActive="true"]:focus {{
                border: 2px solid {c['warning']}; padding: 0; }}
            #replayLibrary QPushButton[ioChip="true"]:disabled,
            #replayLibrary QPushButton[ioChip="true"][ioRole="in"][ioActive="true"]:disabled,
            #replayLibrary QPushButton[ioChip="true"][ioRole="out"][ioActive="true"]:disabled {{
                background: transparent; color: {c['disabled']}; border-color: transparent; }}
            #replayLibrary QComboBox {{ background: {c['raised']}; color: {c['text']};
                padding: 7px 32px 7px 11px; min-height: 20px;
                border: 1px solid {input_border}; border-radius: {CONTROL_RADIUS}px; }}
            #replayLibrary QComboBox:hover {{ border-color: {c['border']}; }}
            #replayLibrary QComboBox:focus {{ border: 2px solid {c['accent']}; padding: 6px 31px 6px 10px; }}
            #replayLibrary QComboBox:disabled {{ color: {c['disabled']}; border-color: transparent; }}
            #replayLibrary QComboBox QAbstractItemView {{ background: {c['surface']}; color: {c['text']}; }}
            #replayLibrary QComboBox::drop-down {{ border: none; width: 28px; }}
            #replayLibrary QComboBox::down-arrow {{ image: url("{chevron_path()}"); width: 16px; height: 16px; }}
            #replayLibrary QPushButton#castButton {{
                font-weight: 650; border-radius: 18px; min-height: 20px; }}
            #replayLibrary QPushButton#castButton:disabled {{ font-weight: 400; }}
            #replayLibrary QPushButton[toolbarAction="true"],
            #replayLibrary QToolButton[toolbarAction="true"] {{
                border-radius: 18px; padding: 7px 16px; min-height: 20px; }}
            #replayLibrary QPushButton[toolbarAction="true"]:focus,
            #replayLibrary QToolButton[toolbarAction="true"]:focus {{
                border: 2px solid {c['accent']}; padding: 6px 15px; }}
            #replayLibrary QWidget#viewMenuControls {{ background: transparent; border: none; }}
        """ + primary_button_styles("#replayLibrary QPushButton#castButton", c, padding=(7, 20)) + slider_styles(
            "#replayLibrary",
            ("QSlider#coverScaleSlider", "QSlider#localVolumeSlider"),
            colors=c,
        ) + menu_styles('#replayLibrary') + f"""
            #replayLibrary QMenu#shortcutsMenu::item:disabled {{ color: {c['text']}; padding: 7px 16px; }}
        """)
        self.refresh_button.setStyleSheet(f"""
            QToolButton#refreshMatches {{ background: {c['surface']}; border: 1px solid {input_border};
                border-radius: {CONTROL_RADIUS}px; padding: 0; }}
            QToolButton#refreshMatches:hover {{ background: {c['hover']}; border-color: {c['muted']}; }}
            QToolButton#refreshMatches:pressed {{ background: {c['raised']}; }}
            QToolButton#refreshMatches:focus {{ border: 2px solid {c['nav_focus']}; }}
        """)
        self.refresh_button.setIcon(icon("refresh", color=c["muted"], disabled_color=c["disabled"]))
        self.analyze_button.apply_theme(c)
        self.archive_status.setStyleSheet("color:" + c["muted"] + "; font-size:13px;")
        for label in (self.recording_status, self.monitor_caption, self.range_help):
            label.setStyleSheet("color:" + c["muted"] + "; font-size:12.5px;")
        self.selection_label.setStyleSheet("color:" + c["text"] + "; font-size:13px; font-weight:500;")
        self.timeline_heading.setStyleSheet("color:" + c["text"] + "; font-size:13px; font-weight:600;")
        self.broadcast_status.setStyleSheet("color:" + c["muted"] + "; font-size:12px;")
        self.range_label.setStyleSheet("color:" + c["muted"] + "; font-size:12px; font-weight:500;")
        self.cover_scale_title.setStyleSheet("color:" + c["text"] + "; font-size:13px;")
        self.cover_scale_label.setStyleSheet("color:" + c["muted"] + "; font-size:12px;")
        fav_index = self.library_filter.findData("favorites")
        if fav_index >= 0:
            self.library_filter.setItemIcon(
                fav_index,
                icon("heart_filled", color=c["pink"], size=16,
                     selected_color=c["on_accent"], disabled_color=c["disabled"]),
            )
        self.preview_window.setStyleSheet("QDialog { background:" + c["window"] +
                                        "; } QLabel, QCheckBox { color:" + c["text"] + "; }")
        for button, name in ((self.reset_zoom_button, "fit"), (self.shortcuts_button, "keyboard"),
                             (self.previous_button, "previous"),
                             (self.next_button, "next")):
            button.setIcon(icon(name, color=c["text"], disabled_color=c["disabled"]))
        self.play_button.setFixedSize(40, 40)
        self.play_button.setIcon(icon(self.play_button.property("replayIconName") or "play",
                                      color=self._play_icon_color()))
        self.play_button.update()
        self.speed_button.set_glyph("speed", bool(self.speed_button.property("transportActive")))
        self.loop_button.set_glyph(self.loop_button.property("replayIconName") or "loop_whole",
                                   self.loop_button.isChecked())
        self._update_controls()
        self.progress.update()
        self.poster.update()
        self.remote_monitor.update()

    @property
    def preview_clip_id(self):
        return self._preview_entry.clip_id if self._preview_entry else ""

    @property
    def private_preview_clip_id(self):
        return self._private_entry.clip_id if self._private_entry else ""

    def set_private_preview_gate(self, callback):
        self._private_preview_gate = callback

    @property
    def controlling_live(self):
        return bool(self._viewing_broadcast and self.review.get("active") and self.review.get("clip_id")
                    and not self.review.get("waiting"))

    @property
    def showing_broadcast(self):
        return bool(self.connected and (self._monitor_kind or self.review.get("active")
                                       or self._review_preparing or self._runtime_mode == "replay"))

    @property
    def _viewing_broadcast(self):
        return self.showing_broadcast and self.monitor_mode.currentData() != "browse"

    @property
    def automatic_broadcast(self):
        return self._monitor_kind == "auto" or (self.connected and self._runtime_mode == "replay"
                                               and not self.review.get("active") and not self._review_preparing)

    def _build_private_preview(self):
        from .ui_surfaces import menu_styles
        from .ui_theme import CARD_INSET, CONTROL_GAP
        self.preview_window = _PreviewWindow(self)
        self.preview_window.setWindowTitle("私密预览 · 不改变投放")
        self.preview_window.setMinimumSize(360, 260)
        self.preview_window.resize(560, 390)
        outer = QVBoxLayout(self.preview_window)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        shell = QWidget(self.preview_window)
        shell.setObjectName("privatePreviewRoot")
        shell.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        outer.addWidget(shell)
        layout = QVBoxLayout(shell)
        layout.setContentsMargins(CARD_INSET, CARD_INSET, CARD_INSET, CARD_INSET)
        layout.setSpacing(CONTROL_GAP)
        self.private_view = QStackedWidget()
        self.private_poster = _Poster()
        self.private_video = QVideoWidget()
        self.private_video.setMinimumSize(240, 120)
        self.private_view.addWidget(self.private_poster)
        self.private_view.addWidget(self.private_video)
        layout.addWidget(self.private_view, 1)
        self.private_player = QMediaPlayer(self)
        self.private_audio = QAudioOutput(self)
        self.private_player.setVideoOutput(self.private_video)
        self.private_video.videoSink().videoFrameChanged.connect(
            lambda frame: self.private_view.setCurrentWidget(self.private_video) if frame.isValid() else None)
        self.private_slider = QSlider(Qt.Orientation.Horizontal)
        self.private_slider.setObjectName("privateProgressSlider")
        self.private_slider.setAccessibleName("私密预览进度")
        self.private_slider.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.private_slider.setFixedHeight(26)
        self.private_slider.setSingleStep(5000)
        self.private_slider.setPageStep(5000)
        self.private_slider.actionTriggered.connect(self._private_slider_action)
        self.private_slider.sliderReleased.connect(lambda: self.private_player.setPosition(self.private_slider.value()))
        layout.addWidget(self.private_slider)
        transport = QHBoxLayout()
        transport.setContentsMargins(0, 0, 0, 0)
        transport.setSpacing(12)
        transport.addStretch(1)
        self.private_time = QLabel("00:00 / 00:00")
        self.private_time.setObjectName("privateTime")
        self.private_time.setAccessibleName("私密预览时间")
        self.private_time.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        transport.addWidget(self.private_time)
        self.private_play_button = _CirclePlayButton(size=36)
        self.private_play_button.setObjectName("privatePlayButton")
        self.private_play_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.private_play_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.private_play_button.setAutoDefault(False)
        self.private_play_button.setDefault(False)
        self.private_play_button.setIconSize(QSize(16, 16))
        self.private_play_button.clicked.connect(self._toggle_private_play)
        transport.addWidget(self.private_play_button)
        self.private_sound = LocalAudioControl(self.private_player, self.private_audio, shell)
        self.private_sound.setToolTip("默认静音；开启后在本机播放。OBS 若采集系统声音，也可能录入这一路。")
        self.private_sound.button.setProperty("transportGhost", True)
        self.private_sound.button.setFixedSize(30, 30)
        self.private_sound.button.setIconSize(QSize(17, 17))
        self.private_sound.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.private_sound.button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.private_sound.slider.setObjectName("privateVolumeSlider")
        self.private_sound.slider.setFixedWidth(88)
        self.private_sound.slider.setFixedHeight(26)
        transport.addWidget(self.private_sound)
        transport.addStretch(1)
        layout.addLayout(transport)
        QWidget.setTabOrder(self.private_slider, self.private_play_button)
        QWidget.setTabOrder(self.private_play_button, self.private_sound.button)
        QWidget.setTabOrder(self.private_sound.button, self.private_sound.slider)

        def _sync_private_play(state=None):
            if state is None:
                state = self.private_player.playbackState()
            playing = state == QMediaPlayer.PlaybackState.PlayingState
            c = theme_colors()
            ink = c["disabled"] if not self.private_play_button.isEnabled() else c["primary_ink"]
            name = "pause" if playing else "play"
            label = "暂停预览" if playing else "播放预览"
            self.private_play_button.setProperty("replayIconName", name)
            self.private_play_button.setIcon(icon(name, color=ink, disabled_color=c["disabled"]))
            self.private_play_button.setToolTip(label)
            self.private_play_button.setAccessibleName(label)

        def _apply_private_theme():
            c = theme_colors()
            ghost_hover = _rgba(c["text"], 0.09)
            ghost_pressed = _rgba(c["text"], 0.15)
            shell.setStyleSheet(f"""
                #privatePreviewRoot {{ background: {c['window']}; color: {c['text']}; }}
                #privatePreviewRoot QLabel#privateTime {{ color: {c['text']}; font-size: 13px;
                    font-weight: 600; min-width: 92px; padding: 0 2px; }}
                #privatePreviewRoot QPushButton#privatePlayButton,
                #privatePreviewRoot QPushButton#privatePlayButton:hover,
                #privatePreviewRoot QPushButton#privatePlayButton:pressed,
                #privatePreviewRoot QPushButton#privatePlayButton:focus,
                #privatePreviewRoot QPushButton#privatePlayButton:disabled {{
                    background: transparent; border: none; padding: 0; margin: 0;
                    min-width: 36px; max-width: 36px; min-height: 36px; max-height: 36px; }}
                #privatePreviewRoot QToolButton[transportGhost="true"] {{ background: transparent; color: {c['text']};
                    border: 2px solid transparent; border-radius: 15px; padding: 0; }}
                #privatePreviewRoot QToolButton[transportGhost="true"]:hover {{ background: {ghost_hover}; color: {c['text']}; }}
                #privatePreviewRoot QToolButton[transportGhost="true"]:pressed {{ background: {ghost_pressed}; }}
                #privatePreviewRoot QToolButton[transportGhost="true"]:checked {{ background: transparent; }}
                #privatePreviewRoot QToolButton[transportGhost="true"]:checked:hover {{ background: {ghost_hover}; }}
                #privatePreviewRoot QToolButton[transportGhost="true"]:focus {{ border-color: {c['accent']}; border-radius: 15px; }}
                #privatePreviewRoot QToolButton[transportGhost="true"]:disabled {{ background: transparent; color: {c['disabled']}; }}
            """ + slider_styles(
                "#privatePreviewRoot",
                ("QSlider#privateProgressSlider", "QSlider#privateVolumeSlider"),
                colors=c,
            ) + menu_styles("#privatePreviewRoot"))
            _sync_private_play()
            self.private_play_button.update()
            self.private_poster.update()

        self.preview_window._private_theme = watch_theme(shell, _apply_private_theme)
        self.private_player.positionChanged.connect(self._private_position)
        self.private_player.durationChanged.connect(self._private_duration)
        self.private_player.seekableChanged.connect(
            lambda seekable: self._private_duration(self.private_player.duration()) if seekable else None)
        self.private_player.mediaStatusChanged.connect(
            lambda status: self._private_duration(self.private_player.duration())
            if status in {QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia} else None)
        self.private_player.playbackStateChanged.connect(_sync_private_play)

    def _toggle_private_play(self):
        if self.private_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.private_player.pause()
        elif self._private_entry:
            self.private_player.play()

    def _private_position(self, position):
        if not self.private_slider.isSliderDown():
            self.private_slider.setValue(position)
        self.private_time.setText(f"{_time(position)} / {_time(self.private_player.duration())}")

    def _private_duration(self, duration):
        self.private_slider.setRange(0, max(0, duration))
        if duration > 0 and self._private_seek_pending is not None:
            source, offset = self._private_seek_pending
            ready = self.private_player.mediaStatus() in {
                QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia,
                QMediaPlayer.MediaStatus.BufferingMedia}
            if ready and source == self.private_player.source() and self.private_player.isSeekable():
                self._private_seek_pending = None
                self.private_player.setPosition(min(offset, duration - 1))

    def _private_slider_action(self, _action):
        if self.private_slider.isSliderDown() or self._private_entry is None:
            return
        entry_id, source = self._private_entry.clip_id, self.private_player.source()
        target = self.private_slider.sliderPosition()
        # Qt emits actionTriggered before propagating the new slider value.
        # Only user actions enter here; decoded position updates cannot seek back.
        def apply_position():
            if (not self._closed and not self.private_slider.isSliderDown() and self._private_entry is not None
                    and self._private_entry.clip_id == entry_id and self.private_player.source() == source):
                self.private_player.setPosition(target)
        QTimer.singleShot(0, apply_position)

    def _open_private_preview(self, entry, *, window_parent=None, offset_ms=0):
        if self._trash_reserved(entry):
            self._message(f"这段录像正在移至{TRASH}，暂时不能预览。")
            return False
        if self._private_preview_gate is not None and self._private_preview_gate(entry.clip_id) is False:
            self._message("正在整理缓存，请稍后打开私密预览。")
            return False
        parent = window_parent if window_parent is not None else self
        if self.preview_window.parentWidget() is not parent:
            self.preview_window.setParent(parent, self.preview_window.windowFlags())
        self.private_player.stop()
        self._private_entry = entry
        source = QUrl.fromLocalFile(str(entry.path))
        self._private_seek_pending = (source, offset_ms) if offset_ms else None
        self.private_player.setSource(source)
        self.private_poster.set_cover(entry.thumbnail_path)
        self.private_view.setCurrentWidget(self.private_poster)
        self.private_slider.setRange(0, entry.duration_ms)
        self.private_preview_changed.emit(entry.clip_id)
        self.preview_window.setWindowTitle("私密预览 · " + entry.title)
        self.preview_window.show()
        self.preview_window.raise_()
        self.preview_window.activateWindow()
        self.private_player.play()
        if self._private_seek_pending:
            self._private_duration(self.private_player.duration())
        return True

    def close_storage_preview(self, dialog):
        if self.preview_window.parentWidget() is dialog:
            self._close_private_preview()
            self.preview_window.hide()
            self.preview_window.setParent(self, self.preview_window.windowFlags())

    def _close_private_preview(self):
        self._private_seek_pending = None
        self.private_player.stop()
        self.private_player.setSource(QUrl())
        self._private_entry = None
        self.private_preview_changed.emit("")

    def _monitor_mode_changed(self):
        self.cast_video.clear()
        if self.monitor_mode.currentData() != "browse":
            self._preferred_monitor_mode = self.monitor_mode.currentData()
            self._save_cover_width()
        self._set_obs_frames(self.isVisible() and self._viewing_broadcast and self.monitor_mode.currentData() == "obs")
        if not self._viewing_broadcast:
            self._display_local_preview()
        else:
            self.player.pause()
            self.remote_monitor.set_frame(None, "等待投放监控画面…")
            self.local_view.setCurrentWidget(self.remote_monitor)
            self.monitor_caption.setText("投放监控")
        self._update_axis()
        self._update_controls()

    def follow_broadcast(self):
        """Explicitly return to the monitored output while keeping the independent local cursor."""
        if not self.showing_broadcast:
            return False
        self.monitor_mode.setCurrentIndex(self.monitor_mode.findData(self._preferred_monitor_mode))
        return True

    def _set_obs_frames(self, needed):
        if needed != self.needs_obs_frames:
            self.needs_obs_frames = needed
            self.monitor_request_changed.emit()

    def hideEvent(self, event):
        self._seek_context = None
        self._stop_key_seek()
        self.progress.setSliderDown(False)
        if (not self._viewing_broadcast and not self._browse_gap and self._local_seek_pending is None
                and self._preview_entry and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState):
            self._remember_review_position(self.timeline.global_position(self._preview_entry, self.player.position()))
        handoff = getattr(self, "_review_handoff", None)
        if not self._handoff_audio_tail and not (handoff and handoff.defer_audible_hide()):
            self.player.pause()
        self.cast_video.clear()
        self._set_obs_frames(False)
        super().hideEvent(event)

    @staticmethod
    def broadcast_preview(snapshot):
        """Read the actual cast source/clock or a fresh output frame from one runtime tick."""
        if not snapshot.get("connected"):
            return None
        review = snapshot.get("review") or {}
        if not review.get("active") and snapshot.get("mode") != "replay" and not snapshot.get("monitor_kind"):
            return None
        media = snapshot.get("cast_preview")
        monitor_id = snapshot.get("monitor_clip_id") or ""
        clip_id = (review.get("clip_id") if review.get("active") else (media or {}).get("clip_id") or monitor_id) or ""
        frame = snapshot.get("monitor_frame")
        message = snapshot.get("monitor_message") or "等待投放监控画面…"
        if snapshot.get("native_transition"):
            media, frame = None, None
            message = "OBS 转场中…"
        if media and media.get("clip_id") != clip_id:
            media = None
        if monitor_id != clip_id:
            frame, message = None, "正在等待新片段的投放画面…"
        at = snapshot.get("monitor_frame_at")
        if frame is not None and (not isinstance(at, (int, float)) or time.monotonic() - at > 1.5):
            frame, message = None, "监控画面已过期，等待 OBS 更新…"
        return {"clip_id": clip_id, "media": media, "frame": frame, "message": message}

    def _receive_monitor(self, snapshot):
        self._monitor_kind = str(snapshot.get("monitor_kind") or "")
        self.monitor_mode.setVisible(self.showing_broadcast)
        if self._viewing_broadcast:
            self.player.pause()
            preview = self.broadcast_preview(snapshot) or {}
            media = preview.get("media")
            if (not self._closed and self.isVisible() and media and self.monitor_mode.currentData() == "local"
                    and self.cast_video.follow(media)):
                self._set_obs_frames(False)
                self.local_view.setCurrentWidget(self.cast_video)
                self.monitor_caption.setText("投放预览 · 本地静音")
                return
            if not media or self.monitor_mode.currentData() == "obs":
                self.cast_video.clear()
            self._set_obs_frames(self.isVisible() and not self._closed)
            self.local_view.setCurrentWidget(self.remote_monitor)
            try:
                self.remote_monitor.set_frame(preview.get("frame"), preview.get("message"))
            except (AttributeError, ValueError, TypeError):
                self.remote_monitor.set_frame(None, "投放监控画面暂不可用")
            label = ("OBS 自动回放监控 · 低帧率预览" if self.automatic_broadcast
                     else "OBS 监控 · 低帧率预览")
            self.monitor_caption.setText(label)
        else:
            self.cast_video.clear()
            self._set_obs_frames(False)
            self.remote_monitor.set_frame(None)
            self._display_local_preview()

    def _display_local_preview(self):
        if self._browse_gap:
            self.local_view.setCurrentWidget(self.poster)
            self.monitor_caption.setText("本地浏览 · 此处没有录像")
            return
        self.local_view.setCurrentWidget(self.video if self.player.playbackState() != QMediaPlayer.PlaybackState.StoppedState
                                        else self.poster)
        self.monitor_caption.setText("本地预览 · 仅在本窗口播放 · " + (self._preview_entry.title if self._preview_entry else "此处没有录像"))

    def _axis(self):
        entry = self.entries.get(self.review.get("clip_id")) if self.controlling_live else None
        if entry and self.timeline.span(entry) is None:
            group = next((group for group in self.groups if group.match_id == entry.match_id), None)
            candidates = [item for item in group.clips if not item.clip.superseded_by and item.source == entry.source
                          and item.clip.source_epoch == entry.clip.source_epoch] if group else []
            if entry not in candidates:
                candidates.append(entry)  # An explicitly cast favorite remains controllable.
            return MatchTimeline.for_group(group, self.overview_history, entries=candidates) if group else MatchTimeline(candidates)
        return self.timeline

    def _live_entry(self):
        return self.entries.get(self.review.get("clip_id"))

    def _load_preview(self, entry, *, reset_cursor=True):
        entry = entry if entry and entry.available else None
        if self._trash_reserved(entry):
            self._message(f"这段录像正在移至{TRASH}，暂时不能播放。")
            return False
        clip_id = entry.clip_id if entry else ""
        if self._preview_gate is not None and self._preview_gate(clip_id) is False:
            self.selection_label.setText("正在整理缓存，暂时保留当前预览。")
            return False
        self.player.stop()
        self._preview_entry = entry
        self._browse_gap = False
        self._local_seek_pending = None
        self.player.setSource(QUrl.fromLocalFile(str(entry.path)) if entry else QUrl())
        self.poster.message = "选择对局或片段后，在这里查看画面"
        self.poster.set_cover(entry.thumbnail_path if entry else None)
        if not self._viewing_broadcast:
            self._display_local_preview()
        if reset_cursor:
            self._remember_review_position(self.timeline.global_position(entry, 0))
        self.selection_changed.emit(clip_id)
        return True

    def _selection_text(self):
        if len(self.cards.selectedItems()) > 1:
            self.selection_label.setText(f"已选 {len(self.cards.selectedItems())} 段 · 右键可批量移至{TRASH}")
            return
        entry = self.selected
        span = self.timeline.span(entry)
        suffix = f" · 时间轴 {_time(span.start_ms)}–{_time(span.end_ms)}" if span else ""
        self.selection_label.setText((entry.title+suffix) if entry else "")

    def _preview_card(self, clip_id):
        entry = self.entries.get(clip_id)
        if self._storage_busy or not entry or not entry.available:
            return
        if self._viewing_broadcast:
            self._open_private_preview(entry)
        else:
            self._select_card(clip_id)
            if self._local_in is not None or self._local_out is not None:
                # The thumbnail play affordance must honor the same visible
                # I/O as the main play key; do not silently discard its bounds.
                self.player.pause()
                if self._prepare_local_range():
                    self.player.play()
                self._update_axis()
                self.progress.setFocus(Qt.FocusReason.OtherFocusReason)
                return
            if self.preview_clip_id != entry.clip_id:
                self._clear_local_range()
            if self._load_preview(entry):
                self._local_play()
                self._update_axis()
                self.progress.setFocus(Qt.FocusReason.OtherFocusReason)

    def _toggle_play(self):
        if self._viewing_broadcast and not self.controlling_live:
            return
        if self.controlling_live:
            self._transport("review_play" if self.review.get("paused") else "review_pause")
        else:
            self._local_play()

    def _neighbor_clip(self, direction):
        spans = sorted((span for span in self._axis().spans if span.entry.clip.kind != "full_match"),
                       key=lambda span: (span.start_ms, span.end_ms))
        if not self.controlling_live and (self.library_filter.currentData() or "").startswith("death:"):
            spans = [span for span in spans if span.entry.clip_id in self._card_widgets]
        current_id = self.review.get("clip_id") if self.controlling_live else self.selected_clip_id
        index = next((i for i, span in enumerate(spans) if span.entry.clip_id == current_id), None)
        if index is not None:
            neighbor = index + direction
            return spans[neighbor] if 0 <= neighbor < len(spans) else None
        position = self.progress.value()
        candidates = [span for span in spans if (span.start_ms > position if direction > 0 else span.start_ms < position)]
        return (candidates[0] if direction > 0 else candidates[-1]) if candidates else None

    def _navigate_clip(self, direction):
        if not self._axis_ready():
            return
        span = self._neighbor_clip(direction)
        if span is None:
            return
        self._stop_key_seek()
        self._select_card(span.entry.clip_id)
        self.progress.ensure_value_visible(span.start_ms)
        if self.controlling_live:
            self._emit("review_cast", clip_id=span.entry.clip_id)
        else:
            self._clear_local_range()
            self._seek_local(span.start_ms)
            self._update_controls()

    def _open_photo(self, photo_id):
        photo = next((p for group in self.groups for p in group.photos if p.id == photo_id), None)
        if photo is None:
            return False
        image = QPixmap(photo.path)
        if image.isNull():
            self._message("截图文件已移走或暂时无法打开")
            return False
        at = next((at for at, key in self.timeline.photo_marks if key == photo_id), None)
        if at is not None:
            self.set_review_location(photo.match_id, at)
        dialog = QDialog(self)
        dialog.setObjectName("photoPreviewDialog")
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle("手柄截图")
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(CARD_INSET, CARD_INSET, CARD_INSET, CARD_INSET)
        picture = QLabel()
        bounds = self.screen().availableGeometry().size() * .8
        picture.setPixmap(image.scaled(bounds.boundedTo(image.size()), Qt.AspectRatioMode.KeepAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation))
        layout.addWidget(picture)
        dialog._photo_theme = watch_theme(
            dialog,
            lambda: dialog.setStyleSheet(f"QDialog#photoPreviewDialog {{ background: {theme_colors()['window']}; }}"),
        )
        dialog.show()
        return True

    def _clip_double_clicked(self, clip_id):
        self._select_card(clip_id)
        entry = self.entries.get(clip_id)
        span = self._axis().span(entry)
        if span is None:
            return
        self.progress.ensure_value_visible(span.start_ms)
        if self.controlling_live:
            live_span = self._axis().span(self._live_entry())
            if live_span and live_span.start_ms <= span.start_ms < live_span.end_ms:
                self._transport("review_seek", position_ms=self._bounded_seek(span.start_ms-live_span.start_ms))
            else:
                self._message("已选中并显示对应时间轴；点击“投放到 OBS”后切换播出。")
        elif not self._viewing_broadcast:
            self._seek_local(span.start_ms)

    def _axis_ready(self):
        if self.controlling_live:
            return bool(self.review.get("transport_ready") and not self.review.get("busy")
                        and not self._command_pending and not self._review_preparing and not self._storage_busy)
        return bool(self.timeline.entries) and not self._viewing_broadcast and not self._storage_busy

    def _keyboard_scope(self, watched, key=None):
        if not isinstance(watched, QWidget) or self.preview_window.isAncestorOf(watched):
            return False
        if watched.window() is not self.window():
            return False
        ancestor = watched
        while ancestor is not None and ancestor is not self:
            if isinstance(ancestor, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox, QMenu)):
                return False
            ancestor = ancestor.parentWidget()
        if watched is self.cover_scale:
            return False
        if hasattr(self, "local_sound") and (watched is self.local_sound or self.local_sound.isAncestorOf(watched)):
            # Volume's arrows retain their native adjustment. Clicking volume
            # must not make play/pause and speed shortcuts disappear afterward.
            return key in (Qt.Key.Key_Space, Qt.Key.Key_Z, Qt.Key.Key_X, Qt.Key.Key_C)
        return watched is self or self.isAncestorOf(watched)

    def _watch_focused_control(self, previous, current):
        if self._closed:
            return
        if current is not None and self.isAncestorOf(current):
            current.installEventFilter(self)
        elif previous is not None and self.isAncestorOf(previous) and self._key_direction:
            self._stop_key_seek()

    def _application_state_changed(self, state):
        if state != Qt.ApplicationState.ApplicationActive:
            self._stop_key_seek()

    def eventFilter(self, watched, event):
        if self._closed:
            return False
        kind = event.type()
        if watched is self.transport_cluster and kind in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            self._fit_transport_dock()
        if (kind == QEvent.Type.Resize and hasattr(self, "cards") and watched is self.cards.viewport()
                and not self._cover_layout_pending):
            self._cover_layout_pending = True
            QTimer.singleShot(0, self._layout_covers)
        if kind in (QEvent.Type.WindowDeactivate, QEvent.Type.ApplicationDeactivate):
            self._stop_key_seek()
        if kind == QEvent.Type.MouseButtonPress and self._key_direction and not self._keyboard_scope(watched):
            self._stop_key_seek()
        player_keys = (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down,
                       Qt.Key.Key_Space, Qt.Key.Key_Z, Qt.Key.Key_X, Qt.Key.Key_C)
        if kind not in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease) or event.key() not in player_keys:
            return False
        if event.key() not in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            if event.modifiers() != Qt.KeyboardModifier.NoModifier or not self._keyboard_scope(watched, event.key()):
                return False
            if kind == QEvent.Type.KeyRelease:
                return True
            if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                if self.local_sound.isEnabled():
                    self.local_sound.setVolume(self.local_sound.volume_value + (5 if event.key() == Qt.Key.Key_Up else -5))
            elif not event.isAutoRepeat() and self._axis_ready():
                if event.key() == Qt.Key.Key_Space:
                    self._toggle_play()
                else:
                    values = sorted(self.speed_actions)
                    current = float(self.speed.currentData() or 1.)
                    target = (1. if event.key() == Qt.Key.Key_Z else
                              next((value for value in reversed(values) if value < current), values[0])
                              if event.key() == Qt.Key.Key_X else
                              next((value for value in values if value > current), values[-1]))
                    self._select_speed(target)
            return True
        if event.isAutoRepeat():
            return bool(self._key_direction) or self._keyboard_scope(watched)
        direction = -1 if event.key() == Qt.Key.Key_Left else 1
        # Sending a seek temporarily disables the focused slider. Qt can move
        # focus to a different control before release, so always end our hold.
        if kind == QEvent.Type.KeyRelease and self._key_direction == direction:
            self._key_direction = 0
            self._key_hold_timer.stop()
            self._key_repeat_timer.stop()
            self._flush_key_seek()
            return True
        if event.modifiers() != Qt.KeyboardModifier.NoModifier or not self._keyboard_scope(watched):
            return False
        if kind == QEvent.Type.KeyRelease:
            return True
        if not self._axis_ready() and not (self.controlling_live and self._key_context == self._keyboard_context()):
            return True
        context = self._keyboard_context()
        if context != self._key_context:
            self._stop_key_seek()
            self._key_context = context
            self._key_target = (int(self.review.get("position_ms") or 0) if self.controlling_live
                                else self._review_location[1])
        elif not self._key_pending and not self._key_direction and not self._command_pending and not self.review.get("busy"):
            self._key_target = (int(self.review.get("position_ms") or 0) if self.controlling_live
                                else self._review_location[1])
        self._key_direction = direction
        self._advance_key_seek(5000)
        self._key_hold_timer.start()
        return True

    def _keyboard_context(self):
        if not self._viewing_broadcast:
            return ("local", self.matches.currentData(), self.timeline.origin)
        return (self.controlling_live, self.review.get("clip_id") if self.controlling_live else None,
                self.matches.currentData(), self.current_match, self._control_generation,
                self._viewing_broadcast, self.connected, self._phase)

    def _stop_key_seek(self):
        self._key_direction = 0
        self._key_target = self._key_context = None
        self._key_pending = False
        if hasattr(self, "_key_hold_timer"):
            self._key_hold_timer.stop()
            self._key_repeat_timer.stop()

    def _begin_key_repeat(self):
        if self._key_direction:
            self._repeat_key_seek()
            if self._key_direction:
                self._key_repeat_timer.start()

    def _repeat_key_seek(self):
        if not self._key_direction or self._keyboard_context() != self._key_context:
            self._stop_key_seek()
            return
        self._advance_key_seek(5000)

    def _advance_key_seek(self, amount):
        position = (self._key_target or 0) + self._key_direction * amount
        self._key_target = (self._bounded_seek(position) if self.controlling_live else
                            max(0, min(position, max(0, self.timeline.duration_ms-1))))
        self._key_pending = True
        self._flush_key_seek()

    def _flush_key_seek(self):
        if not self._key_pending:
            return
        if self._key_context != self._keyboard_context():
            self._stop_key_seek()
            return
        if not self._axis_ready():
            return
        self._key_pending = False
        if self.controlling_live:
            self._transport("review_seek", position_ms=self._key_target)
        elif not self._seek_local(self._key_target):
            # A hold cannot run through an interval for which no file was saved.
            self._stop_key_seek()
        self.progress.ensure_value_visible(self.progress.value())

    def _speed_changed(self, _index=None):
        if self._viewing_broadcast and not self.controlling_live:
            return
        if self.controlling_live:
            self._transport("review_speed", speed=self.speed.currentData())
        else:
            self.player.setPlaybackRate(float(self.speed.currentData()))
            self._update_axis()

    def _select_speed(self, value):
        self.speed.setCurrentIndex(self.speed.findData(value))
        self._speed_changed()

    def _clip_loop_bounds(self):
        axis = self._axis()
        span = axis.span(self.selected)
        if span is None:
            return None
        if self.controlling_live:
            live = axis.span(self._live_entry())
            if live is None or not live.start_ms <= span.start_ms < span.end_ms <= live.end_ms:
                return None
        return span.start_ms, span.end_ms

    def _choose_loop_mode(self, mode):
        if not self._axis_ready():
            return
        start, end = self._range_values()
        if mode == "whole":
            start = end = None
        elif mode == "clip":
            bounds = self._clip_loop_bounds()
            if bounds is None:
                self._message("所选片段不在当前投放文件内，请先投放该片段再循环。")
                return
            start, end = bounds
        elif mode == "range":
            if self._manual_range_memory and self._manual_range_memory[0] == self._range_memory_context():
                _, start, end = self._manual_range_memory
            if start is None and end is None:
                self._message("先在时间轴上设置 I／O 入出点，再选择范围循环。")
                return
        if self.controlling_live:
            axis, entry = self._axis(), self._live_entry()
            left = axis.local_position(entry, start) if start is not None else None
            right = axis.local_position(entry, end) if end is not None else None
            if mode != "off" and (left is not None and left < 0 or right is not None and right > int(self.review.get("duration_ms") or 0)):
                self._message("该循环范围不在当前投放文件内。")
                return
            self._transport("review_loop", enabled=mode != "off", mode=mode if mode != "off" else "range",
                            **({"in_ms": left, "out_ms": right} if mode in {"clip", "range"} else {}))
            if mode == "off":
                self._manual_range_memory = None
        else:
            lower, upper = start or 0, end if end is not None else self.timeline.duration_ms
            if mode == "whole":
                # A whole-file loop follows the actual local source, even when
                # a different cover is selected on the match timeline.
                span = self.timeline.span(self._preview_entry)
                if span is None:
                    return
                lower, upper = span.start_ms, span.end_ms
            if mode != "off" and self.timeline.covering(lower, upper) is None:
                self._message("循环范围包含未保存画面，请缩小范围。")
                return
            if mode == "off":
                self._clear_local_range()
            else:
                self._local_in, self._local_out = start, end
            self._local_loop = mode != "off"
            self._local_loop_mode = mode
            self._local_clip_loop_id = self.selected_clip_id if mode == "clip" else None
            if mode != "off":
                self._prepare_local_range()
            self._update_axis()
            self._update_controls()

    def _range_memory_context(self):
        return ("live", self.review.get("clip_id")) if self.controlling_live else ("local", self.matches.currentData())

    def _manual_range(self):
        if self._manual_range_memory and self._manual_range_memory[0] == self._range_memory_context():
            return self._manual_range_memory[1:]
        return None, None

    def _preferred_loop_mode(self):
        if any(value is not None for value in self._manual_range()):
            return "range"
        if self.selected is not None and self.selected.clip.kind != "full_match":
            return "clip"
        return "whole"

    def _loop_changed(self, enabled):
        # Only explicit I/O wins this priority. Bounds created by a previous
        # clip loop must never masquerade as a manually marked interval.
        self._choose_loop_mode(self._preferred_loop_mode() if enabled else "off")
        self._update_axis()

    def _clear_local_range(self):
        self._local_in = self._local_out = None
        self._local_loop = False
        self._local_loop_mode = "off"
        self._local_clip_loop_id = None
        self._manual_range_memory = None

    def _local_bounds(self):
        return (self._local_in if self._local_in is not None else 0,
                self._local_out if self._local_out is not None else self.timeline.duration_ms)

    def _local_range_source(self, first, last):
        span = self.timeline.span(self._preview_entry)
        if span and span.start_ms <= first < last <= span.end_ms:
            return self._preview_entry
        return self.timeline.covering(first, last)

    def _prepare_local_range(self):
        """Use a file covering the entire marked interval, not just its cursor."""
        if self._local_in is None and self._local_out is None:
            return True
        first, last = self._local_bounds()
        source = self._local_range_source(first, last)
        if source is None:
            self.player.pause()
            self._message("该范围跨越未保存画面，请缩小范围或清除 I／O 后播放。")
            return False
        position = self.timeline.global_position(self._preview_entry, self.player.position())
        if self._local_seek_pending is not None:
            position = self.timeline.global_position(self._preview_entry, self._local_seek_pending)
        target = position if first <= position < last else first
        if self.preview_clip_id != source.clip_id or target != position:
            moved = self._seek_local(target, entry=source)
            if not moved:
                self.player.pause()
            return moved
        return True

    def _seek_local(self, global_ms, *, entry=None, respect_range=True):
        if respect_range and (self._local_in is not None or self._local_out is not None):
            first, last = self._local_bounds()
            global_ms = max(first, min(global_ms, max(first, last-1)))
            entry = self._local_range_source(first, last)
        else:
            entry = entry or self.timeline.at(global_ms)
        if entry is None:
            self.player.pause()
            self._browse_gap = True
            self.poster.set_frame(None, "这个时间点没有保存画面")
            self._display_local_preview()
            self._remember_review_position(global_ms)
            self._message("这个时间点没有保存画面；请选择有颜色的片段范围。")
            self._update_axis()
            self._update_controls()
            return False
        playing = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        changed_source = self.preview_clip_id != entry.clip_id
        was_gap = self._browse_gap
        if changed_source and not self._load_preview(entry, reset_cursor=False):
            return False
        if self._browse_gap:
            self._browse_gap = False
            self.poster.message = "选择对局或片段后，在这里查看画面"
            self.poster.set_cover(entry.thumbnail_path)
        self._local_message = ""
        position = max(0, min(self.timeline.local_position(entry, global_ms), entry.duration_ms-1))
        loading = (not self.player.isSeekable() or self.player.duration() <= 0
                   or self.player.mediaStatus() == QMediaPlayer.MediaStatus.LoadingMedia)
        self._local_seek_pending = position if changed_source or loading else None
        if not playing:
            # FFmpeg only decodes a still frame after a newly opened source enters paused state.
            self.player.pause()
        self.player.setPosition(position)
        self._remember_review_position(global_ms)
        if playing:
            self.player.play()
        self._update_axis()
        if was_gap:
            if not self._viewing_broadcast:
                self._display_local_preview()
            self._update_controls()
        return True

    def _local_media_status(self, status):
        if (status in {QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia}
                and self.player.duration() > 0 and self._local_seek_pending is not None):
            self._local_duration(self.player.duration())
        if (status == QMediaPlayer.MediaStatus.EndOfMedia and self.isVisible() and self._local_loop
                and not self._browse_gap and not self._viewing_broadcast):
            if self._local_in is not None or self._local_out is not None:
                self._seek_local(self._local_bounds()[0])
            else:
                self.player.setPosition(0)
            self.player.play()

    def _show_axis_heading(self, *_):
        title = self.broadcast.title()
        if self.progress.is_zoomed:
            if title.endswith("整局时间轴"):
                title = title.removesuffix("整局时间轴") + "局部时间轴"
            else:
                title += " · 局部时间轴"
        if self.timeline_heading.text() != title:
            self.timeline_heading.setText(title)

    def _update_axis(self):
        if not hasattr(self, "progress"):
            return
        axis = self._axis()
        title = ("整局时间轴" if axis.full and not axis.full.clip.reason else
                 "本局部分录像" if axis.full else
                 "手柄截图" if axis.photos and not axis.entries else "已保存片段 · 灰色为空缺")
        prefix = "正在控制 OBS · " if self.controlling_live else "OBS 回放监控 · " if self._viewing_broadcast else "本地预览 · "
        self.broadcast.setTitle(prefix + title)
        self._show_axis_heading()
        if self.broadcast.property("liveControl") != self.controlling_live:
            self.broadcast.setProperty("liveControl", self.controlling_live)
            for widget in (self.broadcast, self.timeline_card):
                widget.style().unpolish(widget)
                widget.style().polish(widget)
        entry = self._live_entry() if self.controlling_live else self._preview_entry
        duration = axis.duration_ms
        if self.controlling_live and entry is None:
            duration = int(self.review.get("duration_ms") or 0)
        self.progress.setRange(0, duration)
        self.progress.photo_marks = axis.photo_marks if not self.controlling_live or entry else []
        self.progress.set_spans(axis.spans if not self.controlling_live or entry else [], self.selected_clip_id)
        span = axis.span(entry) if self.controlling_live else None
        self.progress.set_edit_bounds(span.start_ms if span else None, span.end_ms if span else None)
        if not self.progress.isSliderDown():
            position = self._review_location[1]
            if self.controlling_live:
                raw = self.cast_video.pending_seek[2] if self.cast_video.pending_seek is not None else self.review.get("position_ms")
                position = axis.global_position(entry, int(raw or 0))
            self.progress.setValue(position)
        self.broadcast_time.setText(f"{_time(self.progress.value())} / {_time(duration)}")
        if self.controlling_live:
            playing = not self.review.get("paused")
            speed, loop = self.review.get("speed", 1), self.review.get("loop", False)
            loop_mode = self.review.get("loop_mode", "range" if self._has_local_range() else "whole") if loop else "off"
            self.timeline_note.setText("正在控制 OBS；位置以服务器确认值为准。" if self.review.get("active")
                                       else "尚未手动投放；自动回放期间此处不接管播出。")
        else:
            playing = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
            speed, loop = self.player.playbackRate(), self._local_loop
            loop_mode = self._local_loop_mode if loop else "off"
            self.timeline_note.setText(("本局录像中途结束；色块对应片段，空缺不可播放。" if axis.full.clip.reason else
                                        "整局录像为底片；色块对应片段，位置为近似值。") if axis.full else
                                       "本局无完整录像；只可浏览已保存色块，灰色空缺不可播放。")
            if self._viewing_broadcast:
                self.timeline_note.setText("当前为自动回放或选片等待页，主时间轴只读。封面 ▶ 可另开私密预览。")
        self.speed.blockSignals(True)
        self.speed.setCurrentIndex(max(0, self.speed.findData(float(speed))))
        self.speed.blockSignals(False)
        self.play_button.setProperty("replayIconName", "pause" if playing else "play")
        self.play_button.setIcon(icon(self.play_button.property("replayIconName"), color=self._play_icon_color()))
        self.play_button.setToolTip("暂停" if playing else "播放")
        self.play_button.setAccessibleName(self.play_button.toolTip())
        self.speed_button.setText(f"{speed:g}×")
        speed_active = abs(float(speed) - 1.) > 1e-6
        self.speed_button.set_glyph("speed", speed_active)
        for value, action in self.speed_actions.items():
            action.setChecked(value == speed)
        self.loop_button.setChecked(bool(loop))
        self.loop_button.setProperty("replayIconName", "loop_" + loop_mode if loop_mode != "off" else "loop_whole")
        self.loop_button.set_glyph(self.loop_button.property("replayIconName"), bool(loop))
        label = {"off": "循环", "whole": "整段", "clip": "片段", "range": "I/O"}.get(loop_mode, "循环")
        self.loop_button.setText(label)
        target = {"whole": "当前完整视频", "clip": "选中片段", "range": "手动 I/O 范围"}[self._preferred_loop_mode()]
        self.loop_button.setToolTip((f"正在循环：{label}；点击关闭。" if loop else f"点击循环：{target}。") +
                                   "\n优先手动 I/O，其次选中片段，最后整段。")
        if playing and (not self._viewing_broadcast or self.controlling_live):
            self.progress.follow_value(self.progress.value())
        self.loop.blockSignals(True)
        self.loop.setChecked(bool(loop))
        self.loop.blockSignals(False)
        self.broadcast.setToolTip(self.timeline_note.text()+"\n"+self.range_help.text()+"\n空格：播放／暂停；←／→：5 秒；↑／↓：音量；Z：原速，X：减速，C：加速。")
        self.broadcast_status.setVisible(self.showing_broadcast or bool(self._local_message))
        self._update_range_display()

    def _has_local_range(self):
        if self.controlling_live:
            return self.review.get("range_in_ms") is not None or self.review.get("range_out_ms") is not None
        return self._local_in is not None or self._local_out is not None

    def _message(self, text):
        self._local_message = text
        self.broadcast_status.setText(text)
        self.broadcast_status.show()

    def _scope_context(self):
        return (self.matches.currentData(), self.selected_clip_id, self.preview_clip_id,
                self._local_in, self._local_out, ("live" if self.controlling_live else "local"),
                self.review.get("revision"), self._generation)

    def scope_choices(self):
        selected = self.selected
        whole = self.timeline.full or self._preview_entry or selected
        manual, left, right = None, 0, 0
        reason = "先在时间轴上设置 I／O 入出点"
        if self.controlling_live and self._has_local_range():
            manual = self._live_entry()
            left = self.review.get("range_in_ms") or 0
            right = self.review.get("range_out_ms")
            right = right if right is not None else manual.duration_ms if manual else 0
        elif self._has_local_range():
            first = self._local_in if self._local_in is not None else 0
            last = self._local_out if self._local_out is not None else self.timeline.duration_ms
            manual = self.timeline.covering(first, last, preferred=self.preview_clip_id)
            if manual:
                left, right = self.timeline.local_position(manual, first), self.timeline.local_position(manual, last)
            else:
                reason = "该范围包含未录制区域，或跨越独立文件；请缩小范围或选择整局录像"
        return [ScopeChoice("selected", "选中的片段", selected, 0, selected.duration_ms if selected else 0,
                            enabled=bool(selected and selected.available), reason="先选择一张可用封面"),
                ScopeChoice("range", "手动设置的 I／O 范围", manual, left, right,
                            enabled=manual is not None, reason=reason),
                ScopeChoice("whole", "整个当前录像（中途结束）" if whole and whole.clip.kind == "full_match" and whole.clip.reason
                            else "整个当前录像（整局优先）", whole, 0, whole.duration_ms if whole else 0,
                            enabled=bool(whole and whole.available), reason="本局暂无可用录像")]

    def _view_settings(self):
        try:
            path = self.directory / "replay-library-view.json"
            if path.stat().st_size > 4096:
                return {}
            saved = json.loads(path.read_text(encoding="utf-8"))
            return saved if isinstance(saved, dict) else {}
        except (OSError, ValueError):
            return {}

    def _restore_local_sound(self):
        saved = self._view_settings()
        level = saved.get("local_volume", 70)
        self.local_sound.restore_volume(level if type(level) is int else 70,
                                        saved.get("local_sound_enabled") is True)

    def _read_cover_width(self):
        saved = self._view_settings()
        value = saved.get("cover_width")
        if value == 100 and saved.get("version", 1) == 1:
            return 90  # The previous slider used 100 as its title-list stop.
        return value if type(value) is int and 90 <= value <= 420 else 128

    def _card_viewport_width(self):
        # Wrapping decides whether scrolling is needed. Size against the same
        # gutter in both states so the scrollbar cannot change that decision.
        return self.cards.maximumViewportSize().width() - self.cards.verticalScrollBar().sizeHint().width()

    def _card_metrics(self):
        viewport = self._card_viewport_width()
        compact = self._cover_width <= 90
        if compact:
            row_w = max(100, viewport - 6)
            return True, 90, 1, QSize(row_w, 44), QSize(row_w, 46)
        pad_x = _ReplayCard._PAD_X * 2
        usable = max(102, viewport - 2)
        columns = max(1, usable // (self._cover_width + pad_x))
        # Keep multi-column browsing in narrow windows at default/medium cover sizes.
        if columns == 1 and self._cover_width <= 140 and usable >= 2 * (92 + pad_x):
            columns = 2
        if columns == 1:
            max_cover = max(90, min(420, viewport - 24))
            cover_w = min(self._cover_width, max_cover)
        else:
            cell_w = usable // columns
            cover_w = min(420, max(90, cell_w - pad_x))
        card_w = cover_w + pad_x
        line = max(18, self.fontMetrics().lineSpacing())
        card_h = round(cover_w * 9 / 16) + 2 * line + _ReplayCard._PAD_Y * 2 + 16
        return False, cover_w, columns, QSize(card_w, card_h), QSize(card_w, card_h + 4)

    def _card_grid_size(self):
        return self._card_metrics()[4]

    def _resize_covers(self, width):
        self._cover_width = max(90, min(420, int(width)))
        self._layout_covers()

    def _ensure_selected_card_visible(self):
        if self._closed or not hasattr(self, "cards") or not self.selected:
            return
        target_id = self.selected.clip_id
        for index in range(self.cards.count()):
            item = self.cards.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == target_id:
                self.cards.scrollToItem(item, QListWidget.ScrollHint.EnsureVisible)
                rect = self.cards.visualItemRect(item)
                vp = self.cards.viewport().rect()
                if rect.isValid() and vp.height() >= rect.height():
                    bar = self.cards.verticalScrollBar()
                    if rect.bottom() > vp.bottom():
                        bar.setValue(bar.value() + rect.bottom() - vp.bottom())
                    elif rect.top() < vp.top():
                        bar.setValue(bar.value() + rect.top() - vp.top())
                return

    def _finish_layout_reveal(self):
        if self._closed or not self._reveal_selected_on_layout:
            return
        self._reveal_selected_on_layout = False
        if self._cover_layout_pending:
            self._layout_covers(reveal_selected=True)
        else:
            self._ensure_selected_card_visible()

    def _layout_covers(self, *, reveal_selected=False):
        self._cover_layout_pending = False
        if self._closed or not hasattr(self, "cards"):
            return
        compact, width, columns, item_size, grid = self._card_metrics()
        layout_key = (compact, columns)
        layout_changed = self._last_grid_layout is not None and layout_key != self._last_grid_layout
        self._last_grid_layout = layout_key
        self.cover_scale_label.setText("标题列表" if compact else f"{width} px")
        self.cards.setViewMode(QListWidget.ViewMode.ListMode if compact else QListWidget.ViewMode.IconMode)
        self.cards.setWrapping(not compact)
        self.cards.setSpacing(2 if compact else 0)
        self.cards.setIconSize(QSize(width, round(width * 9 / 16)))
        grouped = self.sort_actions.checkedAction().data() == "type"
        # A fixed QListView grid would force headings into thumbnail-sized cells.
        self.cards.setGridSize(QSize() if grouped else grid)
        heading_width = max(1, self._card_viewport_width() - 2 * self.cards.spacing())
        card_size = grid if grouped and not compact else item_size
        for index in range(self.cards.count()):
            item = self.cards.item(index)
            if isinstance(item, _ReplaySectionItem):
                item.setSizeHint(QSize(heading_width, item.heading.sizeHint().height()))
                continue
            item.setSizeHint(card_size)
            card = self._card_widgets.get(item.data(Qt.ItemDataRole.UserRole))
            if card:
                card.set_compact(compact)
                card.set_cover_width(width)
        self.cards.doItemsLayout()
        if reveal_selected or layout_changed or self._reveal_selected_on_layout:
            self._reveal_selected_on_layout = False
            self._ensure_selected_card_visible()

    def _save_cover_width(self):
        self._sound_save.stop()
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            path = self.directory / "replay-library-view.json"
            temporary = path.with_suffix(".tmp")
            saved = self._view_settings()
            saved.update(version=2, cover_width=self._cover_width, monitor_mode=self._preferred_monitor_mode,
                         local_volume=self.local_sound.slider.value(), local_sound_enabled=self.local_sound.isChecked())
            temporary.write_text(json.dumps(saved) + "\n", encoding="utf-8")
            temporary.replace(path)
        except OSError:
            self.cover_scale.setToolTip("封面大小已调整；未能记住设置，请检查项目记录目录是否可写。")

    def _journal_signature(self):
        result = []
        for name in ("clips.jsonl", "events.jsonl", "archive-index.json", "battle-samples/.published"):
            try:
                stat = (self.directory / name).stat()
                result.append((stat.st_size, stat.st_mtime_ns))
            except OSError:
                result.append(None)
        return tuple(result)

    def _refresh_if_changed(self):
        if self._closed or self._loading:
            return
        if self._journal_signature() != self._signature:
            self.refresh_library()
        elif self._media_paths and self._file_check is None:
            job = _FileCheckJob(self._generation, self._media_paths)
            self._file_check = job
            job.signals.loaded.connect(self._media_checked)
            job.signals.finished.connect(self._media_check_finished)
            QThreadPool.globalInstance().start(job)

    def _media_checked(self, token, stamp):
        if not self._closed and token == self._generation and stamp != self._media_stamp:
            self.refresh_library()

    def _media_check_finished(self, token):
        if self._file_check is not None and self._file_check.generation == token:
            self._file_check = None

    def set_data_dir(self, directory: Path):
        if Path(directory) != self.directory:
            if self._sound_save.isActive():
                self._save_cover_width()
            for job in self._jobs.values():
                job.cancelled.set()
            self.directory = Path(directory)
            self._restore_local_sound()
            self.cover_scale.setValue(self._read_cover_width())
            self._preferred_monitor_mode = "obs" if self._view_settings().get("monitor_mode") == "obs" else "local"
            self.monitor_mode.setCurrentIndex(self.monitor_mode.findData(self._preferred_monitor_mode))
            self._generation += 1
            self._loading = False
            self._signature = None
            self._media_paths, self._media_stamp = set(), ()
            self.overview_history = None
            self._death_reports.clear()
            self.groups = []
            self.entries = {}
            self._populate_matches()
            self.refresh_library()

    def set_library_options(self, favorites_dir: Path, multikill_window=8.0, max_clips=3,
                            max_seconds=45.0, max_clip_seconds=60.0, *, play_death_fillers=True):
        self.favorites_dir = Path(favorites_dir)
        options = {"multikill_window": multikill_window, "max_clips": max_clips,
                   "max_seconds": max_seconds, "max_clip_seconds": max_clip_seconds,
                   "play_death_fillers": play_death_fillers}
        if options != self._library_options:
            self._library_options = options
            self._refresh_pending = True
            if not self._loading:
                self._refresh_pending = False
                self.refresh_library()

    def refresh_library(self):
        if self._closed or self._loading:
            return
        self._loading = True
        self._generation += 1
        token = self._generation
        self._signature = self._journal_signature()
        protected_match = self.current_match if self.connected else None
        job = _LoadJob(token, self.directory, self._library_options, protected_match)
        self._jobs[token] = job
        job.signals.loaded.connect(self._loaded)
        job.signals.thumbnail.connect(self._thumbnail)
        job.signals.failed.connect(self._failed)
        job.signals.finished.connect(self._finished)
        QThreadPool.globalInstance().start(job)

    @staticmethod
    def _needs_new_source(player, previous, entry):
        path = player.source().toLocalFile()
        if not path:
            return previous.path != entry.path
        if Path(path) == entry.path:
            return False
        # Switching the favorite flag points the catalog at a verified copy of
        # the very same clip. Keep the decoder on the open file while it exists.
        return previous.favorite == entry.favorite or not Path(path).is_file()

    def _loaded(self, token: int, groups: list[MatchGroup]):
        if self._closed or token != self._generation:
            return
        selected_match = self.matches.currentData()
        job = self._jobs.get(token)
        self._media_paths = getattr(job, "media_paths", {str(e.path) for g in groups for e in g.clips})
        self._media_stamp = getattr(job, "media_stamp", ())
        self.groups = groups
        self.overview_history = getattr(job, "history", None)
        active_ids = {g.match_id for g in groups}
        self._death_reports = {mid: value for mid, value in self._death_reports.items() if mid in active_ids}
        # Thumbnails arrive after the catalog. Keep the current picture until its replacement is ready.
        for group in groups:
            for entry in group.clips:
                old = self.entries.get(entry.clip_id)
                if old and entry.thumbnail_path is None and (entry.path == old.path or old.favorite != entry.favorite):
                    entry.thumbnail_path = old.thumbnail_path
        self.entries = {entry.clip_id: entry for group in groups for entry in group.clips}
        if self._private_entry and self.preview_window.parentWidget() is self:
            refreshed = self.entries.get(self.private_preview_clip_id)
            if refreshed is None or not refreshed.available:
                self._close_private_preview()
                self.preview_window.hide()
            elif self._needs_new_source(self.private_player, self._private_entry, refreshed):
                self._open_private_preview(refreshed)
            elif refreshed.path == self._private_entry.path:
                self._private_entry = refreshed
        self._populate_matches(selected_match)

    def _visible_groups(self):
        if self.library_filter.currentData() == "favorites":
            return [group for group in self.groups if any(entry.favorite for entry in group.clips)]
        groups = []
        for group in self.groups:
            entries = [entry for entry in group.clips if not entry.clip.superseded_by]
            if not entries and not group.photos:
                continue
            full = sum(entry.clip.kind == "full_match" for entry in entries)
            count = f"{full} 场整局 · {len(entries)-full} 段回放" if full else f"{len(entries)} 段"
            if group.photos:
                count += f" · {len(group.photos)} 张截图"
            label = f"{group.label.split(' · ', 1)[0]} · {count} · {group.match_id[:6]}"
            groups.append(MatchGroup(group.match_id, label, group.created_at, entries, group.photos))
        return groups

    def select_match(self, match_id, *, favorites_only=False):
        if not any(g.match_id == match_id and (g.clips or g.photos) for g in self.groups):
            return False
        self.library_filter.setCurrentIndex(self.library_filter.findData("favorites" if favorites_only else "all"))
        index = self.matches.findData(match_id)
        if index < 0:
            return False
        self.matches.setCurrentIndex(index)
        return True

    def review_location(self):
        """Local match-axis milliseconds, independent of the output player and selected cover."""
        return self._review_location

    def _remember_review_position(self, position_ms):
        location = (self.matches.currentData() or "", max(0, int(position_ms)))
        if location != self._review_location:
            self._review_location = location
            if not self._setting_location:
                self.review_location_changed.emit(*location)

    def set_review_location(self, match_id, position_ms):
        """Browse a match, including gaps, without sending a command to the output."""
        if self._storage_busy or not any(g.match_id == match_id for g in self.groups):
            return False
        before = self._review_location
        self._setting_location = True
        try:
            if self.matches.currentData() != match_id and not self.select_match(match_id):
                return False
            self.monitor_mode.setCurrentIndex(self.monitor_mode.findData("browse"))
            self.player.pause()
            position = min(max(int(position_ms), 0), self.timeline.duration_ms)
            # A paused cross-page inspection can sit outside I/O. Playback still honors the edit bounds.
            moved = self._seek_local(position, respect_range=False)
            self.progress.ensure_value_visible(position)
            self._update_controls()
            return moved or self._browse_gap
        finally:
            self._setting_location = False
            if before != self._review_location:
                self.review_location_changed.emit(*self._review_location)

    def analysis_moment(self):
        """The visible local picture, in both match and file coordinates."""
        entry = self._preview_entry
        if (self._closed or self._storage_busy or self._viewing_broadcast or self._browse_gap or
                not entry or not entry.available or entry.match_id != self.matches.currentData() or
                self.timeline.span(entry) is None or self._trash_reserved(entry) or
                (self.connected and self.current_match == entry.match_id and
                 self._phase in {"starting", "in_match", "active", "match_active", "match_start"})):
            return None
        offset = self._local_seek_pending
        if offset is None:
            offset = self.player.position()
        offset = max(0, min(offset, entry.duration_ms - 1))
        return entry, offset, self.timeline.global_position(entry, offset)

    def locate_overview_media(self, target, *, in_monitor=False):
        group = next((g for g in self.groups if g.match_id == target.match_id), None)
        if not group or self._storage_busy:
            return False
        if target.photo:
            photo = next((p for p in group.photos if p.id == target.media_id), None)
            if not photo or not Path(photo.path).is_file() or not self.select_match(group.match_id):
                return False
            return self._open_photo(photo.id)
        entry = self.entries.get(target.media_id)
        if (not entry or entry.match_id != group.match_id or not entry.available or self._trash_reserved(entry)
                or not entry.path.is_file() or (entry.clip.superseded_by and not entry.favorite)):
            return False
        # A superseded clip retained in Favorites has its own file and its own card.
        if not self.select_match(group.match_id, favorites_only=bool(entry.clip.superseded_by)):
            return False
        self._select_card(entry.clip_id)
        if in_monitor:
            # Inspect this source on the local monitor even while a different clip is on air.
            if self.timeline.span(entry) is None:
                return False
            self.monitor_mode.setCurrentIndex(self.monitor_mode.findData("browse"))
        # An event lookup always stays local, even while this vault controls an OBS broadcast.
        # Use the independent player when an existing edit range would clamp or redirect the seek.
        if (self.timeline.span(entry) is None or not in_monitor and
                (self._viewing_broadcast or self._local_in is not None or self._local_out is not None)):
            return self._open_private_preview(entry, offset_ms=target.offset_ms)
        self.player.pause()
        position = self.timeline.global_position(entry, target.offset_ms)
        if in_monitor and (self._local_in is not None or self._local_out is not None):
            moved = self._seek_local(position, entry=entry, respect_range=False)
        else:
            moved = self._seek_local(position, entry=entry)
        if not moved:
            return False
        if in_monitor:
            self._display_local_preview()
        self.progress.setValue(position)
        self.progress.ensure_value_visible(position)
        self._update_controls()
        return True

    def _filter_changed(self, _index=None):
        self._populate_matches(self.matches.currentData())

    def _populate_matches(self, selected_match=None):
        groups = self._visible_groups()
        self.matches.blockSignals(True)
        self.matches.clear()
        for group in groups:
            prefix = self._group_prefix(group)
            kind = record_kind(group.match_id, group)
            if kind in {"仅截图", "录像不可用"}:
                prefix += f" · {kind}"
            label = f"{prefix} · {group.label}"
            self.matches.addItem(label, group.match_id)
            self.matches.setItemData(self.matches.count() - 1, label, Qt.ItemDataRole.ToolTipRole)
        index = self.matches.findData(selected_match)
        if index < 0 and groups:
            # Prefer the most recent completed match when the current one exists.
            index = next((i for i, group in enumerate(groups) if group.match_id != self.current_match), 0)
        self.matches.setCurrentIndex(index)
        self.matches.blockSignals(False)
        self.matches.setToolTip(self.matches.currentText())
        self.match_choices_changed.emit()
        self._show_match()

    def _sync_clip_filter(self, groups, group):
        combo = self.library_filter
        selected = combo.currentData()
        total = sum(not entry.clip.superseded_by for entry in self.entries.values())
        favorites = sum(entry.favorite for entry in self.entries.values())
        report = self._death_report(group)
        categories = {f"death:{group.match_id}:{key}": value
                      for key, value in death_clip_categories(group, self.overview_history, report).items()}
        rows = [("all", f"全部对局（{total} 段）"), ("favorites", f"收藏夹（{favorites} 段）")]
        if categories:
            rows.append(("heading", "本局阵亡来源"))
            rows.extend((key, f"{name}（{len(ids)} 段）") for key, (name, ids) in categories.items())
        view = combo.view()
        text_width = max(view.fontMetrics().horizontalAdvance(caption) for _, caption in rows)
        view.setMinimumWidth(min(max(208, text_width + 76), combo.screen().availableGeometry().width() - 16))
        with QSignalBlocker(combo):
            while combo.count() > len(rows):
                combo.removeItem(combo.count() - 1)
            for i, (key, caption) in enumerate(rows):
                if i == combo.count():
                    combo.addItem(caption, key)
                    if key == "heading":
                        combo.model().item(i).setFlags(Qt.ItemFlag.NoItemFlags)
                else:
                    if combo.itemData(i) != key:
                        combo.setItemData(i, key)
                    if combo.itemText(i) != caption:
                        combo.setItemText(i, caption)
            # Slot 1 in a different match represents a different person.
            combo.setCurrentIndex(max(0, combo.findData(selected)))
        choice = combo.currentData()
        if choice in categories:
            name, ids = categories[choice]
            combo.setToolTip(f"本局阵亡来源 · {name}（{len(ids)} 段）")
            self.archive_status.setText(f"本局 · {name} · 匹配 {len(ids)} 段回放")
            return ids
        combo.setToolTip(f"{combo.currentText()} · 数量为全库录像数")
        if choice == "favorites":
            self.archive_status.setText(f"全库收藏 · {favorites} 段 · 收藏副本不受自动缓存清理影响。"
                                        if favorites else "收藏夹还没有片段。点封面右上角的 ♡，保存一份不会自动过期的收藏。")
        else:
            counts = record_breakdown((g.match_id for g in groups), groups)
            self.archive_status.setText(f"全库合计 · {counts} · {total} 段存档 · {favorites} 段收藏"
                                        if groups else "还没有已保存片段。自动保存完成后会出现在这里；历史记录也会在重新打开后保留。")
        return None

    def _death_report(self, group):
        history = self.overview_history
        if not group or not history:
            return None
        mid = group.match_id
        if self.connected and self.current_match == mid and mid not in history.ended:
            return None
        full = next((e for e in group.clips if e.available and e.clip.kind == "full_match"), None)
        if full is None or not any(e.available and e.clip.kind != "full_match" for e in group.clips):
            return None
        sampled = history.analyses.get(mid, {})
        if sampled.get("players") and sampled.get("source_epoch") == full.clip.source_epoch:
            return None
        stamp = next((s for s in self._media_stamp if s[0] == str(full.path)), None)
        scope = (self.directory, full.clip, stamp, history.events.get(mid), history.story_signals.get(mid),
                 history.analyses.get(mid), history.attributions.get(mid))
        saved_scope, report = self._death_reports.get(mid, (None, None))
        if saved_scope != scope:
            # Keep the selected opponent filter usable while corrections for the same recording load.
            if not saved_scope or saved_scope[:3] != scope[:3]:
                report = None
            self._death_reports[mid] = (scope, report)
            job = _ReadMatchups(group, history, scope)
            job.signals.loaded.connect(self._matchups_loaded)
            QThreadPool.globalInstance().start(job)
        return report

    def _matchups_loaded(self, mid, scope, report):
        if self._closed or self._death_reports.get(mid, (None,))[0] is not scope or report is None:
            return
        self._death_reports[mid] = (scope, report)
        if mid == self.matches.currentData():
            if str(self.library_filter.currentData()).startswith("death:"):
                self._show_match()
            else:
                groups = self._visible_groups()
                self._sync_clip_filter(groups, next((g for g in groups if g.match_id == mid), None))

    def _sort_cards(self):
        if self._sync_card_order():
            self._layout_covers(reveal_selected=True)

    def _sync_card_order(self):
        mode = self.sort_actions.checkedAction().data()
        headings, counts = {}, Counter()
        for index in range(self.cards.count()):
            item = self.cards.item(index)
            if isinstance(item, _ReplaySectionItem):
                headings[item.kind] = item
            else:
                kind = item.set_order(self.entries[item.data(Qt.ItemDataRole.UserRole)], mode)
                if kind:
                    counts[kind] += 1
        sections_changed = headings.keys() != counts.keys()
        for kind in headings.keys() - counts.keys():
            self.cards.takeItem(self.cards.row(headings[kind]))
        for kind, count in counts.items():
            heading = headings.get(kind)
            if heading is None:
                heading = _ReplaySectionItem(kind, self.cards)
            heading.set_count(count)
        order = [self.cards.item(i).sort_key for i in range(self.cards.count())]
        if order != sorted(order):
            self.cards.sortItems()
        return sections_changed

    def _show_match(self, _index=None):
        previous = self.selected.clip_id if self.selected else None
        old_match = self._review_location[0]
        old_timeline = self.timeline
        self.cards.blockSignals(True)
        rows = (self.cards.item(i) for i in range(self.cards.count()))
        items = {item.data(Qt.ItemDataRole.UserRole): item for item in rows if not isinstance(item, _ReplaySectionItem)}
        remaining = set(items)
        initial_ids = set(items)
        groups = self._visible_groups()
        group = next((group for group in groups if group.match_id == self.matches.currentData()), None)
        filtered_ids = self._sync_clip_filter(groups, group)
        self.timeline = MatchTimeline.for_group(group, self.overview_history, entries=group.clips if group else ())
        self.photo_menu.clear()
        for index, (at, key) in enumerate(self.timeline.photo_marks, 1):
            self.photo_menu.addAction(f"{index:02d} · {_time(at)}", lambda checked=False, key=key: self._open_photo(key))
        self.photo_menu.menuAction().setVisible(bool(self.timeline.photos))
        candidates = []
        favorites_only = self.library_filter.currentData() == "favorites"
        compact, cover_w, _, item_size, _ = self._card_metrics()
        for number, entry in enumerate(group.clips if group else (), 1):
            if (favorites_only and not entry.favorite) or (filtered_ids is not None and entry.clip_id not in filtered_ids):
                continue
            candidates.append(entry)
            item = items.get(entry.clip_id)
            remaining.discard(entry.clip_id)
            busy = entry.clip_id in self._favorite_pending
            if item is None:
                item = items[entry.clip_id] = _ReplayListItem(number)
                item.setData(Qt.ItemDataRole.UserRole, entry.clip_id)
                item.setSizeHint(item_size)
                self.cards.addItem(item)
                card = _ReplayCard(entry, number, cover_width=cover_w)
                card.set_compact(compact)
                card.selected.connect(self._select_card)
                card.double_clicked.connect(self._clip_double_clicked)
                card.context_requested.connect(self._card_context_menu)
                card.preview_clicked.connect(self._preview_card)
                card.favorite_clicked.connect(self._favorite_clicked)
                self.cards.setItemWidget(item, card)
                self._card_widgets[entry.clip_id] = card
            else:
                card = self._card_widgets[entry.clip_id]
            if item.number != number or card._entry != entry or card._busy != busy:
                item.number = number
                card._caption_text = f"{number:02d}  {entry.title}"
                card.setAccessibleName(entry.title)
                card.preview.setAccessibleName("本地预览：" + entry.title)
                card.set_entry(entry, busy)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{number:02d}  {entry.title}\n{_time(entry.duration_ms)}")
            item.setToolTip(f"{entry.title}\n{entry.path}\n点击选择范围；▶ 本地播放，投放期间另开私密预览。")
        for clip_id in remaining:
            item = items.pop(clip_id)
            self._card_widgets.pop(clip_id)
            self.cards.takeItem(self.cards.row(item))
        sections_changed = self._sync_card_order()
        selected = next((entry for entry in candidates if entry.clip_id == previous), None)
        if selected is None and candidates:
            selected = next((entry for entry in candidates if entry.clip.kind == "full_match"), candidates[0])
        self.selected = selected
        current = self.cards.currentItem()
        if selected and (current is not items[selected.clip_id] or previous != selected.clip_id):
            self.cards.setCurrentItem(items[selected.clip_id])
        self._cards_selection_changed()
        self.cards.blockSignals(False)
        if sections_changed or initial_ids != items.keys():
            self._layout_covers()
        if group is None or old_match != group.match_id:
            if old_match and self.showing_broadcast:
                self.monitor_mode.setCurrentIndex(self.monitor_mode.findData("browse"))
            self._local_message = ""
            self._local_in = self._local_out = None
            self._local_loop = False
            if not self.controlling_live:
                self._manual_range_memory = None
            self._load_preview(self.timeline.full or selected)
        else:
            position = self._review_location[1] + round((old_timeline.origin - self.timeline.origin) * 1000)
            position = min(max(0, position), self.timeline.duration_ms)
            refreshed = next((item for item in self.timeline.entries if item.clip_id == self.preview_clip_id), None)
            if refreshed is None or self._needs_new_source(self.player, self._preview_entry, refreshed):
                source = self.timeline.at(position) or self.timeline.full or selected
                if self._load_preview(source, reset_cursor=False):
                    self._seek_local(position, respect_range=False)
            elif self._browse_gap and self.timeline.at(position):
                self._seek_local(position, respect_range=False)
            elif (not self._browse_gap and old_timeline.local_position(refreshed, self._review_location[1])
                  != self.timeline.local_position(refreshed, position)):
                # A published frame alignment can move this file under the same match-clock cursor.
                span = self.timeline.span(refreshed)
                source = refreshed if span.start_ms <= position < span.end_ms else None
                self._preview_entry = refreshed
                self._seek_local(position, entry=source, respect_range=False)
            else:
                if self._preview_entry.path == refreshed.path:
                    self._preview_entry = refreshed
                self._remember_review_position(position)
        self._selection_text()
        self._update_axis()
        self._update_controls()

    @property
    def selected_clip_id(self):
        return self.selected.clip_id if self.selected else ""

    def set_preview_gate(self, callback):
        """Reserve the next clip before changing the local player's file."""
        self._preview_gate = callback

    @property
    def export_clip_ids(self):
        return {clip_id for _, clip_id in self._export_dialogs.values()}

    def set_export_gate(self, callback):
        self._export_gate = callback

    def open_export(self, kind, *, preferred_scope=None):
        if self._closed or self._storage_busy:
            return
        context = self._scope_context()
        choice = choose_scope(self.scope_choices(), kind=kind, parent=self,
                              selected_key=preferred_scope or ("range" if self._has_local_range() else "selected"))
        if choice is None:
            return
        if context != self._scope_context() or not choice.selectable:
            self.selection_label.setText("选片状态已变化，请重新选择导出范围。")
            return
        entry = choice.entry
        if self._trash_reserved(entry):
            self._message(f"这段录像正在移至{TRASH}，暂时不能导出。")
            return
        protected = self.export_clip_ids | {entry.clip_id}
        if self._export_gate is not None and not self._export_gate(protected):
            self.selection_label.setText("正在整理缓存，请稍后再导出。")
            return
        try:
            from .share_export_dialog import ShareExportDialog
            dialog = ShareExportDialog(entry, kind=kind, parent=self,
                                       initial_range=(choice.start_ms/1000, choice.end_ms/1000))
            self._export_sequence += 1
            token = self._export_sequence
            self._export_dialogs[token] = (dialog, entry.clip_id)
            dialog.finished.connect(lambda _result, token=token: self._export_finished(token))
            self.exports_changed.emit(self.export_clip_ids)
            dialog.show()
            self.selection_label.setText("导出范围 · " + choice.label + " · " + entry.title)
        except Exception as error:
            if self._export_gate is not None:
                self._export_gate(self.export_clip_ids)
            self.selection_label.setText("无法打开导出窗口：" + str(error)[:300])

    def _export_finished(self, token):
        pair = self._export_dialogs.pop(token, None)
        if pair:
            pair[0].deleteLater()
        if self._export_gate is not None:
            self._export_gate(self.export_clip_ids)
        self.exports_changed.emit(self.export_clip_ids)

    def close_exports(self):
        """Cancellation stays asynchronous; leases last until subprocesses exit."""
        for dialog, _ in list(self._export_dialogs.values()):
            dialog.close()
        return not self._export_dialogs

    def _select_card(self, clip_id, modifiers=Qt.KeyboardModifier.NoModifier):
        if self._storage_busy or not clip_id:
            return
        for index in range(self.cards.count()):
            item = self.cards.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == clip_id:
                previous = self.cards.currentRow()
                if modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier):
                    selected = item.isSelected()
                    self.cards.setCurrentItem(item, QItemSelectionModel.SelectionFlag.NoUpdate)
                    item.setSelected(not selected)
                elif modifiers & Qt.KeyboardModifier.ShiftModifier and previous >= 0:
                    self.cards.setCurrentItem(item, QItemSelectionModel.SelectionFlag.NoUpdate)
                    for row in range(min(previous, index), max(previous, index)+1):
                        self.cards.item(row).setSelected(True)
                else:
                    self.cards.setCurrentItem(item, QItemSelectionModel.SelectionFlag.ClearAndSelect)
                self.cards.setFocus(Qt.FocusReason.MouseFocusReason)
                self._cards_selection_changed()
                self._ensure_selected_card_visible()
                return

    def _cards_selection_changed(self):
        selected_ids = {item.data(Qt.ItemDataRole.UserRole) for item in self.cards.selectedItems()}
        for clip_id, card in self._card_widgets.items():
            card.set_selected(clip_id in selected_ids)
        if len(selected_ids) > 1:
            self.selection_label.setText(f"已选 {len(selected_ids)} 段 · 右键可批量移至{TRASH}")
        else:
            self._selection_text()

    def _cards_context_menu(self, point):
        item = self.cards.itemAt(point)
        if item and not isinstance(item, _ReplaySectionItem):
            self._card_context_menu(item.data(Qt.ItemDataRole.UserRole), self.cards.viewport().mapToGlobal(point))

    def _card_context_menu(self, clip_id, global_point):
        item = next((self.cards.item(i) for i in range(self.cards.count())
                     if self.cards.item(i).data(Qt.ItemDataRole.UserRole) == clip_id), None)
        if item is None:
            return
        if not item.isSelected():
            self._select_card(clip_id)
        ids = [item.data(Qt.ItemDataRole.UserRole) for item in self.cards.selectedItems()]
        menu = self._context_menu_for(ids)
        menu.exec(global_point)
        menu.deleteLater()

    def _context_menu_for(self, clip_ids):
        menu = QMenu(self)
        c = theme_colors()
        if len(clip_ids) == 1:
            clip_id = clip_ids[0]
            entry = self.entries.get(clip_id)
            for label, callback in (("转换为 GIF…", lambda: self._context_export(clip_id, "gif")),
                                    ("压缩视频…", lambda: self._context_export(clip_id, "video"))):
                action = menu.addAction(label, callback)
                action.setEnabled(bool(entry and entry.available and not self._storage_busy))
            menu.addSeparator()
            locate = menu.addAction(icon("locate", color=c["text"], size=16, disabled_color=c["disabled"]),
                                    "定位到时间轴", lambda: self._locate_clip(clip_id))
            locate.setEnabled(self._axis().span(entry) is not None)
            reveal = menu.addAction(icon("folder", color=c["text"], size=16, disabled_color=c["disabled"]),
                                    f"在 {FILE_MANAGER} 中显示", lambda: self._reveal_clip(clip_id))
            reveal.setEnabled(bool(entry and entry.available))
            menu.addSeparator()
        action = menu.addAction(icon("trash", color=c["text"], size=16, disabled_color=c["disabled"]),
                                f"移至{TRASH}…（{len(clip_ids)} 段）",
                                lambda: self._confirm_trash(clip_ids))
        action.setEnabled(bool(clip_ids) and not self._trash_jobs and not self._storage_busy)
        return menu

    def _context_export(self, clip_id, kind):
        self._select_card(clip_id)
        self.open_export(kind, preferred_scope="selected")

    def _locate_clip(self, clip_id):
        self._select_card(clip_id)
        self.progress.zoom_to_clip(clip_id)
        self.progress.setFocus(Qt.FocusReason.OtherFocusReason)

    def _reveal_clip(self, clip_id):
        entry = self.entries.get(clip_id)
        if not (entry and entry.available):
            return
        if sys.platform == "win32":
            viewer = QProcess()
            viewer.setProgram(str(Path(os.environ.get("SystemRoot", "C:/Windows")) / "explorer.exe"))
            path = QDir.toNativeSeparators(str(entry.path.resolve()))
            viewer.setNativeArguments(f'/select,"{path}"')
            started = viewer.startDetached()
        elif sys.platform == "darwin":
            started, _ = QProcess.startDetached("/usr/bin/open", ["-R", str(entry.path)])
        else:
            started = QDesktopServices.openUrl(QUrl.fromLocalFile(str(entry.path.parent)))
        if not started:
            self._message(f"无法打开{FILE_MANAGER}，请检查文件是否仍在原位置。")

    @property
    def trash_clip_ids(self):
        return set().union(*(ids for ids, _ in self._trash_reservations.values())) if self._trash_reservations else set()

    @property
    def trash_paths(self):
        return set().union(*(paths for _, paths in self._trash_reservations.values())) if self._trash_reservations else set()

    def set_trash_gate(self, acquire, release):
        self._trash_gate, self._trash_release = acquire, release

    @property
    def trash_busy(self):
        return bool(self._trash_jobs)

    def close_trash(self):
        self._trash_closing = True
        for job in self._trash_jobs.values():
            job.cancelled.set()
        return not self.trash_busy

    def _trash_reserved(self, entry):
        return bool(entry and (entry.clip_id in self.trash_clip_ids or str(entry.path.resolve()) in self.trash_paths))

    def _confirm_trash(self, clip_ids):
        if self._trash_jobs or self._storage_busy or self._trash_closing:
            return
        entries = [self.entries[value] for value in clip_ids if value in self.entries]
        if not entries:
            return
        answer = QMessageBox.question(self, f"移至{TRASH}", f"将所选 {len(entries)} 段录像的原片移至{TRASH}？\n"
                                      "收藏副本会保留。正在播放、投放或导出的文件会受到保护。",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                      QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.trash_recordings(entries)

    def trash_recordings(self, entries):
        """Both library and storage manager use the same prepare / reserve / commit flow."""
        if not entries or self._trash_jobs or self._storage_busy or self._trash_closing:
            return False
        self._start_trash_job(entries, prepare=True)
        return True

    def _start_trash_job(self, values, *, prepare):
        if self._trash_closing:
            return
        was_busy = self.trash_busy
        self._trash_sequence += 1
        token = self._trash_sequence
        if not prepare:
            self._trash_reservations[token] = (set(values.clip_ids), set(values.paths))
        job = _TrashJob(token, self.directory, values, prepare=prepare)
        self._trash_jobs[token] = job
        if not was_busy:
            self.trash_busy_changed.emit(True)
        job.signals.completed.connect(self._trash_completed)
        job.signals.failed.connect(self._trash_failed)
        job.signals.finished.connect(self._trash_finished)
        self.favorite_status.setText("正在检查所选录像…" if prepare else f"正在移至{TRASH}…")
        self.favorite_status.show()
        QThreadPool.globalInstance().start(job)

    def _trash_completed(self, token, result):
        job = self._trash_jobs.get(token)
        if not job or self._closed or self._trash_closing or job.directory != self.directory:
            return
        if job.prepare:
            if not result.items:
                self._trash_report(result.results)
                return
            if (self._preview_entry and str(self._preview_entry.path.resolve()) in result.paths
                    and self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState):
                self._load_preview(None)
                self.monitor_caption.setText("本地画面 · 已停止所选录像")
                self._update_axis()
                self._update_controls()
            if (self._private_entry and str(self._private_entry.path.resolve()) in result.paths
                    and self.private_player.playbackState() != QMediaPlayer.PlaybackState.PlayingState):
                self._close_private_preview()
                self.preview_window.hide()
            protected = self.export_clip_ids | ({self.preview_clip_id} if self.preview_clip_id else set()) | ({self.private_preview_clip_id} if self.private_preview_clip_id else set())
            protected_paths = {str(self.entries[value].path.resolve()) for value in protected if value in self.entries}
            if (protected & result.clip_ids or protected_paths & result.paths or self.review.get("clip_id") in result.clip_ids
                    or self._trash_gate is not None and self._trash_gate(set(result.clip_ids), set(result.paths)) is False):
                self.favorite_status.setText("这些录像仍被播放、投放或导出使用；请先停止使用后重试。")
                return
            self._start_trash_job(result, prepare=False)
        else:
            self._trash_report(result)
            self._refresh_pending = True

    def _trash_report(self, results):
        moved = sum(bool(result.moved) for result in results)
        kept = sum(bool(result.moved and result.favorite_kept) for result in results)
        failed = [result.reason for result in results if not result.moved]
        self.favorite_status.setText(f"已将 {moved} 段原片移至{TRASH}。" + (f"{kept} 段收藏副本仍保留。" if kept else "")
                                     + ("未处理：" + "；".join(dict.fromkeys(failed)) if failed else ""))
        self.favorite_status.show()

    def _trash_failed(self, token, message):
        if not self._closed:
            self.favorite_status.setText(f"移至{TRASH}未完成：" + message)
            self.favorite_status.show()

    def _trash_finished(self, token):
        self._trash_jobs.pop(token, None)
        reservation = self._trash_reservations.pop(token, None)
        if reservation and self._trash_release:
            self._trash_release(*reservation)
        if not self.trash_busy:
            self.trash_busy_changed.emit(False)
            if self._close_pending:
                QTimer.singleShot(0, self.close)
        if self._refresh_pending and not self._loading and not self._closed:
            self._refresh_pending = False
            self.refresh_library()

    def _select_item(self, item, _previous=None):
        if self._storage_busy:
            self.cards.blockSignals(True)
            self.cards.setCurrentItem(_previous)
            self.cards.blockSignals(False)
            return
        self.selected = self.entries.get(item.data(Qt.ItemDataRole.UserRole)) if item else None
        self._cards_selection_changed()
        self._ensure_selected_card_visible()
        if not self._preview_entry and self.selected:
            self._load_preview(self.timeline.full or self.selected)
        if self._local_loop and not self._viewing_broadcast:
            self._choose_loop_mode(self._preferred_loop_mode())
        self._selection_text()
        self._update_axis()
        self._update_controls()

    def _thumbnail(self, token: int, clip_id: str, path: str):
        if self._closed or token != self._generation or clip_id not in self.entries:
            return
        if self.entries[clip_id].thumbnail_path == Path(path):
            return
        self.entries[clip_id].thumbnail_path = Path(path)
        if self._preview_entry and self._preview_entry.clip_id == clip_id:
            self.poster.set_cover(Path(path))
        if self._private_entry and self._private_entry.clip_id == clip_id:
            self.private_poster.set_cover(Path(path))
        card = self._card_widgets.get(clip_id)
        if card:
            card.set_cover(path)

    def _favorite_clicked(self, clip_id):
        entry = self.entries.get(clip_id)
        if (self._closed or not entry or clip_id in self._favorite_pending
                or not (entry.available or entry.favorite)):
            return
        self._favorite_sequence += 1
        token = self._favorite_sequence
        job = _FavoriteJob(token, self.directory, entry, self.favorites_dir, not entry.favorite)
        self._favorite_jobs[token] = job
        self._favorite_pending.add(clip_id)
        if clip_id in self._card_widgets:
            self._card_widgets[clip_id].set_entry(entry, busy=True)
        job.signals.completed.connect(self._favorite_completed)
        job.signals.failed.connect(self._favorite_failed)
        job.signals.finished.connect(self._favorite_finished)
        QThreadPool.globalInstance().start(job)

    def _favorite_completed(self, token, result):
        job = self._favorite_jobs.get(token)
        if self._closed or not job or job.directory != self.directory:
            return
        self._refresh_pending = True

    def _favorite_failed(self, token, message):
        job = self._favorite_jobs.get(token)
        if self._closed or not job or job.directory != self.directory:
            return
        self.favorite_status.setText("收藏操作未完成：" + message)
        self.favorite_status.show()

    def _favorite_finished(self, token):
        job = self._favorite_jobs.pop(token, None)
        if not job:
            return
        self._favorite_pending.discard(job.entry.clip_id)
        if self._closed or job.directory != self.directory:
            return
        entry = self.entries.get(job.entry.clip_id)
        card = self._card_widgets.get(job.entry.clip_id)
        if entry and card:
            card.set_entry(entry)
        if self._refresh_pending and not self._loading:
            self._refresh_pending = False
            self.refresh_library()

    def _failed(self, token, message):
        if token == self._generation:
            self.archive_status.setText("回放资料库暂时无法读取：" + message)

    def _finished(self, token):
        self._jobs.pop(token, None)
        if token == self._generation:
            self._loading = False
            if self._refresh_pending and not self._closed:
                self._refresh_pending = False
                self.refresh_library()

    def set_connected(self, connected: bool):
        self.connected = bool(connected)
        if not self.connected:
            self._storage_busy = False
            self._review_preparing = self._command_pending = False
            self._pending_revision = self._pending_message = self._pending_loop = None
            self._entry_allowed = False
            self._seek_context = None
            self.review = {"active": False, "revision": self.review.get("revision", 0)}
            self._stop_key_seek()
            self._receive_monitor({})
            self.broadcast_status.setText("已断开 OBS。整局时间轴与本地预览仍可使用。")
        self._update_axis()
        self._update_controls()

    def set_state(self, snapshot: dict):
        self.connected = bool(snapshot.get("connected", self.connected))
        changed_match = self.current_match != snapshot.get("match_id")
        self.current_match = snapshot.get("match_id")
        previous_review = self.review
        self.review = dict(snapshot.get("review") or {})
        if self.controlling_live:
            new_clip = self.review.get("clip_id") != previous_review.get("clip_id")
            range_changed = any(self.review.get(key) != previous_review.get(key)
                                for key in ("range_in_ms", "range_out_ms", "loop_mode"))
            mode = self.review.get("loop_mode", "range")
            # Cast subranges and explicit edits are manual intent, including
            # casting another range of the same file. Clip-loop bounds are not.
            if (new_clip or range_changed) and (mode == "range" or mode == "whole" and not self.review.get("loop")):
                self._manual_range_memory = (self._range_memory_context(), *self._range_values())
            elif new_clip:
                self._manual_range_memory = None
        self._review_preparing = bool(snapshot.get("review_preparing"))
        self._storage_busy = bool(snapshot.get("storage_busy"))
        self._runtime_mode = snapshot.get("mode", "observe")
        self._phase = snapshot.get("phase", "unknown")
        self._receive_monitor(snapshot)
        recording = snapshot.get("full_recording") or {}
        self.recording_status.setText(recording.get("message", ""))
        self.recording_status.setVisible(bool(recording.get("message")))
        self._control_generation = snapshot.get("generation")
        if self._range_drag_context is not None and self._range_drag_context != self._range_context():
            self.progress.cancel_range_drag()
            self._range_drag_context = None
        self._entry_allowed = (bool(snapshot.get("input_reliable"))
                               and self._phase not in {"in_match", "starting"}
                               and not snapshot.get("next_match_pending")
                               and not snapshot.get("pending_saves")
                               and not snapshot.get("save_inflight"))
        loop_confirmed = (self._pending_loop is not None and isinstance(self.review.get("loop"), bool)
                          and self.review["loop"] == self._pending_loop)
        message_changed = (self._pending_message is not None
                           and str(self.review.get("message") or "") != self._pending_message)
        if self.review.get("busy") or (self._command_pending and (
                self._pending_revision is not None and self.review.get("revision", 0) != self._pending_revision
                or loop_confirmed or message_changed)):
            self._command_pending = False
            self._pending_revision = None
            self._pending_message = self._pending_loop = None
        self._update_axis()
        entry = self.entries.get(self.review.get("clip_id"))
        if self._review_preparing:
            self.broadcast_status.setText("正在准备投放所选片段…" if snapshot.get("review_direct_preparing")
                                          else "正在准备手动回放等待页…")
        elif self.review.get("active"):
            text = ("等待选片 · 选择并本地确认后再投放。" if self.review.get("waiting") else
                    (entry.title if entry else "正在投放片段"))
            self.broadcast_status.setText(self.review.get("message") or text)
        else:
            self.broadcast_status.setText(self.review.get("message") or "尚未投放。浏览回放资料库不会改变直播画面。")
        if changed_match:
            for i, group in enumerate(self._visible_groups()):
                prefix = self._group_prefix(group)
                label = f"{prefix} · {group.label}"
                self.matches.setItemText(i, label)
                self.matches.setItemData(i, label, Qt.ItemDataRole.ToolTipRole)
            self.matches.setToolTip(self.matches.currentText())
            self.match_choices_changed.emit()
        if self._key_context is not None and self._key_context != self._keyboard_context():
            self._stop_key_seek()
        self._update_controls()
        self._flush_key_seek()

    def _update_controls(self):
        active = bool(self.review.get("active"))
        busy = bool(self.review.get("busy")) or self._command_pending or self._review_preparing
        stage = self.review.get("stage") or ("waiting" if self.review.get("waiting") else "playing")
        available = bool(self.selected and self.selected.available)
        self.open_button.setEnabled(self.connected and not active and not busy and not self._storage_busy)
        self.cancel_button.setEnabled(self.connected and (active or self._review_preparing))
        self.cancel_button.setText("取消准备" if self._review_preparing else "结束投放")
        can_cast = stage in {"waiting", "playing", "paused"} if active else self._entry_allowed
        self.cast_button.setEnabled(self.connected and available and not busy and can_cast and not self._storage_busy)
        if self.matches.isEnabled() == self._storage_busy:
            self.matches.setEnabled(not self._storage_busy)
            self.match_choices_changed.emit()
        self.library_filter.setEnabled(not self._storage_busy)
        self.cards.setToolTip("正在整理过期缓存，完成后可选择新片段。" if self._storage_busy else
                              "精选数字表示播放顺序。双击跳转时间轴；封面播放键仅作本地预览，右键可导出或删除。")
        if self._storage_busy:
            self.cast_button.setToolTip("正在整理过期缓存，请稍候。")
        elif not self.connected:
            self.cast_button.setToolTip("请先点「只识别画面」连接 OBS。本地预览随时可用。")
        elif not active and not self._entry_allowed:
            self.cast_button.setToolTip("请在结算后或大厅、画面识别正常且片段保存完成后投放。")
        else:
            self.cast_button.setToolTip("确认后经墨汁转场投放；不必先点开始选片。")
        local_available = bool(self._preview_entry and self._preview_entry.available and not self._browse_gap)
        self.local_sound.setEnabled(local_available and not self._viewing_broadcast)
        self.analyze_button.setEnabled(self.analysis_moment() is not None)
        self.gif_button.setEnabled((available or local_available) and not self._storage_busy)
        self.compress_button.setEnabled((available or local_available) and not self._storage_busy)
        ready = self._axis_ready()
        for widget in (self.progress, self.play_button, self.speed, self.speed_button, self.loop, self.loop_button,
                       self.in_button, self.out_button):
            widget.setEnabled(ready)
        if self.timeline.duration_ms and not self._storage_busy and not self._viewing_broadcast:
            self.progress.setEnabled(True)
        if not self._viewing_broadcast:
            self.play_button.setEnabled(local_available)
        self.play_button.setFixedSize(40, 40)
        self.play_button.setIcon(icon(self.play_button.property("replayIconName") or "play",
                                      color=self._play_icon_color()))
        self.play_button.update()
        self.previous_button.setEnabled(ready and self._neighbor_clip(-1) is not None)
        self.next_button.setEnabled(ready and self._neighbor_clip(1) is not None)
        self.reset_zoom_button.setEnabled(bool(self._axis().entries))
        self.clear_range_button.setEnabled(ready and self._has_local_range())
        for shortcut in self.range_shortcuts:
            shortcut.setEnabled(ready)

    def _emit(self, name: str, **payload):
        if not self.connected:
            return
        if name not in {"review_open", "review_cast_direct"}:
            payload["revision"] = self.review.get("revision", 0)
        if name != "review_cancel":
            self._command_pending = True
            self._pending_revision = self.review.get("revision", 0)
            self._pending_message = str(self.review.get("message") or "")
            self._pending_loop = payload.get("enabled") if name == "review_loop" else None
            self._command_sequence += 1
            sequence = self._command_sequence
            self._update_controls()
            QTimer.singleShot(750, lambda: self._release_command_pending(sequence))
        self.command_requested.emit(name, payload)

    def _release_command_pending(self, sequence=None):
        if sequence is not None and sequence != self._command_sequence:
            return
        self._command_pending = False
        self._pending_revision = None
        self._pending_message = self._pending_loop = None
        self._update_controls()
        self._flush_key_seek()

    def _group_prefix(self, group):
        if group.match_id.startswith("free-"):
            return "自由操作"
        if group.match_id == self.current_match:
            return "当前局"
        previous = next((item for item in self.groups if item.match_id != self.current_match
                         and not item.match_id.startswith("free-")), None)
        return "上一局" if previous and group.match_id == previous.match_id else "更早对局"

    def _transport(self, name: str, **payload):
        if (not self.connected or not self.review.get("active") or not self.review.get("transport_ready")
                or self.review.get("busy") or self._command_pending or self._review_preparing or self._storage_busy):
            return
        self._emit(name, clip_id=self.review.get("clip_id"), **payload)

    def _range_values(self):
        if self.controlling_live:
            entry, axis = self._live_entry(), self._axis()
            start, end = self.review.get("range_in_ms"), self.review.get("range_out_ms")
            return (axis.global_position(entry, start) if start is not None else None,
                    axis.global_position(entry, end) if end is not None else None)
        return self._local_in, self._local_out

    def _update_range_display(self):
        start, end = self._range_values()
        duration = self.progress.maximum()
        self.progress.set_selection(start, end)
        span = self._axis().span(self._live_entry()) if self.controlling_live else None
        first = start if start is not None else span.start_ms if span else 0
        last = end if end is not None else span.end_ms if span else duration
        tenths = (start is not None and end is not None
                  and (end - start < 3000 or start // 1000 == end // 1000))
        self.in_button.setText(_compact_time(start, tenths=tenths) if start is not None else "入点")
        self.out_button.setText(_compact_time(end, tenths=tenths) if end is not None else "出点")
        self.in_button.setAccessibleName(
            f"清除入点：{_compact_time(start, tenths=tenths)}" if start is not None else "设置入点"
        )
        self.out_button.setAccessibleName(
            f"清除出点：{_compact_time(end, tenths=tenths)}" if end is not None else "设置出点"
        )
        self.in_button.setToolTip(
            f"入点 {_precise_time(start)}；点击清除，键盘 I 可重设。" if start is not None
            else "以当前已确认的播放位置设入点；键盘 I 也可设置。")
        self.out_button.setToolTip(
            f"出点 {_precise_time(end)}；点击清除，键盘 O 可重设。" if end is not None
            else "以当前已确认的播放位置设出点；键盘 O 也可设置。")
        for button, active in ((self.in_button, start is not None), (self.out_button, end is not None)):
            if button.property("ioActive") != active:
                button.setProperty("ioActive", active)
                button.style().unpolish(button)
                button.style().polish(button)
                button.update()
        marked = start is not None or end is not None
        self.loop.setText("循环所选范围" if marked else "循环播放")
        self.clear_range_button.setVisible(marked)
        if marked:
            span_secs = max(0., (last - first) / 1000)
            if start is not None and end is not None:
                self.range_label.setText(f"{span_secs:.1f} 秒")
            elif start is not None:
                self.range_label.setText(f"至末尾 · {span_secs:.1f} 秒")
            else:
                self.range_label.setText(f"自开头 · {span_secs:.1f} 秒")
            self.range_label.setToolTip(f"范围 {_precise_time(first)} → {_precise_time(last)}（{span_secs:.3f} 秒）")
            self.range_label.show()
        else:
            self.range_label.setText("")
            self.range_label.setToolTip("")
            self.range_label.hide()

    def _current_boundary(self, boundary, *, toggle):
        start, end = self._range_values()
        position = self.progress.value()
        if boundary == "in":
            start = None if toggle and start is not None else position
        else:
            end = None if toggle and end is not None else position
        self._set_range(start, end)

    def _range_middle_clicked(self, position, hit=""):
        start, end = self._range_values()
        if hit == "in":
            start = None
        elif hit == "out":
            end = None
        elif start is None:
            start = position
            if end is not None and start > end:
                start, end = end, start
        elif end is None:
            start, end = sorted((start, position))
        else:
            self._message("已有入点和出点；中键点任一标记可清除，再设置新位置。")
            return
        self._set_range(start, end)

    def _set_range(self, start, end):
        duration = self.progress.maximum()
        first, last = start if start is not None else 0, end if end is not None else duration
        if not 0 <= first < last <= duration or last-first < 250:
            self._message("入点需早于出点，范围至少保留 0.25 秒。可先清除边界再重新设置。")
            return
        if self.controlling_live:
            entry, axis = self._live_entry(), self._axis()
            left = axis.local_position(entry, start) if start is not None else None
            right = axis.local_position(entry, end) if end is not None else None
            clip_duration = int(self.review.get("duration_ms") or 0)
            if left is not None and not 0 <= left <= clip_duration or right is not None and not 0 <= right <= clip_duration:
                self._message("入出点必须位于当前 OBS 投放片段内。")
                return
            self._manual_range_memory = (self._range_memory_context(), start, end)
            if self.review.get("loop"):
                mode = self._preferred_loop_mode()
                # Clearing I/O while browsing another file must still clear
                # the live bounds; never swap that other file onto the output.
                if mode == "clip" and self._clip_loop_bounds() is None:
                    mode = "whole"
                self._choose_loop_mode(mode)
            else:
                self._transport("review_range", in_ms=left, out_ms=right)
        else:
            self._manual_range_memory = (self._range_memory_context(), start, end)
            self._local_message = ""
            if self._local_loop:
                self._local_loop_mode = "range" if start is not None or end is not None else "whole"
            if start is None and end is None:
                self._local_in = self._local_out = None
            else:
                self._local_in, self._local_out = start, end
                if self.timeline.covering(first, last) is None:
                    self._local_loop = False
                    self.loop.setChecked(False)
                    self._message("已标记范围，但其中有未保存画面；缩小范围后才能循环、导出或投放。")
            if self._local_loop:
                self._choose_loop_mode(self._preferred_loop_mode())
            else:
                self._prepare_local_range()
            self._update_axis()
            self._update_controls()

    def _range_context(self):
        if self._viewing_broadcast:
            return self._scope_context(), self._cast_context()
        return self._drag_context(), self.selected_clip_id, self._local_in, self._local_out

    def _range_drag_started(self):
        self._range_drag_context = self._range_context()

    def _range_drag_finished(self, start, end):
        if self._range_drag_context == self._range_context() and self._axis_ready():
            self._set_range(start, end)
        else:
            self.progress.cancel_range_drag()
            self._update_range_display()
        self._range_drag_context = None

    def _drag_context(self):
        if self._viewing_broadcast:
            return ("live", self.review.get("revision", 0), self.review.get("clip_id"), self.matches.currentData())
        return ("local", self.matches.currentData(), self.timeline.origin)

    def _seek_started(self):
        self._seek_context = self._drag_context()
        self._scrub_cast(self.progress.value())

    def _scrub_cast(self, value):
        if (self.progress.isSliderDown() and self.controlling_live and self._seek_context
                and self.local_view.currentWidget() is self.cast_video
                and self.cast_video.key and self.cast_video.key[0] == self.review.get("clip_id")):
            position = self._axis().local_position(self._live_entry(), value)
            self.cast_video.scrub(self._bounded_seek(position))

    def _seek_released(self):
        serial = None
        local_clock = not self._viewing_broadcast and self.timeline.duration_ms > 0 and not self._storage_busy
        if self._seek_context == self._drag_context() and (self._axis_ready() or local_clock):
            if self.controlling_live:
                position = self._axis().local_position(self._live_entry(), self.progress.value())
                duration = int(self.review.get("duration_ms") or 0)
                if not 0 <= position <= duration:
                    self._message("此处不在当前投放片段内。选择对应封面后可重新投放。")
                    self._update_axis()
                else:
                    serial = self.review.get("seek_serial", 0)
                    self._transport("review_seek", position_ms=self._bounded_seek(position))
            else:
                self._seek_local(self.progress.value())
        else:
            self._update_axis()
        self._seek_context = None
        if self.cast_video.scrub_ms is not None:
            self.cast_video.release(serial)

    def _seek_delta(self, delta: int):
        if self.controlling_live:
            position = int(self.review.get("position_ms") or 0)+delta
            self._transport("review_seek", position_ms=self._bounded_seek(position))
        else:
            position = self._review_location[1] + delta
            self._seek_local(max(0, min(position, max(0, self.timeline.duration_ms-1))))

    def _bounded_seek(self, position):
        duration = int(self.review.get("duration_ms") or 0)
        start, end = self.review.get("range_in_ms"), self.review.get("range_out_ms")
        if start is None and end is None:
            return max(0, min(int(position), duration))
        lower, upper = int(start or 0), int(duration if end is None else end)
        return max(lower, min(int(position), max(lower, upper - 100)))

    def confirm_cast(self):
        if not self.cast_button.isEnabled():
            return
        context = self._cast_context(), self._scope_context()
        choice = choose_scope(self.scope_choices(), kind="cast", parent=self,
                              selected_key="range" if self._has_local_range() else "selected")
        if choice is None:
            return
        if context != (self._cast_context(), self._scope_context()) or not self.cast_button.isEnabled() or not choice.selectable:
            self._message("播放状态已变化，本次投放已取消，请重新选择。")
            return
        self.player.pause()
        self.monitor_mode.setCurrentIndex(self.monitor_mode.findData(self._preferred_monitor_mode))
        payload = {"clip_id": choice.entry.clip_id}
        if choice.start_ms or choice.end_ms != choice.entry.duration_ms:
            payload.update(in_ms=choice.start_ms, out_ms=choice.end_ms)
        command = "review_cast" if self.review.get("active") else "review_cast_direct"
        self._emit(command, **payload)
        self.broadcast_status.setText("正在准备投放 · " + choice.label)
        self.selection_label.setText("正在准备投放 · " + choice.label + " · " + choice.entry.title)
        self.cast_button.setEnabled(False)

    def _cast_context(self):
        return (self.connected, bool(self.review.get("active")), self.review.get("revision", 0),
                self.current_match, self._phase, self._control_generation, self._storage_busy)

    def _local_play(self):
        if self._browse_gap:
            return
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        elif self._preview_entry and self._preview_entry.available:
            if not self._prepare_local_range():
                return
            self.player.play()

    def _local_play_state(self, state):
        if state == QMediaPlayer.PlaybackState.StoppedState and not self._viewing_broadcast:
            self.local_view.setCurrentWidget(self.poster)
        if not self.controlling_live:
            self._update_axis()

    def _local_video_frame(self, frame):
        if frame.isValid() and not self._viewing_broadcast and not self._browse_gap:
            self.local_view.setCurrentWidget(self.video)

    def _local_position(self, value):
        if not self._viewing_broadcast:
            self._enforce_local_range()
            if (not self._closed and self.isVisible() and self._local_seek_pending is None and not self._browse_gap
                    and self._preview_entry and self._preview_entry.match_id == self.matches.currentData()
                    and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState):
                self._remember_review_position(self.timeline.global_position(self._preview_entry, self.player.position()))
            self._update_axis()

    def _enforce_local_range(self):
        if (self._closed or not self.isVisible() or self._viewing_broadcast or self._local_range_adjusting
                or self._local_seek_pending is not None or self._preview_entry is None
                or self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState
                or self._local_in is None and self._local_out is None):
            return
        first, last = self._local_bounds()
        position = self.timeline.global_position(self._preview_entry, self.player.position())
        if position < first or position >= last:
            self._local_range_adjusting = True
            try:
                if position < first or self._local_loop:
                    self._seek_local(first)
                else:
                    self.player.pause()
                    local_end = self.timeline.local_position(self._preview_entry, last)
                    self.player.setPosition(min(local_end, max(0, self.player.duration()-1)))
            finally:
                self._local_range_adjusting = False

    def _local_duration(self, value):
        if (value > 0 and self.player.isSeekable() and self._local_seek_pending is not None
                and self.player.mediaStatus() != QMediaPlayer.MediaStatus.LoadingMedia):
            target, self._local_seek_pending = self._local_seek_pending, None
            self.player.setPosition(min(target, max(0, value-1)))
        self._local_position(self.player.position())

    def shutdown(self):
        if self._sound_save.isActive():
            self._save_cover_width()
        if self._closed:
            return
        self._closed = True
        self.cast_video.clear()
        self._set_obs_frames(False)
        self._stop_key_seek()
        self._range_poll.stop()
        app = QApplication.instance()
        app.focusChanged.disconnect(self._watch_focused_control)
        app.applicationStateChanged.disconnect(self._application_state_changed)
        self._poll.stop()
        for job in self._jobs.values():
            job.cancelled.set()
        self.player.stop()
        self.player.setSource(QUrl())
        self._close_private_preview()
        self.preview_window.hide()
        self._preview_entry = None
        self.selected = None
        self.selection_changed.emit("")

    def closeEvent(self, event):
        exports_ready = self.close_exports()
        trash_ready = self.close_trash()
        if not exports_ready or not trash_ready:
            self._close_pending = True
            event.ignore()
            return
        self.shutdown()
        super().closeEvent(event)
