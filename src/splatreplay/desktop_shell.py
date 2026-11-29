"""Responsive presentation of existing controls; no duplicate runtime or media state."""
import math
import shutil
import time
from pathlib import Path
from PySide6.QtCore import (
    QEvent, QObject, QPointF, QRectF, QRunnable, QSignalBlocker, QSize, QThreadPool, Qt, QTimer, Signal,
)
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QIcon, QImage, QImageReader, QKeySequence, QPainter, QPainterPath,
    QPen, QPixmap, QPolygonF, QRadialGradient, QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QBoxLayout, QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QMenu, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QStyle,
    QStyledItemDelegate, QStyleOptionViewItem, QTabBar, QVBoxLayout, QWidget,
)
from .overview_widgets import MatchFooter
from .room_chrome import _prefers_reduced_motion
from .branding import BrandLockup
from .sidebar_art import SidebarArtwork, sidebar_weapon
from .local_artwork import artwork_image
from .disclosure_indicator import DisclosureIndicator, disclosure_spacer_icon
from .setting_controls import SwitchCheckBox, SwitchIndicator
from .ui_theme import CONTROL_GAP, ROW_GAP, SECTION_GAP, primary_button_styles, theme_colors, watch_theme

COVER = QSize(176, 99)

_ACTIVE_PHASES = {"active", "in_match", "match_active"}
_ENDED_PHASES = {"ended", "match_end"}
_STARTING_PHASES = {"starting", "match_start"}
_PHASE_SHORT = {
    "unknown": "待识别", "lobby": "大厅", "active": "对局中", "in_match": "对局中",
    "match_active": "对局中", "ended": "已结束", "match_end": "已结束",
    "starting": "开场中", "match_start": "开场中",
}
def _recent_match_copy(group, entries):
    full = sum(entry.clip.kind == "full_match" for entry in entries)
    if entries:
        counts = [f"{len(entries) - full} 段回放", f"{full} 段整局录像"]
        if group.photos:
            counts.append(f"{len(group.photos)} 张截图")
    elif group.photos:
        counts = [f"仅截图 · {len(group.photos)} 张"]
    else:
        counts = []
    return group.overview_title or group.label, " · ".join(counts)


def _mix(a, b, t):
    """Blend two theme tokens; keeps tints derived from the palette, never hard-coded."""
    ca, cb = QColor(a), QColor(b)
    return QColor(
        round(ca.red() + (cb.red() - ca.red()) * t),
        round(ca.green() + (cb.green() - ca.green()) * t),
        round(ca.blue() + (cb.blue() - ca.blue()) * t),
    ).name()


def _is_dark(c):
    return QColor(c["window"]).lightness() < 128


class _HeroFrame(QFrame):
    """Two slow expanding ink rings behind the connection badge."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._motion_timer = QTimer(self)
        self._motion_timer.setInterval(50)
        self._motion_timer.timeout.connect(self._advance_ink)
        self._phase = 0.
        self._last_tick = 0.
        self._reduced_motion = False
        self._tone = ""
        self._host_window = None

    def sync_motion(self):
        tone = self.property("tone") or ""
        if tone != self._tone:
            self._tone = tone
            self._phase = 0.
            self._last_tick = time.monotonic()
        self._reduced_motion = _prefers_reduced_motion()
        moving = (self.isVisible() and not self.window().isMinimized() and not self._reduced_motion
                  and (tone != "danger" or self._phase < 1.))
        if moving and not self._motion_timer.isActive():
            self._last_tick = time.monotonic()
            self._motion_timer.start()
        elif not moving:
            self._motion_timer.stop()

    def _advance_ink(self):
        now = time.monotonic()
        elapsed = now - self._last_tick
        self._last_tick = now
        if self._tone == "danger":
            self._phase = min(1., self._phase + elapsed / 1.6)
            if self._phase >= 1.:
                self._motion_timer.stop()
        else:
            self._phase = (self._phase + elapsed / (4.6 if self._tone else 6.8)) % 1.
        self.update(max(0, self.width() - 228), 0, 228, 195)

    def showEvent(self, event):
        super().showEvent(event)
        self._host_window = self.window()
        self._host_window.installEventFilter(self)
        self.sync_motion()

    def hideEvent(self, event):
        self._motion_timer.stop()
        if self._host_window is not None:
            self._host_window.removeEventFilter(self)
            self._host_window = None
        super().hideEvent(event)

    def eventFilter(self, watched, event):
        if watched is self._host_window and event.type() in (QEvent.Type.WindowStateChange, QEvent.Type.WindowActivate):
            self.sync_motion()
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        super().paintEvent(event)
        c = theme_colors()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        clip = QPainterPath()
        clip.addRoundedRect(rect, 19, 19)
        painter.setClipPath(clip)
        primary = QColor(c["danger"] if self._tone == "danger" else c["info"] if self._tone == "info" else c["accent"])
        strength = (.21 if _is_dark(c) else .17) * max(.32, min(1., (rect.width() - 180.) / 180.))
        centre = QPointF(rect.right() - min(rect.width() * .14, 68.), rect.top() + min(rect.height() * .22, 34.))
        radius = min(rect.width() * .34, rect.height() * .95, 152.)
        if self._reduced_motion:
            breath, rings = .5, ((.52, .78),)
        elif self._tone == "danger":
            breath = .35 + .45 * math.exp(-3. * self._phase) * math.sin(math.pi * self._phase)
            rings = ((.35 + .53 * self._phase, 1. - .72 * self._phase),)
        else:
            breath = .5 - .5 * math.cos(math.tau * self._phase)
            rings = tuple((p, math.sin(math.pi * p)) for p in (self._phase, (self._phase + .5) % 1.))

        def tint(alpha):
            color = QColor(primary)
            color.setAlphaF(strength * alpha)
            return color

        pool_radius = radius * (.84 + .16 * breath)
        glow = QRadialGradient(centre, pool_radius)
        glow.setColorAt(0., tint(.85 + .15 * breath))
        glow.setColorAt(.55, tint(.32))
        glow.setColorAt(1., tint(0.))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(centre, pool_radius, pool_radius)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for progress, opacity in rings:
            ripple = radius * (.26 + .74 * progress)
            painter.setPen(QPen(tint(1.55 * opacity), 1.15))
            painter.drawEllipse(centre, ripple, ripple)
        painter.end()


def _glyph(kind, color, size=18, *, trailing=0):
    """Crisp vector glyphs drawn from theme palette at 2x pixel ratio."""
    ratio = 2.0
    pixmap = QPixmap(round((size + trailing) * ratio), round(size * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    col = QColor(color)
    s = float(size)
    if kind == "home":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        g = s * 0.12
        cell = (s - g * 3) / 2.0
        for ix in (0, 1):
            for iy in (0, 1):
                x = g + ix * (cell + g)
                y = g + iy * (cell + g)
                p.drawRoundedRect(QRectF(x, y, cell, cell), 1.8, 1.8)
    elif kind == "vault":
        p.setPen(QPen(col, 1.55))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(s * 0.10, s * 0.18, s * 0.80, s * 0.64), 3.2, 3.2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        path = QPainterPath()
        path.moveTo(s * 0.42, s * 0.36)
        path.lineTo(s * 0.66, s * 0.50)
        path.lineTo(s * 0.42, s * 0.64)
        path.closeSubpath()
        p.drawPath(path)
    elif kind == "analysis":
        p.scale(s / 24.0, s / 24.0)
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.WindingFill)
        path.addRoundedRect(QRectF(2.9, 18.3, 18.2, 1.7), 0.85, 0.85)
        for x, top in ((4.3, 11.2), (10.1, 3.8), (15.9, 8.4)):
            path.addRoundedRect(QRectF(x, top, 3.8, 19.8 - top), 1.1, 1.1)
        p.fillPath(path, col)
    elif kind == "settings":
        p.setPen(QPen(col, 1.55))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(s / 2, s / 2), s * 0.35, s * 0.35)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawEllipse(QPointF(s / 2, s / 2), s * 0.12, s * 0.12)
    elif kind in ("preview_closed", "preview_open"):
        pen = QPen(col, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(s * 0.10, s * 0.14, s * 0.80, s * 0.54), 2.4, 2.4)
        p.drawLine(QPointF(s * 0.50, s * 0.68), QPointF(s * 0.50, s * 0.84))
        p.drawLine(QPointF(s * 0.32, s * 0.84), QPointF(s * 0.68, s * 0.84))
        if kind == "preview_open":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawRoundedRect(QRectF(s * 0.23, s * 0.27, s * 0.54, s * 0.28), 1.2, 1.2)
    elif kind == "check":
        bg = QColor(col)
        bg.setAlpha(38)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawEllipse(QRectF(1.0, 1.0, s - 2.0, s - 2.0))
        p.setPen(QPen(col, 1.65, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        path = QPainterPath()
        path.moveTo(s * 0.29, s * 0.52)
        path.lineTo(s * 0.44, s * 0.67)
        path.lineTo(s * 0.72, s * 0.36)
        p.drawPath(path)
    elif kind == "dot":
        bg = QColor(col)
        bg.setAlpha(44)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawEllipse(QRectF(1.0, 1.0, s - 2.0, s - 2.0))
        p.setBrush(col)
        p.drawEllipse(QPointF(s / 2, s / 2), s * 0.22, s * 0.22)
    elif kind == "ring":
        p.setPen(QPen(col, 1.4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(s / 2, s / 2), s * 0.28, s * 0.28)
    elif kind == "update":
        bg = QColor(col)
        bg.setAlpha(42)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawEllipse(QRectF(1.0, 1.0, s - 2.0, s - 2.0))
        p.setPen(QPen(col, 1.65, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawLine(QPointF(s * 0.50, s * 0.72), QPointF(s * 0.50, s * 0.30))
        head = QPainterPath()
        head.moveTo(s * 0.32, s * 0.46)
        head.lineTo(s * 0.50, s * 0.28)
        head.lineTo(s * 0.68, s * 0.46)
        p.drawPath(head)
    p.end()
    return pixmap


_OBSERVE_TITLE = "只识别画面"
_OBSERVE_DESC = "识别游戏事件，自动保存和场景切换已关闭"


def _storage_limit_bytes(cfg):
    """Return user's managed-cache cap in bytes (0 = unlimited)."""
    return int(cfg.retention_gb * 1024**3)


def _fmt_gb(byte_count):
    return f"{byte_count / 1024**3:.2f}".rstrip("0").rstrip(".") + " GB"


def _fmt_managed(byte_count):
    if byte_count <= 0:
        return "0.00 GB"
    if byte_count < 10 * 1024**2:
        if byte_count < 1024**2:
            return f"{max(1, round(byte_count / 1024))} KB"
        return f"{byte_count / (1024**2):.1f} MB"
    return f"{byte_count / (1024**3):.2f} GB"


class _NavButton(QPushButton):
    """Sidebar/topbar navigation button with a crisp active indicator pill."""

    def __init__(self, text, glyph_kind, parent=None):
        super().__init__(text, parent)
        self._glyph_kind = glyph_kind
        self.setAccessibleName(text)
        self.setAttribute(Qt.WidgetAttribute.WA_LayoutUsesWidgetRect)
        self.setAutoDefault(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setCheckable(True)
        self.setProperty("role", "nav")
        self.setIconSize(QSize(24, 20))
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)

    def refresh_icon(self):
        c = theme_colors()
        color = c["nav_mark"] if self.isChecked() else c["muted"]
        size = self.iconSize()
        self.setIcon(QIcon(_glyph(self._glyph_kind, color, size.height(), trailing=size.width() - size.height())))

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isChecked():
            return
        c = theme_colors()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(c["nav_mark"]))
        if self.property("compact"):
            w = min(24.0, max(14.0, self.width() * 0.34))
            painter.drawRoundedRect(QRectF((self.width() - w) / 2.0, self.height() - 3.0, w, 2.5), 1.25, 1.25)
        else:
            h = min(20.0, max(12.0, self.height() * 0.48))
            painter.drawRoundedRect(QRectF(1.0, (self.height() - h) / 2.0, 3.2, h), 1.6, 1.6)
        painter.end()


class _StatusChip(QWidget):
    """Compact factual telemetry item for the hero bottom strip."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tone = "muted"
        self._kind = "ring"
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(7)
        self._icon = QLabel()
        self._icon.setFixedSize(16, 16)
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._text = QLabel()
        self._text.setProperty("role", "chipText")
        self._text.setWordWrap(False)
        layout.addWidget(self._icon)
        layout.addWidget(self._text)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

    def set_state(self, text, tone="muted", kind="check", tooltip=""):
        changed = (tone != self._tone or kind != self._kind)
        self._tone = tone
        self._kind = kind
        if self._text.text() != text:
            self._text.setText(text)
        if tooltip and self.toolTip() != tooltip:
            self.setToolTip(tooltip)
        elif not tooltip and self.toolTip():
            self.setToolTip("")
        if changed:
            self.refresh_theme()

    def refresh_theme(self):
        c = theme_colors()
        palette = {
            "accent": c["accent"],
            "info": c["info"],
            "warning": c["warning"],
            "danger": c["danger"],
            "muted": c["muted"],
        }
        color = palette.get(self._tone, c["muted"])
        self._icon.setPixmap(_glyph(self._kind, color, 16))
        _set_property(self._text, "tone", self._tone)


class _ActionChip(QPushButton):
    """An overview status with the same link interaction as the storage card."""
    def __init__(self, action, hint):
        super().__init__()
        self.hint = hint
        self._tone, self._kind = "muted", "ring"
        self.setProperty("role", "link")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIconSize(QSize(16, 16))
        self.clicked.connect(action)

    def set_state(self, text, tone="muted", kind="check", tooltip=""):
        self.setText(text)
        self.setAccessibleName(text)
        self.setAccessibleDescription(self.hint)
        self.setToolTip("\n".join(filter(None, (tooltip, self.hint))))
        if (tone, kind) != (self._tone, self._kind) or self.icon().isNull():
            self._tone, self._kind = tone, kind
            self.refresh_theme()

    def refresh_theme(self):
        self.setIcon(QIcon(_glyph(self._kind, theme_colors()[self._tone], 16)))


class _StorageSignals(QObject):
    finished = Signal(object)


class _StorageSummary(QRunnable):
    """Read disk usage and optional managed-cache quota off the UI thread without creating directories."""
    def __init__(self, directory, paths=(), *, data_dir=None, generation=None):
        super().__init__()
        self.directory = Path(directory)
        self.paths = set(paths)
        self.data_dir = data_dir
        self.generation = generation
        self.signals = _StorageSignals()

    def run(self):
        from .storage import managed_cache_bytes, StorageError
        try:
            location = self.directory
            while not location.exists() and location != location.parent:
                location = location.parent
            disk = shutil.disk_usage(location)
            free, total = disk.free, disk.total
        except OSError:
            free = total = None
        if self.data_dir is not None:
            try:
                used = managed_cache_bytes(self.data_dir)
            except (StorageError, OSError):
                used = None
            self.signals.finished.emit((str(self.directory), used, free, total, self.generation))
        else:
            used = 0
            for path in self.paths:
                try:
                    used += Path(path).stat().st_size
                except OSError:
                    continue
            self.signals.finished.emit((str(self.directory), used, free, total))


class _ElidedLabel(QLabel):
    """A single-line value that shortens in the middle instead of widening its card."""
    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(40)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideMiddle, max(1, self.width()))
        painter.drawText(self.rect(), int(self.alignment()), text)


class _HighlightPillLabel(QLabel):
    """Pill badge that prefers one full line and wraps with accurate height only when constrained."""

    _PAD_X = 12
    _PAD_Y = 5
    _BORDER = 1

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setProperty("role", "highlightPill")
        self.setWordWrap(True)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)

    def _chrome_size(self) -> tuple[int, int]:
        margins = self.contentsMargins()
        extra_w = max(margins.left() + margins.right(), (self._PAD_X + self._BORDER) * 2)
        extra_h = max(margins.top() + margins.bottom(), (self._PAD_Y + self._BORDER) * 2)
        return extra_w, extra_h

    def sizeHint(self) -> QSize:
        text = self.text()
        if not text:
            return super().sizeHint()
        fm = self.fontMetrics()
        extra_w, extra_h = self._chrome_size()
        text_w = max(fm.horizontalAdvance(text), fm.boundingRect(text).width())
        return QSize(text_w + extra_w + 4, max(fm.height(), fm.lineSpacing()) + extra_h)

    def minimumSizeHint(self) -> QSize:
        if not self.text():
            return super().minimumSizeHint()
        fm = self.fontMetrics()
        _, extra_h = self._chrome_size()
        return QSize(0, max(fm.height(), fm.lineSpacing()) + extra_h)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        text = self.text()
        if not text or width <= 0:
            return self.sizeHint().height()
        extra_w, extra_h = self._chrome_size()
        avail = max(1, width - extra_w)
        fm = self.fontMetrics()
        text_w = max(fm.horizontalAdvance(text), fm.boundingRect(text).width())
        if text_w + 2 <= avail:
            return max(fm.height(), fm.lineSpacing()) + extra_h
        flags = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap)
        rect = fm.boundingRect(0, 0, avail, 16777215, flags, text)
        return max(rect.height(), fm.height(), fm.lineSpacing()) + extra_h + 2


class _ForwardArrow(QWidget):
    """Mouse-transparent antialiased trailing right-arrow vector icon for action buttons."""

    def __init__(self, button, size=14):
        super().__init__(button)
        self._button = button
        self._hovered = False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedSize(size, size)
        button.installEventFilter(self)

    def eventFilter(self, watched, event):
        if watched is self._button:
            etype = event.type()
            if etype == QEvent.Type.Enter:
                self._hovered = True
                self.update()
            elif etype == QEvent.Type.Leave:
                self._hovered = False
                self.update()
            elif etype in (
                QEvent.Type.EnabledChange,
                QEvent.Type.PaletteChange,
                QEvent.Type.ApplicationPaletteChange,
                QEvent.Type.ThemeChange,
            ):
                self.update()
        return False

    def paintEvent(self, event):
        c = theme_colors()
        if not self._button.isEnabled():
            color = QColor(c["disabled"])
        elif self._hovered:
            color = QColor(c["text"])
        else:
            color = QColor(c["muted"])
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        s = min(self.width(), self.height()) / 14.0
        pen = QPen(color, 1.55, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        cy = self.height() / 2.0
        painter.drawLine(QPointF(2.5 * s, cy), QPointF(11.0 * s, cy))
        painter.drawPolyline(QPolygonF([
            QPointF(7.6 * s, cy - 3.3 * s),
            QPointF(11.1 * s, cy),
            QPointF(7.6 * s, cy + 3.3 * s),
        ]))
        painter.end()


def _has_event_link(value) -> bool:
    if value is None or value is False:
        return False
    if isinstance(value, (str, bytes, dict, list, tuple, set)):
        return bool(value)
    return True


def _event_row_linked(table, row: int) -> bool:
    if row < 0 or row >= table.rowCount():
        return False
    for column in range(table.columnCount()):
        item = table.item(row, column)
        if item is not None and _has_event_link(item.data(Qt.ItemDataRole.UserRole)):
            return True
    return False


class _ChevronButton(QPushButton):
    """Compact icon-only vector chevron button for card pagination."""

    def __init__(self, direction: str, parent=None):
        super().__init__("", parent)
        self._direction = direction
        self._hovered = False
        self.setProperty("role", "pagerNav")
        self.setFixedSize(28, 28)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.EnabledChange:
            self.setCursor(
                Qt.CursorShape.PointingHandCursor if self.isEnabled() else Qt.CursorShape.ArrowCursor
            )
            if not self.isEnabled():
                self._hovered = False
            self.update()
        super().changeEvent(event)

    def paintEvent(self, event):
        c = theme_colors()
        dark = _is_dark(c)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)

        if self.isEnabled():
            if self.isDown():
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(c["raised"]))
                painter.drawRoundedRect(rect, 7.0, 7.0)
            elif self._hovered:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(c["hover"]))
                painter.drawRoundedRect(rect, 7.0, 7.0)

        if self.hasFocus() and self.property("keyboardFocus"):
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(c["accent"]), 2.0))
            painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 7.0, 7.0)

        if not self.isEnabled():
            color = QColor(_mix(c["disabled"], c["surface"], 0.48 if dark else 0.38))
        elif self._hovered or self.isDown():
            color = QColor(c["text"])
        else:
            color = QColor(_mix(c["text"], c["muted"], 0.25))

        pen = QPen(color, 1.75, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        if self._direction == "left":
            pts = [QPointF(cx + 2.1, cy - 4.4), QPointF(cx - 2.3, cy), QPointF(cx + 2.1, cy + 4.4)]
        else:
            pts = [QPointF(cx - 2.1, cy - 4.4), QPointF(cx + 2.3, cy), QPointF(cx - 2.1, cy + 4.4)]
        painter.drawPolyline(QPolygonF(pts))
        painter.end()


class _CoverThumbSignals(QObject):
    finished = Signal(int, str, object)


class _CoverThumbJob(QRunnable):
    """Decode and scale a screenshot cover off the UI thread via QImageReader."""

    def __init__(self, path: str, target: QSize, seq: int, key: str):
        super().__init__()
        self.path = path
        self.target = QSize(target)
        self.seq = seq
        self.key = key
        self.signals = _CoverThumbSignals()

    def run(self):
        try:
            reader = QImageReader(self.path)
            reader.setAutoTransform(True)
            src = reader.size()
            if src.isValid() and src.width() > 0 and src.height() > 0:
                scaled_size = src.scaled(self.target, Qt.AspectRatioMode.KeepAspectRatioByExpanding)
                if scaled_size.isValid() and scaled_size.width() > 0 and scaled_size.height() > 0:
                    reader.setScaledSize(scaled_size)
            image = reader.read()
            if image.isNull():
                self.signals.finished.emit(self.seq, self.key, None)
                return
            if image.size() != self.target:
                scaled = image.scaled(
                    self.target, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                image = scaled.copy(
                    max(0, (scaled.width() - self.target.width()) // 2),
                    max(0, (scaled.height() - self.target.height()) // 2),
                    self.target.width(),
                    self.target.height(),
                )
            self.signals.finished.emit(self.seq, self.key, image)
        except Exception:
            self.signals.finished.emit(self.seq, self.key, None)


class _EventRowDelegate(QStyledItemDelegate):
    """Subtle hover tint and trailing vector chevron for event rows with local vault targets."""

    def __init__(self, table):
        super().__init__(table)
        self._table = table
        self.hover_row = -1

    def paint(self, painter, option, index):
        linked = _event_row_linked(self._table, index.row())
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        c = theme_colors()
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        hovered = linked and index.row() == self.hover_row and not selected
        if hovered:
            painter.save()
            painter.fillRect(opt.rect.adjusted(0, 0, 0, -1), QColor(_mix(c["hover"], c["surface"], 0.42)))
            painter.restore()
        is_last_col = index.column() == self._table.columnCount() - 1
        if linked and is_last_col and opt.text:
            single_line = opt.rect.height() < opt.fontMetrics.lineSpacing() * 2
            if single_line:
                opt.text = opt.fontMetrics.elidedText(
                    opt.text, Qt.TextElideMode.ElideRight, max(1, opt.rect.width() - 44),
                )
        super().paint(painter, opt, index)
        if linked and is_last_col:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            color = QColor(c["accent"] if (selected or hovered) else _mix(c["muted"], c["text"], 0.25))
            pen = QPen(color, 1.55, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            cx = option.rect.right() - 12.0
            cy = option.rect.center().y() + 0.5
            painter.drawPolyline(QPolygonF([
                QPointF(cx - 2.2, cy - 3.8),
                QPointF(cx + 2.0, cy),
                QPointF(cx - 2.2, cy + 3.8),
            ]))
            painter.restore()


class _EventTabBar(QTabBar):
    """Pill tab bar that measures full labels directly so macOS QTabBar never elides readable titles."""

    _PAD_X = 14
    _PAD_Y = 7
    _GAP = 6

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hover_index = -1
        self.setObjectName("eventTabBar")
        self.setDrawBase(False)
        self.setExpanding(False)
        self.setUsesScrollButtons(False)
        self.setElideMode(Qt.TextElideMode.ElideNone)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def _label_font(self, selected: bool) -> QFont:
        font = QFont(self.font())
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.DemiBold if selected else QFont.Weight.Medium)
        return font

    def _pill_rect(self, tab_rect) -> QRectF:
        return QRectF(tab_rect).adjusted(1.0, 1.0, -(self._GAP + 1.0), -1.0)

    def tabSizeHint(self, index: int) -> QSize:
        text = self.tabText(index)
        fm = QFontMetrics(self._label_font(True))
        text_w = fm.horizontalAdvance(text)
        pill_w = max(56, text_w + self._PAD_X * 2 + 4)
        pill_h = max(32, fm.height() + self._PAD_Y * 2 + 2)
        return QSize(pill_w + self._GAP, pill_h)

    def minimumTabSizeHint(self, index: int) -> QSize:
        return self.tabSizeHint(index)

    def _update_hover(self, pos):
        index = self.tabAt(pos)
        if index >= 0 and not self._pill_rect(self.tabRect(index)).contains(QPointF(pos)):
            index = -1
        if index != self._hover_index:
            self._hover_index = index
            self.update()

    def event(self, event):
        etype = event.type()
        if etype in (QEvent.Type.HoverEnter, QEvent.Type.HoverMove):
            self._update_hover(event.position().toPoint())
        elif etype in (QEvent.Type.HoverLeave, QEvent.Type.Leave):
            if self._hover_index != -1:
                self._hover_index = -1
                self.update()
        elif etype in (QEvent.Type.FocusIn, QEvent.Type.FocusOut, QEvent.Type.EnabledChange):
            self.update()
        elif etype in (QEvent.Type.FontChange, QEvent.Type.StyleChange, QEvent.Type.ApplicationFontChange):
            self.updateGeometry()
            self.update()
        return super().event(event)

    def mouseMoveEvent(self, event):
        self._update_hover(event.position().toPoint())
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            index = self.tabAt(pos)
            if index >= 0 and not self._pill_rect(self.tabRect(index)).contains(QPointF(pos)):
                event.ignore()
                return
        super().mousePressEvent(event)

    def paintEvent(self, event):
        c = theme_colors()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        current = self.currentIndex()
        focused = self.hasFocus()
        for index in range(self.count()):
            tab_rect = self.tabRect(index)
            if not tab_rect.isValid():
                continue
            pill = self._pill_rect(tab_rect)
            selected = index == current
            enabled = self.isEnabled() and self.isTabEnabled(index)
            hovered = enabled and index == self._hover_index

            if selected:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(c["nav_bg"]))
                painter.drawRoundedRect(pill, 9.0, 9.0)
            elif hovered:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(c["hover"]))
                painter.drawRoundedRect(pill, 9.0, 9.0)

            if focused and selected and enabled:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor(c["nav_focus"]), 2.0))
                painter.drawRoundedRect(pill, 9.0, 9.0)

            painter.setFont(self._label_font(selected))
            if not enabled:
                ink = c["disabled"]
            elif selected:
                ink = c["nav_ink"]
            elif hovered:
                ink = c["text"]
            else:
                ink = c["muted"]
            painter.setPen(QColor(ink))
            painter.drawText(pill, int(Qt.AlignmentFlag.AlignCenter), self.tabText(index))
        painter.end()


def card(name="surface", cls=QFrame):
    widget = cls()
    widget.setObjectName(name)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(22, 20, 22, 20)
    layout.setSpacing(ROW_GAP)
    return widget, layout


def label(text, role="muted"):
    widget = QLabel(text)
    widget.setProperty("role", role)
    widget.setWordWrap(True)
    return widget


def _divider(name="hairline"):
    line = QFrame()
    line.setObjectName(name)
    line.setFrameShape(QFrame.Shape.HLine)
    line.setFixedHeight(1)
    return line


def _style_table(table):
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setMinimumSectionSize(38)
    table.verticalHeader().setDefaultSectionSize(38)
    table.setShowGrid(False)
    table.setAlternatingRowColors(False)
    table.setFrameShape(QFrame.Shape.NoFrame)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    table.horizontalHeader().setHighlightSections(False)


def _set_property(widget, name, value):
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def _native(sequence):
    return QKeySequence(sequence).toString(QKeySequence.SequenceFormat.NativeText)


class DesktopShell(QObject):
    def __init__(self, window, old_root, overview, event_tabs):
        super().__init__(window)
        self.window = window
        self._narrow = None
        self._compact_hero = None
        self._storage_job = None
        self._storage_at = 0
        self._storage_key = None
        self._storage_key_full = None
        self._storage_seq = 0
        self._storage_snapshot = None
        self._storage_limit_shown = None
        self._recent_cover_key = None
        self._cover_seq = 0
        self._cover_job = None
        self.recent_match_id = None
        self._notice_until = 0
        self._available_update = None
        self._advanced_debug = None
        # Preserve all established widgets, callbacks and enabled-state rules.
        self.root = QWidget()
        self.root.setObjectName("desktopShell")
        font = QFont(window.font())
        font.setPixelSize(14)
        self.root.setFont(font)
        self.outer = QBoxLayout(QBoxLayout.Direction.LeftToRight, self.root)
        self.outer.setContentsMargins(0, 0, 0, 0)
        self.outer.setSpacing(0)

        # Shared navigation sidebar (collapses to a sleek top bar on narrow widths).
        self.nav = QFrame()
        self.nav.setObjectName("navigation")
        self.nav_layout = QBoxLayout(QBoxLayout.Direction.TopToBottom, self.nav)
        self.nav_layout.setContentsMargins(14, 24, 14, 18)
        self.nav_layout.setSpacing(10)

        self.brand_wrap = QWidget()
        self.brand_wrap.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.brand_row = QHBoxLayout(self.brand_wrap)
        self.brand_row.setContentsMargins(4, 0, 4, 0)
        self.brand_row.setSpacing(0)
        self.brand_lockup = BrandLockup(self.brand_wrap)
        self.brand_icon = self.brand_lockup.mark
        self.brand = self.brand_lockup.title
        self.brand_subtitle = self.brand_lockup.subtitle
        self.brand_row.addWidget(self.brand_lockup, 0, Qt.AlignmentFlag.AlignVCenter)
        self.nav_layout.addWidget(self.brand_wrap)
        self.nav_brand_gap = QWidget()
        self.nav_brand_gap.setFixedSize(12, 14)
        self.nav_layout.addWidget(self.nav_brand_gap)

        self.home_button = _NavButton("概览", "home")
        self.vault_button = _NavButton(window.workspace_tabs.tabText(1), "vault")
        self.analysis_button = _NavButton(window.workspace_tabs.tabText(2), "analysis")
        self.page_buttons = (self.home_button, self.vault_button, self.analysis_button)
        self._previous_page = -1
        self._review_page = 0
        self._explicit_cast = False
        self._analysis_target = None
        page_group = QButtonGroup(self.nav)
        page_group.idClicked.connect(self._navigate)
        for index, button in enumerate(self.page_buttons):
            name = button.text().strip()
            window.workspace_tabs.widget(index).setAccessibleName(window.workspace_tabs.tabText(index))
            button.setToolTip(f"{name}（{_native(f'Ctrl+{index+1}')}）")
            button.installEventFilter(self)
            page_group.addButton(button, index)
            self.nav_layout.addWidget(button)
        self.art_slot = QWidget(self.nav)
        self.art_slot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.nav_layout.addWidget(self.art_slot, 1)
        self.sidebar_art = SidebarArtwork(self.nav, self.art_slot)
        # In the compact bar a spacer takes up the slack without adding another control gap.
        self.nav_layout.addStretch(0)
        self._nav_spacer_index = self.nav_layout.count() - 1
        self._sidebar_source = None
        self.nav_divider = _divider("navDivider")
        self.nav_layout.addWidget(self.nav_divider)
        self.update_button = QPushButton("  可用更新")
        self.update_button.setProperty("role", "updateNav")
        self.update_button.setIconSize(QSize(16, 16))
        self.update_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.update_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.update_button.installEventFilter(self)
        self.update_button.clicked.connect(self._open_about)
        self.update_button.hide()
        self.nav_layout.addWidget(self.update_button)
        settings = window.settings_button
        settings.setText("  设置")
        settings.setProperty("role", "nav")
        settings.setIconSize(QSize(17, 17))
        settings.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        settings.setToolTip(f"设置（{_native('Ctrl+,')}）")
        settings.installEventFilter(self)
        self.nav_layout.addWidget(settings)
        self.outer.addWidget(self.nav)

        # Main workspace container.
        self.content = QWidget()
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(34, 24, 34, 18)
        self.content_layout.setSpacing(ROW_GAP)
        self.outer.addWidget(self.content, 1)
        # Keep the controls outside the pages so neither a tab change nor a video
        # handoff unmounts the picker or moves its keyboard focus.
        room, panel = window.analysis_room, window.replay_panel
        self.workspace_heading = room.header
        self.workspace_heading.add_refresh(panel.refresh_button)
        self.workspace_heading.add_page_action(1, panel.analyze_button)
        self.content_layout.addWidget(self.workspace_heading)
        panel._standalone_match_row.hide()
        panel.matches.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.workspace_heading.matchChosen.connect(self._choose_vault_match)
        panel.matches.currentIndexChanged.connect(self._sync_vault_heading)
        panel.match_choices_changed.connect(self._sync_vault_heading)
        panel.matches.currentIndexChanged.connect(lambda _: self.refresh_sidebar_art())
        room.header.matchChosen.connect(lambda _: self.refresh_sidebar_art())
        room.open_vault.connect(lambda: self._navigate(1))
        window.workspace_tabs.tabBar().hide()
        window.workspace_tabs.setObjectName("workspacePages")
        self.content_layout.addWidget(window.workspace_tabs, 1)

        # Replace the large live monitor with a clear status-driven overview.
        old_layout = overview.layout()
        while old_layout.count():
            old_layout.takeAt(0)
        overview_body = QWidget()
        overview_body.setObjectName("overviewBody")
        body = QVBoxLayout(overview_body)
        body.setContentsMargins(0, 0, 4, 8)
        body.setSpacing(SECTION_GAP)

        self.connection_pill = QLabel("OBS 未连接")
        self.connection_pill.setProperty("role", "obsConnection")
        self.connection_pill.setProperty("tone", "muted")
        self.connection_pill.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.connection_pill.setWordWrap(False)
        self.connection_pill.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)

        # Hero focus card: live state first, calm real telemetry, clear actions.
        self.hero, hero_layout = card("hero", cls=_HeroFrame)
        self._hero_layout = hero_layout
        hero_layout.setContentsMargins(28, 24, 28, 22)
        hero_layout.setSpacing(14)

        hero_top = QHBoxLayout()
        hero_top.setSpacing(20)
        hero_copy = QVBoxLayout()
        hero_copy.setSpacing(CONTROL_GAP)

        self.state_badge = QLabel("●  待机")
        self.state_badge.setProperty("role", "stateBadge")
        self.state_badge.setProperty("tone", "muted")
        self.state_badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        hero_status_row = QHBoxLayout()
        hero_status_row.setContentsMargins(0, 0, 0, 0)
        hero_status_row.setSpacing(CONTROL_GAP)
        hero_status_row.addWidget(self.state_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        hero_status_row.addStretch(1)
        hero_status_row.addWidget(self.connection_pill, 0, Qt.AlignmentFlag.AlignVCenter)
        hero_content = QVBoxLayout()
        hero_content.setSpacing(CONTROL_GAP)
        hero_content.addLayout(hero_status_row)

        self.headline = label("自动回放尚未开启", "status")
        hero_copy.addWidget(self.headline)

        # Keep w.status mounted for logs, copy-reason and vault footer; overview states connection once.
        window.status.setProperty("role", "muted")
        window.status.hide()
        hero_copy.addWidget(window.status)

        window.reason.setProperty("role", "heroReason")
        hero_copy.addWidget(window.reason)

        self.observe_hint = label(_OBSERVE_DESC, "heroReason")
        self.observe_hint.hide()
        hero_copy.addWidget(self.observe_hint)

        # Keep self.recording synced with full_record_status; surface inline only when needed.
        self.recording = label("整局录制未启用", "muted")
        self.recording.hide()
        hero_copy.addWidget(self.recording)
        hero_top.addLayout(hero_copy, 1)

        # Restrained right-side live readout (shows ONLY real match/library telemetry when live).
        self.hero_metric_box = QWidget()
        metric_layout = QVBoxLayout(self.hero_metric_box)
        metric_layout.setContentsMargins(12, 4, 0, 0)
        metric_layout.setSpacing(2)
        self.hero_metric_label = label("", "metricLabel")
        self.hero_metric_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.hero_metric_label.setWordWrap(False)
        self.hero_metric_value = label("", "metricValue")
        self.hero_metric_value.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.hero_metric_value.setWordWrap(False)
        self.hero_metric_sub = label("", "metricSub")
        self.hero_metric_sub.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.hero_metric_sub.setWordWrap(False)
        metric_layout.addWidget(self.hero_metric_label)
        metric_layout.addWidget(self.hero_metric_value)
        metric_layout.addWidget(self.hero_metric_sub)
        metric_layout.addStretch()
        self.hero_metric_box.hide()
        hero_top.addWidget(self.hero_metric_box, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        hero_content.addLayout(hero_top)
        hero_layout.addLayout(hero_content)

        self.hero_divider = _divider("heroDivider")
        hero_layout.addWidget(self.hero_divider)

        # Hero bottom bar: real status chips on the left, clean action cluster on the right.
        self.hero_bottom = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.hero_bottom.setSpacing(14)

        self.chips_row = QHBoxLayout()
        self.chips_row.setContentsMargins(0, 0, 0, 0)
        self.chips_row.setSpacing(18)
        self.chip_record = _ActionChip(window.toggle_full_match_recording, "点击更改下一局的整局录制设置")
        self.chip_buffer = _ActionChip(window.open_buffer_settings, "查看或调整回放缓冲时长")
        self.chip_extra = _StatusChip()
        for chip in (self.chip_record, self.chip_buffer, self.chip_extra):
            self.chips_row.addWidget(chip)
        self.chips_row.addStretch()

        self.actions = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.actions.setSpacing(CONTROL_GAP)
        self.action_primary = QHBoxLayout()
        self.action_primary.setSpacing(CONTROL_GAP)
        self.action_secondary = QHBoxLayout()
        self.action_secondary.setSpacing(CONTROL_GAP)
        for button in (window.run_button, window.auto_button, window.pause_button, window.observe_button):
            self.action_primary.addWidget(button)
        window.run_button.setProperty("role", "primary")
        window.pause_button.setProperty("role", "heroNeutral")
        window.stop_button.setProperty("role", "dangerSoft")
        window.emergency_button.setStyleSheet("")
        window.emergency_button.setProperty("role", "danger")
        window.observe_button.setText(_OBSERVE_TITLE)
        window.observe_button.setToolTip(_OBSERVE_DESC)
        window.observe_button.setAccessibleDescription(_OBSERVE_DESC)
        self.more = QPushButton("更多")
        from .ui_surfaces import menu_button
        menu_button(self.more)
        menu = QMenu(self.more)
        menu.setToolTipsVisible(True)
        self.more_actions = []
        for text, source in ((_OBSERVE_TITLE, window.observe_button), ("暂停自动", window.pause_button), ("配置向导", window.setup_button)):
            action = menu.addAction(text)
            if source is window.observe_button:
                action.setToolTip(_OBSERVE_DESC)
                action.setStatusTip(_OBSERVE_DESC)
            action.triggered.connect(source.click)
            self.more_actions.append((action, source))
        self.more.setMenu(menu)
        self.action_primary.addWidget(self.more)
        self.copy_reason = QPushButton("复制原因")
        self.copy_reason.setToolTip("复制当前状态与原因，便于排查或反馈。")
        self.copy_reason.clicked.connect(self._copy_reason)
        self.action_primary.addWidget(self.copy_reason)
        self.action_secondary.addWidget(window.stop_button)
        self.actions.addLayout(self.action_primary)
        self.actions.addLayout(self.action_secondary)

        self.hero_bottom.addLayout(self.chips_row, 1)
        self.hero_bottom.addLayout(self.actions, 0)
        hero_layout.addLayout(self.hero_bottom)
        body.addWidget(self.hero)

        # Two-column workspace: left (Recent + Events), right (Recording + Monitor + Storage).
        self.columns = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.left = QWidget()
        left = QVBoxLayout(self.left)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(SECTION_GAP)

        # Card: Recent Match.
        recent, recent_layout = card()
        recent_layout.setContentsMargins(24, 20, 24, 22)
        recent_layout.setSpacing(ROW_GAP)
        recent_head = QHBoxLayout()
        recent_head.setContentsMargins(0, 0, 0, 0)
        recent_head.setSpacing(CONTROL_GAP)
        self.recent_eyebrow = label("最近一局", "eyebrow")
        self.recent_eyebrow.setWordWrap(False)
        recent_head.addWidget(self.recent_eyebrow, 1)
        self.recent_pager = QFrame()
        self.recent_pager.setObjectName("matchPager")
        pager_layout = QHBoxLayout(self.recent_pager)
        pager_layout.setContentsMargins(4, 3, 4, 3)
        pager_layout.setSpacing(2)
        self.recent_older_button = _ChevronButton("left", self.recent_pager)
        self.recent_older_button.setAccessibleName("查看更早一局")
        self.recent_older_button.clicked.connect(lambda: self._move_overview_match(1))
        self.recent_older_button.installEventFilter(self)
        self.recent_position = QLabel("")
        self.recent_position.setProperty("role", "pagerPosition")
        self.recent_position.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.recent_position.setMinimumWidth(46)
        self.recent_newer_button = _ChevronButton("right", self.recent_pager)
        self.recent_newer_button.setAccessibleName("查看更新一局")
        self.recent_newer_button.clicked.connect(lambda: self._move_overview_match(-1))
        self.recent_newer_button.installEventFilter(self)
        pager_layout.addWidget(self.recent_older_button)
        pager_layout.addWidget(self.recent_position)
        pager_layout.addWidget(self.recent_newer_button)
        self.recent_pager.hide()
        recent_head.addWidget(self.recent_pager, 0, Qt.AlignmentFlag.AlignVCenter)
        recent_layout.addLayout(recent_head)
        recent_row = QHBoxLayout()
        recent_row.setSpacing(SECTION_GAP)
        self.recent_cover = QLabel()
        self.recent_cover.setObjectName("recentCover")
        self.recent_cover.setFixedSize(COVER)
        self.recent_cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.recent_cover.hide()
        recent_row.addWidget(self.recent_cover, 0, Qt.AlignmentFlag.AlignTop)
        recent_text = QVBoxLayout()
        recent_text.setSpacing(6)
        self.recent = label("尚无已保存对局", "subtitle")
        recent_text.addWidget(self.recent)
        self.recent_detail = label("自动保存完成后，整局录像与精彩片段会出现在回放资料库。")
        recent_text.addWidget(self.recent_detail)
        recent_text.addSpacing(8)
        self.recent_pick = _HighlightPillLabel("")
        self.recent_pick.hide()
        self.recent_footer_wrap = MatchFooter(self.recent_pick)
        self.recent_button = self.recent_footer_wrap.view_button
        self.analysis_link = self.recent_footer_wrap.analysis_button
        self.analysis_link.clicked.connect(self.open_overview_analysis)
        self.recent_button.setAccessibleName("查看本局片段")
        self.recent_button.setProperty("role", "subtleAction")
        self.recent_button.setProperty("trailingArrow", True)
        self.recent_button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        recent_btn_inner = QHBoxLayout(self.recent_button)
        recent_btn_inner.setContentsMargins(0, 0, 12, 0)
        recent_btn_inner.addStretch()
        self.recent_arrow = _ForwardArrow(self.recent_button)
        recent_btn_inner.addWidget(self.recent_arrow, 0, Qt.AlignmentFlag.AlignVCenter)
        self.recent_button.clicked.connect(self.open_recent)
        recent_text.addWidget(self.recent_footer_wrap)
        recent_row.addLayout(recent_text, 1)
        recent_layout.addLayout(recent_row)
        left.addWidget(recent)

        # Card: Current Match Events and Saved Media.
        events, events_layout = card()
        events_layout.setContentsMargins(24, 20, 24, 20)
        events_layout.setSpacing(ROW_GAP)
        events_head = QHBoxLayout()
        events_head.setSpacing(CONTROL_GAP)
        self.events_title = label("本局事件", "eyebrow")
        events_head.addWidget(self.events_title, 1)
        self.events_badge = QLabel("●  实时更新")
        self.events_badge.setProperty("role", "liveHint")
        self.events_badge.hide()
        events_head.addWidget(self.events_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        events_layout.addLayout(events_head)
        self.empty_events = label("等待游戏事件。开始运行后，这里会显示本局的关键记录。")
        self.empty_events.setProperty("role", "emptyHint")
        self.empty_events.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        events_layout.addWidget(self.empty_events, 1)
        self.event_tabs = event_tabs
        event_tabs.setObjectName("eventTabs")
        _style_table(window.events)
        _style_table(window.clips)
        _style_table(window.score_table)
        self._event_delegate = _EventRowDelegate(window.events)
        window.events.setItemDelegate(self._event_delegate)
        window.events.setMouseTracking(True)
        window.events.viewport().setMouseTracking(True)
        window.events.installEventFilter(self)
        window.events.viewport().installEventFilter(self)
        window.events.cellClicked.connect(self._on_event_cell_clicked)
        window.clips.installEventFilter(self)
        window.clips.cellDoubleClicked.connect(self._on_clip_double_clicked)
        window.clips.setAccessibleDescription("选择片段后双击或按回车，在回放资料库打开。拖动表头边缘可以调整列宽。")

        while event_tabs.count():
            event_tabs.removeTab(event_tabs.count() - 1)
        event_tabs.setTabBar(_EventTabBar(event_tabs))
        events_page = QWidget()
        events_page.setObjectName("eventTabPage")
        events_page_layout = QVBoxLayout(events_page)
        events_page_layout.setContentsMargins(0, 6, 0, 0)
        events_page_layout.setSpacing(0)
        self.events_tab_empty = label("本局暂无可显示的事件明细。", "emptyHint")
        self.events_tab_empty.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.events_tab_empty.hide()
        events_page_layout.addWidget(self.events_tab_empty)
        events_page_layout.addWidget(window.events, 1)

        clips_page = QWidget()
        clips_page.setObjectName("eventTabPage")
        clips_page_layout = QVBoxLayout(clips_page)
        clips_page_layout.setContentsMargins(0, 6, 0, 0)
        clips_page_layout.setSpacing(0)
        self.clips_tab_empty = label("本局暂无已保存的片段或截图。", "emptyHint")
        self.clips_tab_empty.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.clips_tab_empty.hide()
        clips_page_layout.addWidget(self.clips_tab_empty)
        clips_page_layout.addWidget(window.clips, 1)

        event_tabs.addTab(events_page, "本局事件")
        event_tabs.addTab(clips_page, "本局片段")
        events_layout.addWidget(event_tabs, 1)
        event_tabs.setMinimumHeight(236)
        event_tabs.currentChanged.connect(self._refresh_table_badge)
        left.addWidget(events, 1)

        # Right column: Recording Settings, Collapsible Monitor, Storage, Conditional Setup.
        self.right = QWidget()
        right = QVBoxLayout(self.right)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(SECTION_GAP)

        summary, summary_layout = card()
        summary_layout.setContentsMargins(22, 20, 22, 20)
        summary_layout.setSpacing(ROW_GAP)
        summary_head = QHBoxLayout()
        summary_head.addWidget(label("录制与保存", "eyebrow"), 1)
        change = QPushButton("修改")
        change.setProperty("role", "link")
        change.setToolTip(f"打开设置（{_native('Ctrl+,')}）")
        change.clicked.connect(window.open_settings)
        summary_head.addWidget(change)
        summary_layout.addLayout(summary_head)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(12)
        self.summary_values = {}
        for row, key in enumerate(("整局录制", "回放缓冲", "自动精选", "保存位置")):
            name = label(key, "kvKey")
            name.setWordWrap(False)
            value = _ElidedLabel()
            value.setProperty("role", "kvVal")
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(name, row, 0)
            grid.addWidget(value, row, 1)
            self.summary_values[key] = value
        grid.setColumnStretch(1, 1)
        summary_layout.addLayout(grid)
        # Plain-text copy of the same summary for tooltips and assistive tools.
        self.config_summary = label("")
        self.config_summary.hide()
        summary_layout.addWidget(self.config_summary)
        right.addWidget(summary)

        # Collapsible secondary live-source check.
        self.preview_card, preview_layout = card()
        preview_layout.setContentsMargins(8, 8, 8, 8)
        preview_layout.setSpacing(10)
        self.preview_toggle = QPushButton("  检查游戏画面")
        self.preview_toggle.setProperty("role", "row")
        self.preview_toggle.setIconSize(QSize(18, 18))
        self.preview_toggle.setCheckable(True)
        self.preview_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.preview_toggle.setToolTip("仅在本窗口查看 OBS 原始游戏源，不改变直播画面。")
        self.preview_toggle.toggled.connect(self._toggle_preview)
        toggle_inner = QHBoxLayout(self.preview_toggle)
        toggle_inner.setContentsMargins(0, 0, 14, 0)
        toggle_inner.addStretch()
        self.preview_chevron = DisclosureIndicator(
            expanded=self.preview_toggle.isChecked(),
            size=18,
            parent=self.preview_toggle,
        )
        toggle_inner.addWidget(self.preview_chevron, 0, Qt.AlignmentFlag.AlignVCenter)
        preview_layout.addWidget(self.preview_toggle)
        window.preview.setMinimumSize(240, 135)
        window.preview.setMaximumHeight(220)
        window.preview.hide()
        preview_layout.addWidget(window.preview)
        right.addWidget(self.preview_card)

        # Storage space card with prominent metric + folder link.
        storage, storage_layout = card()
        storage_layout.setContentsMargins(22, 20, 22, 20)
        storage_layout.setSpacing(ROW_GAP)
        storage_head = QHBoxLayout()
        storage_head.addWidget(label("存储空间", "eyebrow"), 1)
        self.open_dir_button = QPushButton("打开目录")
        self.open_dir_button.setProperty("role", "link")
        self.open_dir_button.setToolTip("打开录像保存文件夹")
        self.open_dir_button.clicked.connect(window.open_data_dir)
        storage_head.addWidget(self.open_dir_button)
        self.manage_storage_button = QPushButton("管理空间")
        self.manage_storage_button.setProperty("role", "link")
        self.manage_storage_button.clicked.connect(window.open_storage_manager)
        storage_head.addWidget(self.manage_storage_button)
        storage_layout.addLayout(storage_head)

        storage_nums = QHBoxLayout()
        storage_nums.setContentsMargins(0, 2, 0, 0)
        storage_nums.setSpacing(10)
        self.storage_figure = QLabel("")
        self.storage_figure.setProperty("role", "bigMetric")
        self.storage_figure.hide()
        storage_nums.addWidget(self.storage_figure, 0, Qt.AlignmentFlag.AlignBaseline)
        self.storage_summary = label("设置录像位置后显示空间用量。", "muted")
        storage_nums.addWidget(self.storage_summary, 1, Qt.AlignmentFlag.AlignBaseline)
        storage_layout.addLayout(storage_nums)

        self.storage_bar = QProgressBar()
        self.storage_bar.setRange(0, 1000)
        self.storage_bar.setTextVisible(False)
        self.storage_bar.setFixedHeight(6)
        self.storage_bar.setAccessibleName("受自动清理录像占用上限比例")
        self.storage_bar.hide()
        storage_layout.addWidget(self.storage_bar)
        self.storage_disk = label("", "caption")
        self.storage_disk.hide()
        storage_layout.addWidget(self.storage_disk)
        self.storage_policy = label("", "caption")
        storage_layout.addWidget(self.storage_policy)
        right.addWidget(storage)

        # Quick tools & setup card: Setup wizard (when available) + always-reachable Advanced Debug switch.
        self.setup_card, setup_layout = card()
        setup_layout.setContentsMargins(22, 18, 22, 18)
        setup_layout.setSpacing(ROW_GAP)
        setup_layout.addWidget(window.setup_hint)
        setup_row = QHBoxLayout()
        setup_row.setContentsMargins(0, 0, 0, 0)
        setup_row.setSpacing(CONTROL_GAP)
        setup_row.addWidget(window.setup_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.debug_toggle = SwitchCheckBox("高级调试", self.setup_card)
        self.debug_toggle.setSizePolicy(QSizePolicy.Policy.MinimumExpanding, QSizePolicy.Policy.Fixed)
        self.debug_toggle.setToolTip("显示识别详情与诊断表格；运行中也可切换，不影响预览、普通事件或紧急回退。")
        self.debug_toggle.setAccessibleName("高级调试")
        self._debug_switch = SwitchIndicator(self.debug_toggle)
        self.debug_toggle.toggled.connect(self._on_debug_toggled)
        setup_row.addWidget(self.debug_toggle, 1, Qt.AlignmentFlag.AlignVCenter)
        setup_layout.addLayout(setup_row)
        right.addWidget(self.setup_card)
        right.addStretch()

        self.columns.addWidget(self.left, 3)
        self.columns.addWidget(self.right, 2)
        self.columns.setSpacing(SECTION_GAP)
        body.addLayout(self.columns, 1)

        # Recognition details disclosure stays reachable at the bottom of overview when Advanced Debug is enabled.
        details_btn = window.details_button
        details_btn.setProperty("role", "disclosure")
        details_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if hasattr(details_btn, "setArrowType"):
            details_btn.setArrowType(Qt.ArrowType.NoArrow)
        if hasattr(details_btn, "setToolButtonStyle"):
            details_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        details_btn.setIconSize(QSize(18, 16))
        details_btn.setIcon(disclosure_spacer_icon(18, 16))
        details_open = bool(details_btn.isChecked()) if details_btn.isCheckable() else (not window.details.isHidden())
        self.details_indicator = DisclosureIndicator(expanded=details_open, size=16, parent=details_btn)
        details_inner = QHBoxLayout(details_btn)
        details_inner.setContentsMargins(7, 0, 0, 0)
        details_inner.setSpacing(0)
        details_inner.addWidget(self.details_indicator, 0, Qt.AlignmentFlag.AlignVCenter)
        details_inner.addStretch()
        if details_btn.isCheckable():
            details_btn.toggled.connect(self._sync_details_disclosure)
        else:
            details_btn.clicked.connect(lambda _checked=False: self._sync_details_disclosure(not window.details.isHidden()))
        self._sync_details_disclosure(details_open, animate=False)
        body.addWidget(details_btn, 0, Qt.AlignmentFlag.AlignLeft)
        body.addWidget(window.details)

        debug_signal = getattr(window, "advanced_debug_changed", None)
        if debug_signal is not None:
            debug_signal.connect(self._apply_advanced_debug)
        self._apply_advanced_debug(bool(getattr(window.cfg, "advanced_debug", False)))

        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(overview_body)
        old_layout.setContentsMargins(0, 0, 0, 0)
        old_layout.addWidget(scroll)

        # Status remains reachable while editing in Vault, including faults and disconnects.
        self.library_notice = label("", "footerNotice")
        self.content_layout.addWidget(self._library_safety())

        window.takeCentralWidget()
        window.setCentralWidget(self.root)
        from .broadcast_corner import BroadcastMonitor
        self.corner = BroadcastMonitor(self.content, window)
        old_root.deleteLater()
        self._install_shortcuts()
        from .review_handoff import ReviewHandoff
        self.review_handoff = ReviewHandoff(self)
        window.analysis_room.frame_presented.connect(self.review_handoff.motion.reveal_page)
        window.workspace_tabs.currentChanged.connect(self._page_changed)
        self._page_changed(window.workspace_tabs.currentIndex())
        self._theme = watch_theme(self.root, self.apply_theme)
        window.installEventFilter(self)
        self.timer = QTimer(self)
        self.timer.setInterval(700)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.refresh()
        self.responsive()

    def _install_shortcuts(self):
        """Desktop navigation keys; they never reach the player's bare-key handling."""
        window = self.window
        self.shortcuts = []
        for sequence, index in (("Ctrl+1", 0), ("Ctrl+2", 1), ("Ctrl+3", 2)):
            shortcut = QShortcut(QKeySequence(sequence), window)
            shortcut.activated.connect(lambda i=index: self._navigate(i))
            self.shortcuts.append(shortcut)
        settings = QShortcut(QKeySequence("Ctrl+,"), window)
        settings.activated.connect(lambda: window.open_settings())
        self.shortcuts.append(settings)
        refresh = QShortcut(QKeySequence("Ctrl+R"), window)
        refresh.activated.connect(self._refresh_library_shortcut)
        self.shortcuts.append(refresh)

    def _refresh_library_shortcut(self):
        if self.window.workspace_tabs.currentIndex() in (1, 2):
            self.window.replay_panel.refresh_library()

    def shutdown(self):
        self.review_handoff.shutdown()
        self.timer.stop()
        self.corner.clear()
        self._cover_seq += 1
        self._cover_job = None
        debug_signal = getattr(self.window, "advanced_debug_changed", None)
        if debug_signal is not None:
            try:
                debug_signal.disconnect(self._apply_advanced_debug)
            except (RuntimeError, TypeError):
                pass
        try:
            self.window.events.cellClicked.disconnect(self._on_event_cell_clicked)
        except (RuntimeError, TypeError):
            pass
        self.window.events.removeEventFilter(self)
        self.window.events.viewport().removeEventFilter(self)
        self.window.clips.removeEventFilter(self)
        self.recent_older_button.removeEventFilter(self)
        self.recent_newer_button.removeEventFilter(self)
        self.window.removeEventFilter(self)
        self._theme.dispose()

    def set_available_update(self, version: str | None):
        cleaned = str(version).strip() if version is not None else ""
        self._available_update = cleaned or None
        if self._available_update:
            self.update_button.setToolTip(f"下载并安装 {self._available_update}")
            self.update_button.setAccessibleName(f"可用更新 {self._available_update}")
            self._sync_compact_navigation()
            self.update_button.show()
        else:
            self.update_button.setToolTip("")
            self.update_button.setAccessibleName("可用更新")
            self.update_button.hide()

    def _open_about(self):
        self.window.open_about()
        if self.window.settings_dialog.isVisible():
            self.window.updates.install()

    def _sync_compact_navigation(self):
        width = self.window.width()
        show_wordmark = not self._narrow or width >= (672 if self._available_update else 648)
        self.brand.setVisible(show_wordmark)
        self.brand_subtitle.setVisible(show_wordmark)
        if self._narrow and width < 730:
            text = ""
        elif self._narrow and width < 820:
            text = "更新"
        elif self._narrow:
            text = "可用更新"
        else:
            text = "  可用更新"
        if self.update_button.text() != text:
            self.update_button.setText(text)

    def _on_debug_toggled(self, checked):
        if self.window.set_advanced_debug(checked) is False:
            self._apply_advanced_debug(bool(getattr(self.window.cfg, "advanced_debug", False)))

    def _apply_advanced_debug(self, enabled):
        enabled = bool(enabled)
        self._advanced_debug = enabled
        if self.debug_toggle.isChecked() != enabled:
            with QSignalBlocker(self.debug_toggle):
                self.debug_toggle.setChecked(enabled)
        self._debug_switch.sync()
        self.debug_toggle.update()

    def _library_safety(self):
        self.safety = QFrame()
        self.safety.setObjectName("safetyFooter")
        layout = QHBoxLayout(self.safety)
        layout.setContentsMargins(SECTION_GAP, ROW_GAP, SECTION_GAP, 0)
        layout.setSpacing(ROW_GAP)
        layout.addWidget(self.library_notice, 1)
        self.footer_spacer = QWidget()
        self.footer_spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.footer_spacer, 1)
        self.restore = self.window.emergency_button
        self.restore.setText("立即回到实时画面")
        self.restore.setToolTip("立即停止回放并切回实时游戏场景；未连接时提示使用 OBS 回退脚本。")
        self.restore.setProperty("safetyAction", True)
        self.restore.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.restore.setCursor(Qt.CursorShape.PointingHandCursor)
        self.restore.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
        self.restore.clicked.connect(self._emergency_feedback)
        layout.addWidget(self.restore, 0, Qt.AlignmentFlag.AlignVCenter)
        return self.safety

    def _refresh_preview_toggle(self):
        checked = self.preview_toggle.isChecked()
        c = theme_colors()
        kind = "preview_open" if checked else "preview_closed"
        color = c["accent"] if checked else c["muted"]
        self.preview_toggle.setIcon(QIcon(_glyph(kind, color, 18)))
        text = "收起游戏画面" if checked else "检查游戏画面"
        self.preview_toggle.setText(f"  {text}")
        self.preview_toggle.setAccessibleName(text)
        self.preview_toggle.setAccessibleDescription("仅在本窗口查看 OBS 原始游戏源，不改变直播画面或录制状态。")
        if self.preview_chevron.expanded != checked:
            self.preview_chevron.set_expanded(checked, animate=False)
        else:
            self.preview_chevron.update()

    def _toggle_preview(self, checked):
        self.window.preview.setVisible(checked)
        self.preview_chevron.set_expanded(checked, animate=self.preview_toggle.isVisible())
        self._refresh_preview_toggle()

    def _sync_details_disclosure(self, opened, *, animate=None):
        opened = bool(opened)
        btn = self.window.details_button
        if hasattr(btn, "setArrowType"):
            btn.setArrowType(Qt.ArrowType.NoArrow)
        text = "收起识别详情" if opened else "查看识别详情"
        if btn.text() != text:
            btn.setText(text)
        btn.setAccessibleName(text)
        self.details_indicator.set_highlighted(opened)
        should_animate = btn.isVisible() if animate is None else bool(animate)
        self.details_indicator.set_expanded(opened, animate=should_animate)

    def refresh_sidebar_art(self):
        w = self.window
        panel = w.replay_panel
        enabled = getattr(w.cfg, "sidebar_weapon_enabled", True) and not self._narrow
        page = w.workspace_tabs.currentIndex()
        selected = ""
        if getattr(w.cfg, "sidebar_weapon_follow_match", True):
            if page == 1:
                selected = panel.matches.currentData() or ""
            elif page == 2:
                selected = w.analysis_room.mid
        live = w._monitor_state.get("player_weapon") or {}
        pack = w.cfg.path(w.cfg.artwork_pack_path) if w.cfg.artwork_pack_path else None
        custom = w.cfg.path(w.cfg.sidebar_image_path) if w.cfg.sidebar_image_path else None
        source = (enabled, self._narrow, pack, custom, selected, panel.overview_history, id(panel.groups),
                  live.get("match_id"), live.get("name"))
        if self._sidebar_source != source:
            self._sidebar_source = source
            if self._narrow:
                self.sidebar_art.set_artwork(None)
                return
            if custom and custom.is_file():
                self.sidebar_art.set_artwork(custom)
                return
            name = sidebar_weapon(panel.overview_history, panel.groups, selected, live) if enabled and pack else None
            weapon = artwork_image(pack, "weapons", name)
            self.sidebar_art.set_artwork(weapon or artwork_image(pack, "", "sidebar"), weapon=bool(weapon))

    def _refresh_nav_icons(self):
        c = theme_colors()
        for button in self.page_buttons:
            button.refresh_icon()
        self.update_button.setIcon(QIcon(_glyph("update", c["nav_mark"], 16)))
        self.window.settings_button.setIcon(QIcon(_glyph("settings", c["muted"], 17)))

    def _sync_workspace_page_policies(self, current_index: int):
        tabs = self.window.workspace_tabs
        # Qt constrains the window before resizeEvent can fold the sidebar. Both review
        # tabs fit the vault's compact footprint and must keep the same native minimum.
        self.root.setMinimumWidth(554 if current_index in (1, 2) else 0)
        for i in range(tabs.count()):
            page = tabs.widget(i)
            if page is None:
                continue
            if i == current_index:
                page.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
            else:
                page.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
            page.updateGeometry()
        stacked = tabs.findChild(QStackedWidget, "qt_tabwidget_stackedwidget")
        if stacked is not None:
            stacked.updateGeometry()
        tabs.updateGeometry()
        self.content.updateGeometry()
        self.root.updateGeometry()

    def _navigate(self, index):
        tabs = self.window.workspace_tabs
        previous = tabs.currentIndex()
        if previous == index:
            return
        if previous in (1, 2) and index in (1, 2):
            wait_for_room = (lambda: bool(self.window.analysis_room.mid)) if index == 2 else None
            self.review_handoff.motion.crossfade_to(lambda: tabs.setCurrentIndex(index), wait_for_page=wait_for_room)
        else:
            tabs.setCurrentIndex(index)

    def _page_changed(self, index):
        self.review_handoff.page_changed(index)
        for position, button in enumerate(self.page_buttons):
            button.setChecked(position == index)
        self._refresh_nav_icons()
        if 0 <= index < len(self.page_buttons) and any(b.hasFocus() for b in self.page_buttons):
            self.page_buttons[index].setFocus(Qt.FocusReason.OtherFocusReason)
        room, panel = self.window.analysis_room, self.window.replay_panel
        self.workspace_heading.set_page(index)
        if index in (1, 2):
            action = panel.analyze_button if index == 1 else room.return_button
            QWidget.setTabOrder(self.workspace_heading.selector, panel.refresh_button)
            QWidget.setTabOrder(panel.refresh_button, action)
            if index == 1:
                QWidget.setTabOrder(action, panel.library_filter)
        previous = self._previous_page
        self._previous_page = index
        if previous == 2:
            def final_position(mid, position):
                if (self._previous_page == 1 and self._review_page == 1 and not panel._viewing_broadcast
                        and panel.review_location() == transferred and position != transferred[1]):
                    panel.set_review_location(mid, position)
            transferred = room.location()
            room.deactivate(final_position if not self._explicit_cast and self._review_page == 2 else None)
        if index == 2:
            location = self._analysis_target or (panel.review_location() if self._review_page == 1 else room.location())
            if not location[0]:
                location = panel.review_location()
            self._analysis_target = None
            room.activate(*location)
            self._review_page = 2
        elif index == 1:
            if self._review_page == 2 and not self._explicit_cast:
                panel.set_review_location(*room.location())
            self._review_page = 1
        self.library_notice.setVisible(index != 0)
        self.footer_spacer.setVisible(index == 0)
        _set_property(self.safety, "divider", index != 0)
        self.safety.setVisible(True)
        if self.window.workspace_tabs.widget(index) is self.window.replay_panel:
            self.responsive()
            tabs = self.window.workspace_tabs
            target_width = tabs.width() if tabs.isVisible() and tabs.width() > 0 else max(
                1, self.window.width() - (44 if self._narrow else 264)
            )
            self.window.replay_panel._responsive_layout(target_width)
        self._sync_workspace_page_policies(index)
        self._sync_vault_heading()
        self.refresh()
        self.sync_broadcast_corner(self.window._monitor_state)

    def _sync_vault_heading(self, *_):
        if self.window.workspace_tabs.currentIndex() != 1:
            return
        panel = self.window.replay_panel
        source = panel.matches
        titles = {group.match_id: group.overview_title for group in panel.groups}
        choices = [(source.itemData(i), titles.get(source.itemData(i)) or source.itemText(i))
                   for i in range(source.count())]
        self.workspace_heading.set_matches(choices, source.currentData() or "", source.isEnabled() and bool(choices))

    def _choose_vault_match(self, match_id):
        if self.window.workspace_tabs.currentIndex() == 1:
            source = self.window.replay_panel.matches
            index = source.findData(match_id)
            if source.isEnabled() and index >= 0:
                source.setCurrentIndex(index)

    def open_overview_analysis(self):
        view = self.window.overview_view()
        if not view.group or view.locked or view.match_id != self.recent_match_id:
            return
        room = self.window.analysis_room
        cursor = room.location() if self._review_page == 2 else self.window.replay_panel.review_location()
        self._analysis_target = cursor if cursor[0] == view.match_id else (view.match_id, 0)
        self.window.workspace_tabs.setCurrentWidget(room)

    def show_located_media(self):
        # Overview already positioned the vault on an explicitly chosen match or event.
        self._review_page = 1
        self.window.workspace_tabs.setCurrentWidget(self.window.replay_panel)

    def open_broadcast(self):
        panel = self.window.replay_panel
        self._explicit_cast = True
        try:
            self.window.workspace_tabs.setCurrentWidget(panel)
            panel.follow_broadcast()
            self.sync_broadcast_corner(self.window._monitor_state)
        finally:
            self._explicit_cast = False

    def sync_broadcast_corner(self, state):
        self.corner.sync(state)

    def open_recent(self):
        self.window.open_overview_match()

    def _move_overview_match(self, delta: int):
        self.window.move_overview_match(delta)

    def _on_event_cell_clicked(self, row: int, _column: int):
        if _event_row_linked(self.window.events, row):
            self.window.open_overview_event(row)

    def _on_clip_double_clicked(self, row: int, _column: int):
        self.window.open_overview_clip(row)

    def _refresh_table_badge(self):
        w = self.window
        view = w._overview
        if view is None:
            return
        clips_tab = self.event_tabs.currentIndex() == 1
        count = (w.clips if clips_tab else w.events).rowCount()
        running = w.worker is not None and w.worker.isRunning()
        live_id = w._monitor_state.get("match_id")
        live = running and (view.locked or (live_id and live_id == view.match_id))
        if live and count:
            text = f"●  实时更新 · {count} {'项媒体' if clips_tab else '条事件'}"
        elif live or (running and not view.match_id):
            text = "●  等待媒体保存" if clips_tab else "●  等待事件"
        elif w.clips.rowCount() or w.events.rowCount():
            text = f"{count} 项媒体" if clips_tab else f"{count} 条记录"
            if view.offset:
                text = "历史 · " + text
        else:
            self.events_badge.hide()
            return
        self.events_badge.setText(text)
        _set_property(self.events_badge, "tone", "accent" if live and count else "muted")
        self.events_badge.show()

    def refresh(self):
        w = self.window
        if w._close_pending:
            self.timer.stop() if hasattr(self, "timer") else None
            return
        view = w.overview_view()
        self.analysis_link.setEnabled(bool(view.match_id and not view.locked and view.group))
        self.analysis_link.setToolTip("对局结束后可查看分析" if view.locked else
                                     "查看这场对局的交手经过" if view.group else "暂无可分析的已保存对局")
        w.analysis_room.refresh()
        self.refresh_sidebar_art()
        message = w.status.text()
        if w._status_tone in {"danger", "warning"} or time.monotonic() < self._notice_until:
            message += "\n" + w.reason.text()
        self.library_notice.setText(message)
        self.library_notice.setToolTip(w.status.text() + "\n" + w.reason.text())
        self._refresh_actions(view)
        self.recording.setText(w.full_record_status.text())

        match_id = str(view.match_id or "")
        group = view.group
        view_title = str(view.title or "")
        total = max(0, int(view.total or 0))
        offset = min(max(0, int(view.offset or 0)), total - 1) if total > 0 else 0
        locked = bool(view.locked)
        rows = tuple(view.rows or ())

        event_count = w.events.rowCount()
        clip_count = w.clips.rowCount()
        if self._event_delegate.hover_row >= 0 and not _event_row_linked(w.events, self._event_delegate.hover_row):
            self._event_delegate.hover_row = -1
            w.events.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        empty = event_count == 0 and clip_count == 0
        if empty:
            if locked:
                self.empty_events.setText("对局进行中，识别到关键事件或保存片段后会显示在这里。")
            elif match_id or group is not None:
                self.empty_events.setText("本局暂无事件或已保存的媒体。")
            else:
                self.empty_events.setText("等待游戏事件。开始运行后，这里会显示本局的关键记录。")
        self.empty_events.setVisible(empty)
        self.event_tabs.setVisible(not empty)

        has_events = event_count > 0
        w.events.setVisible(has_events)
        self.events_tab_empty.setVisible(not has_events)
        if not has_events:
            if locked:
                self.events_tab_empty.setText("本局尚未识别到游戏事件。")
            elif group is not None:
                self.events_tab_empty.setText("该对局暂无事件明细，可在“本局片段”或回放资料库查看已有媒体。")
            else:
                self.events_tab_empty.setText("本局暂无可显示的事件明细。")

        has_clips = clip_count > 0
        w.clips.setVisible(has_clips)
        self.clips_tab_empty.setVisible(not has_clips)
        if not has_clips:
            if locked:
                self.clips_tab_empty.setText("本局尚无已保存片段，精彩时刻或整局录像保存后会显示在这里。")
            else:
                self.clips_tab_empty.setText("本局暂无已保存的片段或截图。")

        self._refresh_table_badge()

        ready = bool(w.cfg.source_name and w.cfg.live_scene and w.cfg.media_input and w.cfg.replay_scene)
        self.preview_card.setVisible(ready)
        if not ready:
            self.preview_toggle.setChecked(False)

        current_debug = bool(getattr(w.cfg, "advanced_debug", False))
        if current_debug != self._advanced_debug or self.debug_toggle.isChecked() != current_debug:
            self._apply_advanced_debug(current_debug)

        directory = w.cfg.recording_directory or w.storage_panel.directory
        values = {
            "整局录制": "已开启" if w.cfg.record_full_matches else "未启用",
            "回放缓冲": f"{w.cfg.buffer_seconds:g} 秒",
            "自动精选": f"最多 {w.cfg.max_clips} 段",
            "保存位置": str(directory) if directory else "首次连接后采用 OBS 位置",
        }
        for key, value in values.items():
            widget = self.summary_values[key]
            if widget.text() != value:
                widget.setText(value)
                widget.setToolTip(value)
                widget.update()
        self.config_summary.setText(
            f"整局录制　{values['整局录制']}\n"
            f"回放缓冲　{values['回放缓冲']}\n"
            f"自动精选　{values['自动精选']}\n"
            f"保存位置　{directory or '首次连接后采用 OBS 位置'}"
        )
        self.config_summary.setToolTip(self.config_summary.text())

        limit_bytes = _storage_limit_bytes(w.cfg)
        cap_desc = f"上限 {_fmt_gb(limit_bytes)}" if limit_bytes > 0 else "不设容量上限"
        self.storage_policy.setText(f"自动清理保留最近 {w.cfg.retention_matches} 局 · {cap_desc} · 收藏单独保留")

        data_dir = w.cfg.path(w.cfg.data_dir)
        if directory:
            key = str(directory)
            full_key = (key, data_dir)
            location_changed = full_key != self._storage_key_full
            stale_poll = self._storage_job is None and (time.monotonic() - self._storage_at > 30)
            if location_changed or stale_poll:
                if location_changed:
                    self._storage_snapshot = None
                    self._storage_limit_shown = None
                    self.storage_figure.hide()
                    self.storage_bar.hide()
                    self.storage_disk.hide()
                    self.storage_summary.setText("正在读取录像占用…")
                self._storage_key = key
                self._storage_key_full = full_key
                self._storage_at = time.monotonic()
                self._storage_seq += 1
                job = _StorageSummary(directory, data_dir=data_dir, generation=self._storage_seq)
                self._storage_job = job
                job.signals.finished.connect(self._storage_finished, Qt.ConnectionType.QueuedConnection)
                QThreadPool.globalInstance().start(job)
            elif self._storage_snapshot is not None and limit_bytes != self._storage_limit_shown:
                self._render_storage_snapshot()
        else:
            self._storage_key = None
            self._storage_key_full = None
            self._storage_snapshot = None
            self._storage_limit_shown = None
            self._storage_job = None
            self.storage_figure.hide()
            self.storage_summary.setText("首次连接或设置录像位置后显示空间用量。")
            self.storage_bar.hide()
            self.storage_disk.hide()

        has_record = bool(match_id or group is not None or view_title or total > 0)
        if locked:
            self.recent_eyebrow.setText("当前对局")
        elif offset > 0 and has_record:
            self.recent_eyebrow.setText("历史记录")
        else:
            self.recent_eyebrow.setText("最近一局")

        show_pager = total > 0 or locked
        self.recent_pager.setVisible(show_pager)
        if show_pager:
            can_older = (not locked) and total > 1 and (offset + 1 < total)
            can_newer = (not locked) and total > 1 and (offset > 0)
            older_had_kb = self.recent_older_button.hasFocus() and bool(self.recent_older_button.property("keyboardFocus"))
            newer_had_kb = self.recent_newer_button.hasFocus() and bool(self.recent_newer_button.property("keyboardFocus"))
            self.recent_older_button.setEnabled(can_older)
            self.recent_newer_button.setEnabled(can_newer)
            if older_had_kb and not can_older and can_newer:
                self.recent_newer_button.setFocus(Qt.FocusReason.TabFocusReason)
            elif newer_had_kb and not can_newer and can_older:
                self.recent_older_button.setFocus(Qt.FocusReason.TabFocusReason)

            if locked:
                pos_text = "当前局"
                pos_tip = (
                    f"对局进行中，已自动锁定当前局（最近 {total} 条记录）"
                    if total > 1
                    else "对局进行中，已自动锁定当前局"
                )
                older_tip = "对局进行中，已自动锁定当前局"
                newer_tip = "对局进行中，已自动锁定当前局"
            else:
                chrono_index = max(1, total - offset)
                pos_text = f"记录 {chrono_index} / {total}"
                pos_tip = f"概览最多显示最近 8 条对局记录。{getattr(view, 'history_breakdown', '')}"
                older_tip = (
                    "查看更早一局" if can_older
                    else "暂无更早的对局记录" if total <= 1
                    else "已是可查看的最早一局"
                )
                newer_tip = (
                    "查看更新一局" if can_newer
                    else "暂无更新的对局记录" if total <= 1
                    else "已是最新一局"
                )
            if self.recent_position.text() != pos_text:
                self.recent_position.setText(pos_text)
            self.recent_position.setToolTip(pos_tip)
            self.recent_older_button.setToolTip(older_tip)
            self.recent_newer_button.setToolTip(newer_tip)
            _set_property(self.recent_position, "tone", "accent" if locked else "")

        if group is not None:
            self.recent_match_id = match_id or group.match_id
            entries = [e for e in group.clips if not e.clip.superseded_by]
            photos = list(getattr(group, "photos", ()) or ())
            has_media = bool(entries or photos)
            self.recent_button.setEnabled(has_media)
            self.recent_button.setToolTip(
                "在回放资料库中查看本局截图" if (not entries and photos)
                else "在回放资料库中查看本局录像与片段" if has_media
                else "本局尚无已保存片段或截图"
            )
            recent_title, recent_detail = _recent_match_copy(group, entries)
            self.recent.setText(recent_title or view_title or self.recent_match_id[:6])
            if not recent_detail and locked:
                recent_detail = "对局进行中 · 等待保存片段或录像"
            self.recent_detail.setText(recent_detail)
            self.recent_detail.setVisible(bool(recent_detail))
            picks = sorted((e for e in entries if e.selected_rank), key=lambda e: e.selected_rank)
            if picks:
                self.recent_pick.setText(f"精选 1 · {picks[0].title} · {picks[0].clip.duration:.0f} 秒")
                self.recent_pick.show()
            else:
                self.recent_pick.hide()
            fulls = [e for e in entries if e.clip.kind == "full_match"]
            covers = [e.thumbnail_path for e in picks + fulls + entries if getattr(e, "thumbnail_path", None)]
            if covers:
                self._set_recent_cover(covers[0], async_decode=False)
            elif photos:
                photo_thumb = next((getattr(p, "thumbnail_path", None) for p in photos if getattr(p, "thumbnail_path", None)), None)
                if photo_thumb:
                    self._set_recent_cover(photo_thumb, async_decode=False)
                else:
                    photo_path = next((getattr(p, "path", None) for p in photos if getattr(p, "path", None)), None)
                    self._set_recent_cover(photo_path, async_decode=True)
            else:
                self._set_recent_cover(None)
        elif has_record:
            self.recent_match_id = match_id or None
            self.recent_button.setEnabled(False)
            self.recent_button.setToolTip("本局尚无已保存片段或截图")
            self.recent.setText(view_title or (f"对局 · {match_id[:6]}" if match_id else "当前对局"))
            if locked:
                detail = (
                    f"对局进行中 · 已记录 {len(rows)} 条事件 · 尚无已保存媒体"
                    if rows
                    else "对局进行中 · 等待事件与媒体保存"
                )
            else:
                detail = (
                    f"仅事件 · {len(rows)} 条 · 本局无已保存片段或截图"
                    if rows
                    else "本局暂无已保存片段或截图"
                )
            self.recent_detail.setText(detail)
            self.recent_detail.show()
            self.recent_pick.hide()
            self._set_recent_cover(None)
        else:
            self.recent_match_id = None
            self.recent_button.setEnabled(False)
            self.recent_button.setToolTip("尚无已保存对局")
            self.recent.setText("尚无已保存对局")
            self.recent_detail.setText("保存完成后，整局录像与精彩片段会出现在回放资料库。")
            self.recent_detail.show()
            self.recent_pick.hide()
            self._set_recent_cover(None)

    def _apply_cover_pixmap(self, picture: QPixmap):
        if picture.isNull():
            self.recent_cover.clear()
            self.recent_cover.hide()
            return
        ratio = self.recent_cover.devicePixelRatioF()
        target = QSize(round(COVER.width() * ratio), round(COVER.height() * ratio))
        if picture.size() != target:
            scaled = picture.scaled(
                target, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation
            )
            scaled = scaled.copy(
                (scaled.width() - target.width()) // 2,
                (scaled.height() - target.height()) // 2,
                target.width(),
                target.height(),
            )
        else:
            scaled = picture
        rounded = QPixmap(target)
        rounded.fill(Qt.GlobalColor.transparent)
        painter = QPainter(rounded)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, target.width(), target.height()), 12 * ratio, 12 * ratio)
        painter.setClipPath(clip)
        painter.drawPixmap(0, 0, scaled)
        painter.end()
        rounded.setDevicePixelRatio(ratio)
        self.recent_cover.setPixmap(rounded)
        self.recent_cover.show()

    def _on_cover_decoded(self, seq: int, key: str, image):
        if self.window._close_pending or seq != self._cover_seq or key != self._recent_cover_key:
            return
        self._cover_job = None
        if isinstance(image, QImage) and not image.isNull():
            self._apply_cover_pixmap(QPixmap.fromImage(image))
        else:
            self.recent_cover.clear()
            self.recent_cover.hide()

    def _set_recent_cover(self, path, *, async_decode: bool = False):
        raw = str(path) if path else ""
        key = (f"async:{raw}" if async_decode else raw) if raw else ""
        if key == self._recent_cover_key:
            return
        self._recent_cover_key = key
        self._cover_seq += 1
        self._cover_job = None
        if not raw:
            self.recent_cover.clear()
            self.recent_cover.hide()
            return
        if async_decode:
            self.recent_cover.clear()
            self.recent_cover.hide()
            ratio = self.recent_cover.devicePixelRatioF()
            target = QSize(round(COVER.width() * ratio), round(COVER.height() * ratio))
            job = _CoverThumbJob(raw, target, self._cover_seq, key)
            self._cover_job = job
            job.signals.finished.connect(self._on_cover_decoded, Qt.ConnectionType.QueuedConnection)
            QThreadPool.globalInstance().start(job)
            return
        self._apply_cover_pixmap(QPixmap(raw))

    def _emergency_feedback(self):
        self._notice_until = time.monotonic() + 15
        self.refresh()

    def _copy_reason(self):
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(self.window.status.text() + "\n" + self.window.reason.text())

    def _refresh_actions(self, view=None):
        w = self.window
        state = w._monitor_state
        running = bool(w.worker is not None and w.worker.isRunning())
        connected = running and bool(state.get("connected"))
        connecting = running and not connected
        failed = w._run_failed or w._status_tone == "danger"
        mode = str(state.get("mode", "observe")) if running else "stopped"
        phase = str(state.get("phase", "unknown")) if running else "unknown"
        phase_text = _PHASE_SHORT.get(phase, "")
        review = state.get("review") or {}
        broadcasting = running and (w.replay_panel.showing_broadcast or bool(state.get("review_preparing")) or bool(review.get("active")))
        preparing = running and bool(state.get("auto_start_pending") or state.get("auto_buffer_preparing"))
        automatic = running and mode == "auto" and not failed
        full_rec = state.get("full_recording") or {}
        is_recording = running and bool(full_rec.get("recording"))

        w.auto_button.hide()  # Kept for existing command wiring; the primary action covers both routes.
        busy = w.password_panel.busy or w.storage_panel.busy or w.replay_panel.trash_busy
        busy = busy or (w.setup_wizard is not None and w.setup_wizard.busy)
        w.run_button.setEnabled(
            not busy and not connecting and not preparing and not w._disconnect_requested
            and not (running and w.worker.inspect_only)
        )
        w.run_button.setVisible(not automatic and not broadcasting)
        w.pause_button.setVisible(automatic and not broadcasting)
        w.run_button.setText(
            "连接中…" if connecting
            else "正在准备…" if preparing
            else "重试连接" if failed
            else "恢复自动" if mode in {"paused", "pause"}
            else "开始自动回放"
        )
        w.pause_button.setText("暂停自动")
        w.pause_button.setEnabled(running and not w.worker.inspect_only and not busy and not w._disconnect_requested)
        w.stop_button.setText("断开连接")
        w.stop_button.setToolTip("停止自动控制并断开 OBS；不是单独停止录制。")
        w.stop_button.setVisible(running)
        w.observe_button.setText(_OBSERVE_TITLE)
        w.observe_button.setToolTip(_OBSERVE_DESC)
        w.observe_button.setVisible((not running or failed) and self.window.width() >= 1000)
        self.more.setVisible(self.window.width() < 1000 or running)
        for action, source in self.more_actions:
            action.setEnabled(source.isEnabled())
            action.setVisible(not running or failed if source is w.observe_button else True)
        self.copy_reason.setVisible(failed)

        # Hero state badge + headline: real runtime facts, never duplicating OBS connection string.
        observing = False
        if w._disconnect_requested:
            badge, badge_tone, title, hero_tone = "●  正在断开", "warning", "正在停止并断开", ""
        elif failed:
            badge, badge_tone, title, hero_tone = "●  需要处理", "danger", "运行异常，需要检查", "danger"
        elif connecting:
            badge, badge_tone, title, hero_tone = "●  建立连接", "warning", "正在连接并读取场景…", ""
        elif preparing:
            badge, badge_tone, title, hero_tone = "●  准备中", "warning", "正在准备自动运行…", ""
        elif broadcasting:
            if state.get("review_preparing"):
                badge, title = "●  准备回放", "正在准备回放画面"
            elif review.get("waiting"):
                badge, title = "●  赛后选片", "正在等待选择回放片段"
            elif review.get("paused"):
                badge, title = "●  回放暂停", "已暂停讲解当前片段"
            else:
                badge, title = "●  赛后回放", "正在播放本局回放"
            badge_tone, hero_tone = "info", "info"
        elif automatic:
            badge = f"●  自动运行中 · {phase_text}" if phase_text else "●  自动运行中"
            if is_recording and phase in _ACTIVE_PHASES:
                title = "正在录制本局对战"
            elif is_recording:
                title = "正在录制整局录像"
            elif phase in _ACTIVE_PHASES:
                title = "对局进行中"
            elif phase in _ENDED_PHASES and state.get("highlights_processing"):
                title = "正在整理本局精彩片段"
            elif phase in _ENDED_PHASES:
                title = "本局已结束"
            elif phase in _STARTING_PHASES:
                title = "检测到下一局开场"
            else:
                title = "自动回放已就绪"
            badge_tone, hero_tone = "accent", "accent"
        elif mode in {"paused", "pause"}:
            badge = f"●  已暂停 · {phase_text}" if phase_text else "●  已暂停"
            badge_tone, title, hero_tone = "warning", "自动控制已暂停", ""
        elif running:
            observing = True
            badge = f"●  {_OBSERVE_TITLE} · {phase_text}" if phase_text else f"●  {_OBSERVE_TITLE}"
            badge_tone, title, hero_tone = "info", _OBSERVE_TITLE, "info"
        else:
            badge, badge_tone, title, hero_tone = "●  待机", "muted", "自动回放尚未开启", ""

        if connected and state.get("battle_sample_debug"):
            badge += " · 调试模式"
        self.state_badge.setText(badge)
        self.state_badge.setAccessibleName("运行状态，" + badge.removeprefix("●").strip())
        self.state_badge.setToolTip(_OBSERVE_DESC if observing else "")
        _set_property(self.state_badge, "tone", badge_tone)
        self.headline.setText(title)
        _set_property(self.headline, "tone", "danger" if failed else "")
        _set_property(self.hero, "tone", hero_tone)
        self.hero.sync_motion()
        self.hero.update()
        _set_property(w.reason, "tone", "danger" if failed else "")
        w.reason.setVisible(bool(w.reason.text().strip()))
        self.observe_hint.setVisible(observing and _OBSERVE_DESC not in w.reason.text())

        # Live upper-right readout: strictly truthful live counters, never fabricated timers.
        match_id = state.get("match_id")
        event_count = w.events.rowCount()
        clip_count = w.clips.rowCount()
        view_match_id = str(getattr(view, "match_id", "") or "") if view is not None else ""
        showing_live = (
            bool(match_id) and (not view_match_id or view_match_id == str(match_id))
        ) or (not view_match_id and (event_count > 0 or clip_count > 0))
        if connected and not failed and showing_live and self.window.width() >= 700:
            self.hero_metric_label.setText("本局实时记录")
            self.hero_metric_value.setText(f"{event_count} 条事件")
            sub = []
            if clip_count > 0:
                sub.append(f"{clip_count} 段片段")
            if is_recording:
                sub.append("整局录制中")
            elif w.cfg.record_full_matches and automatic:
                sub.append("整局录制待命")
            self.hero_metric_sub.setText(" · ".join(sub) if sub else "等待精彩片段")
            self.hero_metric_box.show()
        else:
            self.hero_metric_box.hide()

        # Hero bottom-left factual chips.
        rec_tip = w.full_record_status.text()
        if is_recording and not w.cfg.record_full_matches:
            self.chip_record.set_state("本局录完后关闭", "muted", "ring", rec_tip)
        elif is_recording:
            self.chip_record.set_state("整局录制 进行中", "accent", "dot", rec_tip)
        elif w.cfg.record_full_matches:
            skipped = "跳过" in rec_tip or "异常" in rec_tip or "失败" in rec_tip
            if skipped and running:
                self.chip_record.set_state("整局录制 已跳过", "warning", "dot", rec_tip)
            else:
                self.chip_record.set_state("整局录制 已开启", "accent" if connected else "muted", "check", rec_tip)
        else:
            self.chip_record.set_state("整局录制 未启用", "muted", "ring", rec_tip)

        if connected and state.get("buffer_ready"):
            self.chip_buffer.set_state("回放缓冲 已就绪", "accent", "check")
        elif running and state.get("auto_buffer_preparing"):
            self.chip_buffer.set_state("回放缓冲 启动中", "warning", "dot")
        elif connected:
            self.chip_buffer.set_state("回放缓冲 未启动", "muted", "ring")
        else:
            self.chip_buffer.set_state(f"回放缓冲 {w.cfg.buffer_seconds:g} 秒", "muted", "ring")

        groups_count = len(w.replay_panel.groups)
        pending_saves = int(state.get("pending_saves", 0) or 0)
        if not w._ready:
            self.chip_extra.set_state("识别模板 未校准", "warning", "dot")
        elif connected and pending_saves > 0:
            self.chip_extra.set_state(f"待保存 {pending_saves} 段", "info", "dot")
        elif groups_count > 0:
            self.chip_extra.set_state(f"回放资料库已存 {groups_count} 局", "info", "check")
        else:
            self.chip_extra.set_state("识别模板 已就绪", "info", "check")

        if w._disconnect_requested:
            pill, pill_tone = "OBS 断开中…", "warning"
        elif connecting and not w._run_failed:
            pill, pill_tone = "OBS 连接中…", "warning"
        elif connected:
            pill, pill_tone = "OBS 已连接", "success"
        else:
            pill, pill_tone = "OBS 未连接", "danger" if failed else "muted"
        self.connection_pill.setText(pill)
        _set_property(self.connection_pill, "tone", pill_tone)

        # Emergency restore button: clean single-stroke hierarchy across standby, active, and broadcasting states.
        restore_role = "primary" if broadcasting else "danger"
        _set_property(self.restore, "role", restore_role)
        _set_property(self.restore, "standby", not running)

        w.setup_button.setVisible(not running or failed)
        self.setup_card.setVisible(True)

    def _storage_finished(self, result):
        key, used, free, total, generation = result
        if self.window._close_pending or key != self._storage_key or generation != self._storage_seq:
            return
        self._storage_job = None
        self._storage_snapshot = {"managed": used, "free": free, "total": total}
        self._render_storage_snapshot()

    def _render_storage_snapshot(self):
        snap = self._storage_snapshot
        if snap is None:
            return
        managed = snap["managed"]
        free = snap["free"]
        total = snap["total"]
        limit_bytes = _storage_limit_bytes(self.window.cfg)
        self._storage_limit_shown = limit_bytes

        if managed is None:
            self.storage_figure.hide()
            self.storage_bar.hide()
            if free is None:
                self.storage_summary.setText("暂时无法读取磁盘空间；请检查保存位置。")
                self.storage_disk.hide()
            else:
                self.storage_summary.setText("暂时无法读取受自动清理录像占用；请检查数据目录。")
                self.storage_disk.setText(f"磁盘剩余 {free / 1024**3:.1f} GB")
                self.storage_disk.setToolTip(
                    f"所在磁盘可用 {free / 1024**3:.1f} GB / 共 {total / 1024**3:.0f} GB" if total else ""
                )
                _set_property(self.storage_disk, "tone", "warning" if (total and free / total < 0.1) else "")
                self.storage_disk.show()
            return

        self.storage_figure.setText(_fmt_managed(managed))
        self.storage_figure.show()

        if limit_bytes > 0:
            ratio = managed / limit_bytes
            limit_text = _fmt_gb(limit_bytes)
            if managed > limit_bytes:
                over = managed - limit_bytes
                self.storage_summary.setText(f"/ {limit_text} · 已超额 {_fmt_managed(over)}")
                self.storage_bar.setValue(1000)
                _set_property(self.storage_bar, "tone", "danger")
                self.storage_bar.setToolTip(
                    f"受自动清理录像占用 {_fmt_managed(managed)} / 保存上限 {limit_text}（{ratio:.0%}，已超额 {_fmt_managed(over)}）"
                )
            else:
                self.storage_summary.setText(f"/ {limit_text} 上限")
                self.storage_bar.setValue(round(max(0.0, min(1.0, ratio)) * 1000))
                _set_property(self.storage_bar, "tone", "warning" if ratio >= 0.85 else "")
                self.storage_bar.setToolTip(
                    f"受自动清理录像占用 {_fmt_managed(managed)} / 保存上限 {limit_text}（{ratio:.0%}）"
                )
            self.storage_bar.show()
        else:
            self.storage_summary.setText("受自动清理录像 · 不设上限")
            self.storage_bar.hide()

        if free is not None:
            self.storage_disk.setText(f"磁盘剩余 {free / 1024**3:.1f} GB")
            self.storage_disk.setToolTip(
                f"所在磁盘可用 {free / 1024**3:.1f} GB / 共 {total / 1024**3:.0f} GB" if total else ""
            )
            _set_property(self.storage_disk, "tone", "warning" if (total and free / total < 0.1) else "")
            self.storage_disk.show()
        else:
            self.storage_disk.setText("暂时无法读取磁盘剩余空间")
            self.storage_disk.setToolTip("")
            _set_property(self.storage_disk, "tone", "")
            self.storage_disk.show()

    def eventFilter(self, watched, event):
        if watched is self.window and event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.responsive()
        elif watched is self.window.clips and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.window.open_overview_clip(self.window.clips.currentRow())
                return True
        elif watched is self.window.events and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                row = self.window.events.currentRow()
                if _event_row_linked(self.window.events, row):
                    self.window.open_overview_event(row)
                return True
        elif watched is self.window.events.viewport():
            etype = event.type()
            if etype == QEvent.Type.MouseMove:
                idx = self.window.events.indexAt(event.position().toPoint())
                row = idx.row() if idx.isValid() else -1
                linked = _event_row_linked(self.window.events, row)
                new_hover = row if linked else -1
                if new_hover != self._event_delegate.hover_row:
                    self._event_delegate.hover_row = new_hover
                    self.window.events.viewport().update()
                self.window.events.viewport().setCursor(
                    Qt.CursorShape.PointingHandCursor if linked else Qt.CursorShape.ArrowCursor
                )
            elif etype == QEvent.Type.Leave:
                if self._event_delegate.hover_row != -1:
                    self._event_delegate.hover_row = -1
                    self.window.events.viewport().update()
                self.window.events.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        elif watched in (getattr(self, "recent_older_button", None), getattr(self, "recent_newer_button", None)):
            etype = event.type()
            if etype == QEvent.Type.KeyPress:
                if event.key() == Qt.Key.Key_Left:
                    if self.recent_older_button.isEnabled():
                        self._move_overview_match(1)
                    return True
                if event.key() == Qt.Key.Key_Right:
                    if self.recent_newer_button.isEnabled():
                        self._move_overview_match(-1)
                    return True
            elif etype in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
                keyboard = etype == QEvent.Type.FocusIn and event.reason() in (
                    Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason,
                    Qt.FocusReason.ShortcutFocusReason,
                )
                _set_property(watched, "keyboardFocus", keyboard)
                watched.update()
        if (
            event.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut)
            and watched in (*self.page_buttons, self.update_button, self.window.settings_button)
        ):
            keyboard = event.type() == QEvent.Type.FocusIn and event.reason() in (
                Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason, Qt.FocusReason.ShortcutFocusReason
            )
            _set_property(watched, "keyboardFocus", keyboard)
        return False

    def responsive(self):
        width = self.window.width()
        narrow = width < 1120
        footer_gap = CONTROL_GAP if width < 900 or self.window.height() < 680 else ROW_GAP
        self.content_layout.setSpacing(footer_gap)
        self.safety.layout().setContentsMargins(SECTION_GAP, footer_gap, SECTION_GAP, 0)
        hero_inner = width - (40 if narrow else 260) - 56
        compact_hero = hero_inner < 780
        self.actions.setDirection(QBoxLayout.Direction.TopToBottom if width < 580 else QBoxLayout.Direction.LeftToRight)
        if compact_hero != self._compact_hero:
            self._compact_hero = compact_hero
            self.hero_bottom.setDirection(
                QBoxLayout.Direction.TopToBottom if compact_hero else QBoxLayout.Direction.LeftToRight
            )
            self.hero_bottom.setSpacing(ROW_GAP if compact_hero else SECTION_GAP)
            self.chips_row.setSpacing(12 if compact_hero else 18)
        if narrow == self._narrow:
            self._sync_compact_navigation()
            return
        self._narrow = narrow
        self.art_slot.setVisible(not narrow)
        self.sidebar_art.setVisible(not narrow)
        self.nav_layout.setStretch(self._nav_spacer_index, 1 if narrow else 0)
        self.refresh_sidebar_art()
        self._hero_layout.setContentsMargins(22, 18, 22, 18) if narrow else self._hero_layout.setContentsMargins(28, 24, 28, 22)
        self.outer.setDirection(QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight)
        self.nav_layout.setDirection(QBoxLayout.Direction.LeftToRight if narrow else QBoxLayout.Direction.TopToBottom)
        self.nav.setMinimumWidth(0 if narrow else 192)
        self.nav.setMaximumWidth(16777215 if narrow else 192)
        self.nav_layout.setContentsMargins(12 if narrow else 14, 8 if narrow else 24, 12 if narrow else 14, 8 if narrow else 18)
        self.nav_layout.setSpacing(8 if narrow else 10)
        for button in self.page_buttons:
            button.setSizePolicy(QSizePolicy.Policy.Minimum if narrow else QSizePolicy.Policy.Expanding,
                                 QSizePolicy.Policy.Fixed)
        self.brand_row.setContentsMargins(0 if narrow else 4, 0, 4, 0)
        self.brand_lockup.set_compact(narrow)
        self.nav_brand_gap.setVisible(not narrow)
        self.nav_divider.setVisible(not narrow)
        self.update_button.setSizePolicy(
            QSizePolicy.Policy.Maximum if narrow else QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )
        _set_property(self.nav, "compact", narrow)
        _set_property(self.home_button, "compact", narrow)
        _set_property(self.vault_button, "compact", narrow)
        _set_property(self.analysis_button, "compact", narrow)
        _set_property(self.update_button, "compact", narrow)
        _set_property(self.window.settings_button, "compact", narrow)
        self._sync_compact_navigation()
        self.columns.setDirection(QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight)
        self.content_layout.setContentsMargins(20 if narrow else 34, 12 if narrow else 24, 20 if narrow else 34, 10 if narrow else 18)

    def apply_theme(self):
        c = theme_colors()
        self.window.analysis_room.refresh_theme()
        self.corner.tile.refresh_theme()
        dark = _is_dark(c)
        from .ui_surfaces import menu_styles
        from .ui_theme import chevron_path
        arrow = chevron_path()

        nav_bg = _mix(c["window"], "#000000", 0.24) if dark else c["surface"]
        hairline = _mix(c["border"], c["surface"], 0.62 if dark else 0.45)
        nav_line = _mix(c["border"], c["window"], 0.68 if dark else 0.48)
        hero_bg = _mix(c["surface"], c["raised"], 0.18) if dark else c["surface"]
        hero_border = _mix(c["border"], c["surface"], 0.48 if dark else 0.35)
        hero_accent_border = _mix(c["accent"], c["surface"], 0.62 if dark else 0.56)
        hero_info_border = _mix(c["info"], c["surface"], 0.58)
        hero_danger_border = _mix(c["danger"], c["surface"], 0.45 if dark else 0.48)

        accent_pill_bg = _mix(c["accent_fill"], c["surface"], 0.86 if dark else 0.66)
        accent_pill_border = _mix(c["accent"], c["surface"], 0.68 if dark else 0.58)
        info_pill_bg = _mix(c["info"], c["surface"], 0.86 if dark else 0.88)
        warning_pill_bg = _mix(c["warning"], c["surface"], 0.86 if dark else 0.88)
        danger_pill_bg = _mix(c["danger"], c["surface"], 0.86 if dark else 0.89)
        danger_pill_border = _mix(c["danger"], c["surface"], 0.62 if dark else 0.68)
        danger_hover_bg = _mix(c["danger"], c["surface"], 0.76 if dark else 0.82)
        muted_pill_bg = _mix(c["raised"], c["surface"], 0.30)

        row_sep = _mix(c["border"], c["surface"], 0.72 if dark else 0.62)

        # Clean single-border surface tokens for the emergency restore safety button.
        restore_standby_bg = c["surface"]
        restore_standby_border = _mix(c["border"], c["surface"], 0.18 if dark else 0.15)
        restore_standby_text = _mix(c["text"], c["muted"], 0.35)
        restore_standby_hover_bg = _mix(c["danger"], c["surface"], 0.91 if dark else 0.94)
        restore_standby_press_bg = _mix(c["danger"], c["surface"], 0.84 if dark else 0.88)

        restore_danger_press_bg = _mix(c["danger"], c["surface"], 0.68 if dark else 0.75)

        self.brand_lockup.apply_theme()
        self._refresh_nav_icons()
        self._refresh_preview_toggle()
        self.preview_chevron.update()
        self.details_indicator.update()
        self.recent_arrow.update()
        self.recent_older_button.update()
        self.recent_newer_button.update()
        self.event_tabs.tabBar().update()
        self.window.events.viewport().update()
        for chip in (self.chip_record, self.chip_buffer, self.chip_extra):
            chip.refresh_theme()
        self._debug_switch.update()
        self.debug_toggle.update()
        self.hero.update()

        self.window.setStyleSheet(f"""
            QWidget#desktopShell QWidget {{ font-size: 14px; }}
            QWidget#desktopShell {{ background: {c['window']}; color: {c['text']}; font-size: 14px; }}
            QWidget#overviewBody {{ background: transparent; }}

            QFrame#navigation {{ background: {nav_bg}; border: none; border-right: 1px solid {nav_line}; }}
            QFrame#navigation[compact='true'] {{ border-right: none; border-bottom: 1px solid {nav_line}; }}
            QFrame#navDivider {{ background: {nav_line}; border: none; margin: 0px 8px; }}
            QFrame#heroDivider {{ background: {row_sep}; border: none; }}

            QFrame#surface {{ background: {c['surface']}; border-radius: 18px; border: 1px solid {hairline}; }}
            QFrame#hero {{ background: {hero_bg}; border-radius: 20px; border: 1px solid {hero_border}; }}
            QFrame#hero[tone='accent'] {{ border-color: {hero_accent_border}; }}
            QFrame#hero[tone='info'] {{ border-color: {hero_info_border}; }}
            QFrame#hero[tone='danger'] {{ border-color: {hero_danger_border}; }}

            QFrame#safetyFooter {{ background: transparent; border: none; }}
            QFrame#safetyFooter[divider='true'] {{ border-top: 1px solid {nav_line}; }}

            QDialog QWidget {{ font-size: 14px; }}
            QDialog {{ background: {c['window']}; color: {c['text']}; }}
            QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ background: {c['surface']}; color: {c['text']};
                border: 1px solid {c['border']}; border-radius: 8px; padding: 7px; }}
            QComboBox::drop-down {{ border: none; width: 24px; }}
            QComboBox::down-arrow {{ image: url("{arrow}"); width: 16px; height: 16px; }}
            QComboBox QAbstractItemView {{ background: {c['surface']}; color: {c['text']}; selection-background-color: {c['selection']}; }}
            QGroupBox {{ color: {c['text']}; background: {c['surface']}; border: none; border-radius: 12px; margin-top: 16px; padding-top: 16px; }}
            QGroupBox::title {{ subcontrol-origin: margin; left: 12px; }}
            #settingsPages QGroupBox[settingsCard='true'] {{ border-radius: 16px; margin-top: 0; padding-top: 0; }}
            #settingsPages QLineEdit, #settingsPages QSpinBox, #settingsPages QDoubleSpinBox,
            #settingsPages QComboBox {{ background: {c['raised']}; border: 1px solid transparent;
                min-height: 24px; padding: 4px 8px; border-radius: 8px; }}
            #settingsPages QLineEdit:focus, #settingsPages QSpinBox:focus,
            #settingsPages QDoubleSpinBox:focus, #settingsPages QComboBox:focus {{ border: 1px solid {c['accent']}; }}
            #settingsPages QComboBox {{ padding-right: 32px; }}
            #settingsPages QComboBox[segmentedChoice='true'] {{ background: transparent; border: none; padding: 0px; min-height: 0px; }}
            #settingsPages QComboBox[segmentedChoice='true']:focus {{ background: transparent; border: none; padding: 0px; min-height: 0px; }}
            #settingsPages QLabel[role='hint'] {{ font-size: 12px; color: {c['muted']}; }}
            #settingsPages QLabel[role='cardTitle'] {{ font-size: 13px; font-weight: 600; color: {c['muted']}; }}
            #settingsPages QCheckBox {{ spacing: 10px; min-height: 32px; color: {c['text']}; }}
            #settingsPages QCheckBox::indicator {{ width: 40px; height: 28px; image: none; background: transparent; border: none; }}
            QCheckBox[animatedSwitch='true'] {{ spacing: 10px; min-height: 28px; padding: 0; margin: 0;
                color: {c['text']}; background: transparent; border: none; outline: none; }}
            QCheckBox[animatedSwitch='true']:focus {{ border: none; outline: none; }}
            QCheckBox[animatedSwitch='true']:disabled {{ color: {c['disabled']}; }}
            QCheckBox[animatedSwitch='true']::indicator,
            QCheckBox[animatedSwitch='true']::indicator:checked,
            QCheckBox[animatedSwitch='true']::indicator:unchecked,
            QCheckBox[animatedSwitch='true']::indicator:hover,
            QCheckBox[animatedSwitch='true']::indicator:pressed,
            QCheckBox[animatedSwitch='true']::indicator:disabled {{
                width: 40px; height: 28px; image: none; background: transparent; border: none;
            }}

            QLabel {{ color: {c['text']}; background: transparent; }}
            #desktopShell QLabel[role='muted'] {{ color: {c['muted']}; }}
            #desktopShell QLabel[role='caption'] {{ color: {c['muted']}; font-size: 13px; }}
            #desktopShell QLabel[role='caption'][tone='warning'] {{ color: {c['warning']}; }}
            #desktopShell QLabel[role='footerNotice'] {{ color: {c['muted']}; font-size: 13px; }}
            #desktopShell QLabel[role='emptyHint'] {{ color: {c['muted']}; padding: 14px 2px; }}
            #desktopShell QLabel[role='eyebrow'] {{ color: {c['muted']}; font-size: 13px; font-weight: 600; }}
            #desktopShell QLabel[role='heading'] {{ font-size: 26px; font-weight: 700; color: {c['text']}; }}
            #desktopShell QLabel[role='brand'] {{ font-size: 16px; font-weight: 650; color: {c['text']}; }}
            #desktopShell QLabel[role='subtitle'] {{ font-size: 17px; font-weight: 650; color: {c['text']}; }}

            #desktopShell QLabel[role='status'] {{ font-size: 26px; font-weight: 700; color: {c['text']}; }}
            #desktopShell QLabel[role='status'][tone='danger'] {{ color: {c['danger']}; }}
            #desktopShell QLabel[role='heroReason'] {{ color: {c['muted']}; font-size: 14px; }}
            #desktopShell QLabel[role='heroReason'][tone='danger'] {{ color: {c['text']}; }}

            #desktopShell QLabel[role='stateBadge'] {{ background: {muted_pill_bg}; color: {c['muted']};
                border-radius: 11px; padding: 4px 11px; font-size: 12px; font-weight: 600; }}
            #desktopShell QLabel[role='stateBadge'][tone='accent'] {{ background: {accent_pill_bg}; color: {c['accent']}; }}
            #desktopShell QLabel[role='stateBadge'][tone='info'] {{ background: {info_pill_bg}; color: {c['info']}; }}
            #desktopShell QLabel[role='stateBadge'][tone='warning'] {{ background: {warning_pill_bg}; color: {c['warning']}; }}
            #desktopShell QLabel[role='stateBadge'][tone='danger'] {{ background: {danger_pill_bg}; color: {c['danger']}; }}

            #desktopShell QLabel[role='metricLabel'] {{ color: {c['muted']}; font-size: 12px; font-weight: 500; }}
            #desktopShell QLabel[role='metricValue'] {{ color: {c['text']}; font-size: 24px; font-weight: 700; }}
            #desktopShell QLabel[role='metricSub'] {{ color: {c['muted']}; font-size: 12px; }}
            #desktopShell QLabel[role='bigMetric'] {{ color: {c['text']}; font-size: 24px; font-weight: 700; }}

            #desktopShell QLabel[role='chipText'] {{ color: {c['muted']}; font-size: 13px; font-weight: 500; }}
            #desktopShell QLabel[role='chipText'][tone='accent'] {{ color: {c['text']}; }}
            #desktopShell QLabel[role='chipText'][tone='info'] {{ color: {c['text']}; }}
            #desktopShell QLabel[role='chipText'][tone='warning'] {{ color: {c['warning']}; }}

            #desktopShell QLabel[role='obsConnection'] {{ background: {c['surface']};
                border: 1px solid {c['border']}; border-radius: 11px; padding: 3px 10px;
                color: {c['muted']}; font-size: 12px; font-weight: 500; }}
            #desktopShell QLabel[role='obsConnection'][tone='success'] {{ color: {c['success']}; border-color: {c['success']}; }}
            #desktopShell QLabel[role='obsConnection'][tone='warning'] {{ color: {c['warning']}; border-color: {c['warning']}; }}
            #desktopShell QLabel[role='obsConnection'][tone='danger'] {{ color: {c['danger']}; border-color: {c['danger']}; }}

            #desktopShell QLabel[role='highlightPill'] {{ background: {accent_pill_bg}; color: {c['accent']};
                border: 1px solid {accent_pill_border}; border-radius: 12px; padding: 5px 12px; font-size: 12px; font-weight: 600; }}
            #desktopShell QLabel[role='liveHint'] {{ color: {c['muted']}; font-size: 12px; font-weight: 600; }}
            #desktopShell QLabel[role='liveHint'][tone='accent'] {{ color: {c['accent']}; }}
            #desktopShell QLabel[role='kvKey'] {{ color: {c['muted']}; font-size: 14px; }}
            #desktopShell QLabel[role='kvVal'] {{ color: {c['text']}; font-size: 14px; font-weight: 500; }}

            #desktopShell QLabel#recentCover {{ background: transparent; border-radius: 12px; }}
            #desktopShell QFrame#matchPager {{ background: {_mix(c['raised'], c['surface'], 0.48)};
                border: 1px solid {hairline}; border-radius: 10px; }}
            #desktopShell QLabel[role='pagerPosition'] {{ color: {c['muted']}; font-size: 12px;
                font-weight: 600; padding: 0px 6px; }}
            #desktopShell QLabel[role='pagerPosition'][tone='accent'] {{ color: {c['accent']}; }}
            #desktopShell QPushButton[role='pagerNav'] {{ background: transparent; border: none;
                padding: 0px; margin: 0px; border-radius: 7px; }}
            #desktopShell QPushButton[role='pagerNav']:hover,
            #desktopShell QPushButton[role='pagerNav']:focus {{ background: transparent; border: none; }}
            #desktopShell QWidget#eventTabPage {{ background: transparent; border: none; }}
            #desktopShell QProgressBar {{ background: {c['raised']}; border: none; border-radius: 3px; }}
            #desktopShell QProgressBar::chunk {{ background: {c['accent_fill']}; border-radius: 3px; }}
            #desktopShell QProgressBar[tone='warning']::chunk {{ background: {c['warning']}; }}
            #desktopShell QProgressBar[tone='danger']::chunk {{ background: {c['danger']}; }}

            QPushButton, QToolButton {{ color: {c['text']}; background: {c['raised']}; border: 1px solid transparent;
                border-radius: 12px; padding: 9px 16px; font-weight: 500; }}
            QPushButton:focus, QToolButton:focus {{ border: 2px solid {c['accent']}; padding: 8px 15px; }}
            QPushButton:hover, QToolButton:hover {{ background: {c['hover']}; }}
            QPushButton:disabled, QToolButton:disabled {{ color: {c['disabled']}; }}

            QPushButton[role='primary'] {{ font-weight: 650; }}
            QPushButton[role='primary']:disabled {{ font-weight: 400; }}

            QPushButton[role='heroNeutral'] {{ background: {c['raised']}; color: {c['text']}; font-weight: 600;
                border: 1px solid {hairline}; padding: 9px 18px; }}
            QPushButton[role='heroNeutral']:hover {{ background: {c['hover']}; }}
            QPushButton[role='heroNeutral']:focus {{ border: 2px solid {c['accent']}; padding: 8px 17px; }}

            QPushButton[role='dangerSoft'] {{ background: {danger_pill_bg}; color: {c['danger']}; font-weight: 600;
                border: 1px solid {danger_pill_border}; padding: 9px 16px; }}
            QPushButton[role='dangerSoft']:hover {{ background: {danger_hover_bg}; }}
            QPushButton[role='dangerSoft']:focus {{ border: 2px solid {c['danger']}; padding: 8px 15px; }}

            QPushButton[role='danger'] {{ background: {danger_pill_bg}; color: {c['danger']}; font-weight: 600;
                border: 1px solid {danger_pill_border}; padding: 9px 16px; }}
            QPushButton[role='danger']:hover {{ background: {danger_hover_bg}; }}
            QPushButton[role='danger']:focus {{ border: 2px solid {c['danger']}; padding: 8px 15px; }}
            QPushButton[role='danger'][standby='true'] {{ background: transparent; border-color: transparent;
                color: {c['muted']}; font-weight: 500; }}
            QPushButton[role='danger'][standby='true']:hover {{ background: {c['hover']}; color: {c['danger']}; }}

            QPushButton[safetyAction='true'][role='danger'] {{
                background: {danger_pill_bg};
                color: {c['danger']}; font-weight: 600; border-radius: 12px; padding: 9px 18px;
                border: 1px solid {danger_pill_border}; }}
            QPushButton[safetyAction='true'][role='danger']:hover {{
                background: {danger_hover_bg}; border-color: {c['danger']}; }}
            QPushButton[safetyAction='true'][role='danger']:pressed {{
                background: {restore_danger_press_bg}; border-color: {c['danger']}; }}
            QPushButton[safetyAction='true'][role='danger']:focus {{
                border: 2px solid {c['accent']}; padding: 8px 17px; }}
            QPushButton[safetyAction='true'][role='danger']:disabled {{
                background: {c['raised']}; color: {c['disabled']}; font-weight: 400;
                border: 1px solid {hairline}; }}

            QPushButton[safetyAction='true'][role='danger'][standby='true'] {{
                background: {restore_standby_bg};
                color: {restore_standby_text}; font-weight: 500; border-radius: 12px; padding: 9px 18px;
                border: 1px solid {restore_standby_border}; }}
            QPushButton[safetyAction='true'][role='danger'][standby='true']:hover {{
                background: {restore_standby_hover_bg}; color: {c['danger']};
                border-color: {danger_pill_border}; }}
            QPushButton[safetyAction='true'][role='danger'][standby='true']:pressed {{
                background: {restore_standby_press_bg}; color: {c['danger']};
                border-color: {c['danger']}; }}
            QPushButton[safetyAction='true'][role='danger'][standby='true']:focus {{
                border: 2px solid {c['accent']}; padding: 8px 17px; }}
            QPushButton[safetyAction='true'][role='danger'][standby='true']:disabled {{
                background: {c['raised']}; color: {c['disabled']}; font-weight: 400;
                border: 1px solid {hairline}; }}

            QPushButton[role='subtleAction'] {{ background: {c['raised']}; color: {c['text']}; border-radius: 13px;
                padding: 7px 14px; font-size: 13px; font-weight: 500; border: 1px solid {hairline}; }}
            QPushButton[role='subtleAction'][trailingArrow='true'] {{ padding: 7px 32px 7px 14px; }}
            QPushButton[role='subtleAction']:hover {{ background: {c['hover']}; }}
            QPushButton[role='subtleAction']:focus {{ border: 2px solid {c['accent']}; padding: 6px 13px; }}
            QPushButton[role='subtleAction'][trailingArrow='true']:focus {{ border: 2px solid {c['accent']}; padding: 6px 31px 6px 13px; }}

            QPushButton[role='link'] {{ background: transparent; color: {c['accent_text']}; border: 1px solid transparent;
                padding: 4px 9px; border-radius: 8px; font-size: 13px; font-weight: 600; }}
            QPushButton[role='link']:hover {{ background: {c['accent_soft']}; }}
            QPushButton[role='link']:focus {{ border: 2px solid {c['accent']}; padding: 3px 8px; }}

            QPushButton[role='row'] {{ text-align: left; background: transparent; border: 1px solid transparent;
                padding: 11px 38px 11px 12px; border-radius: 12px; font-weight: 500; }}
            QPushButton[role='row']:hover, QPushButton[role='row']:checked {{ background: {c['raised']}; }}
            QPushButton[role='row']:focus {{ border: 2px solid {c['accent']}; padding: 10px 37px 10px 11px; }}

            QPushButton[role='nav'] {{ text-align: left; background: transparent; color: {c['muted']};
                border: 2px solid transparent; padding: 0 10px; margin: 0; border-radius: 9px;
                min-height: 36px; max-height: 36px; font-size: 16px; font-weight: 550; }}
            QPushButton[role='nav'][compact='true'] {{ text-align: center; padding: 0 10px;
                min-height: 32px; max-height: 32px; font-size: 15px; }}
            QPushButton[role='nav']:hover {{ background: {c['hover']}; color: {c['text']}; }}
            QPushButton[role='nav']:pressed {{ background: {c['raised']}; color: {c['text']}; }}
            QPushButton[role='nav']:checked {{ background: {c['nav_bg']}; color: {c['nav_ink']}; font-weight: 650; }}
            QPushButton[role='nav']:checked:hover, QPushButton[role='nav'][compact='true']:checked {{
                border: 1px solid {c['nav_focus']}; padding: 1px 11px; }}
            QPushButton[role='nav'][keyboardFocus='true']:focus {{
                border: 2px solid {c['nav_focus']}; padding: 0 10px; }}

            QPushButton[role='updateNav'] {{ text-align: left; background: {c['nav_bg']}; color: {c['nav_mark']};
                border: 1px solid transparent; padding: 8px 12px; border-radius: 11px; font-size: 13px; font-weight: 600; }}
            QPushButton[role='updateNav'][compact='true'] {{ padding: 6px 10px; border-radius: 10px; }}
            QPushButton[role='updateNav']:hover {{ background: {c['nav_bg']}; border-color: {c['nav_focus']}; }}
            QPushButton[role='updateNav']:focus {{ border: 1px solid {c['nav_focus']}; padding: 8px 12px; }}
            QPushButton[role='updateNav'][compact='true']:focus {{ padding: 6px 10px; }}
            QPushButton[role='updateNav'][keyboardFocus='true']:focus {{ border: 2px solid {c['nav_focus']}; padding: 7px 11px; }}
            QPushButton[role='updateNav'][compact='true'][keyboardFocus='true']:focus {{ padding: 5px 9px; }}

            QPushButton[role='disclosure'], QToolButton[role='disclosure'] {{ text-align: left; color: {c['muted']};
                background: transparent; font-weight: 600; font-size: 13px; padding: 8px 10px 8px 6px; border-radius: 8px; }}
            QPushButton[role='disclosure']:hover, QToolButton[role='disclosure']:hover {{ color: {c['text']}; background: {c['hover']}; }}
            QPushButton[role='disclosure']:checked, QToolButton[role='disclosure']:checked {{ color: {c['text']}; }}
            QPushButton[role='disclosure']:focus, QToolButton[role='disclosure']:focus {{ border: 2px solid {c['accent']}; padding: 7px 9px 7px 5px; }}

            QTabWidget::pane {{ border: none; background: transparent; }}
            QTabWidget#workspacePages::pane {{ border: none; }}
            QScrollArea {{ border: none; background: transparent; }}

            QListWidget#settingsNavigation {{ background: transparent; color: {c['muted']}; border: none; outline: none; }}
            QListWidget#settingsNavigation::item {{ padding: 12px 10px; border-radius: 8px; }}
            QListWidget#settingsNavigation::item:hover {{ background: {c['hover']}; color: {c['text']}; }}
            QListWidget#settingsNavigation::item:selected {{ background: {c['nav_bg']}; color: {c['nav_ink']}; border-left: 3px solid {c['nav_mark']}; }}

            QTableWidget {{ border: none; background: transparent; color: {c['text']};
                gridline-color: transparent; selection-background-color: {c['selection']};
                selection-color: {c['text']}; outline: none; }}
            QTableWidget::item {{ border: none; border-bottom: 1px solid {row_sep}; padding: 8px 12px; }}
            QTableWidget::item:selected {{ background: {c['selection']}; }}
            QHeaderView {{ background: transparent; border: none; }}
            QHeaderView::section {{ background: transparent; color: {c['muted']}; border: none;
                border-bottom: 1px solid {row_sep}; padding: 7px 12px 8px 12px; font-size: 12px; font-weight: 600; }}
            OverviewTable QHeaderView::section {{ border-right: 1px solid {row_sep}; }}
            QTableCornerButton::section {{ background: transparent; border: none; }}

            QTabBar::tab {{ background: transparent; color: {c['muted']}; padding: 7px 14px;
                margin-right: 6px; border: 1px solid transparent; border-radius: 9px; font-size: 13px; font-weight: 500; }}
            QTabBar::tab:hover {{ color: {c['text']}; background: {c['hover']}; }}
            QTabBar::tab:selected {{ color: {c['nav_ink']}; background: {c['nav_bg']}; font-weight: 600; }}
            QTabBar::tab:focus, QTabBar::tab:selected:focus {{ border: 2px solid {c['nav_focus']}; padding: 6px 13px; }}
            QTabWidget#eventTabs::pane {{ border: none; background: transparent; margin: 0px; padding: 0px; }}
            QTabWidget#eventTabs::tab-bar {{ alignment: left; }}
            QTabBar#eventTabBar {{ background: transparent; border: none; }}
            QTabBar#eventTabBar::tab,
            QTabBar#eventTabBar::tab:hover,
            QTabBar#eventTabBar::tab:selected,
            QTabBar#eventTabBar::tab:focus,
            QTabBar#eventTabBar::tab:selected:focus {{
                background: transparent; border: none; margin: 0px; padding: 0px; }}

            QScrollBar:vertical {{ width: 6px; background: transparent; }}
            QScrollBar::handle:vertical {{ background: {c['border']}; border-radius: 3px; min-height: 28px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar:horizontal {{ height: 6px; background: transparent; }}
            QScrollBar::handle:horizontal {{ background: {c['border']}; border-radius: 3px; min-width: 28px; }}
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
        """ + primary_button_styles("QPushButton[role='primary']", c, padding=(8, 17)) + menu_styles())
