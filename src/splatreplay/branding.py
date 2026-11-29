"""Shared SplaReplay brand emblem, icon, and responsive lockup widget."""
import math
from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QFontMetricsF, QPainter, QPixmap,
)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget
from .squid_emblem import brand_icon as brand_icon, draw_brand_mark
from .ui_theme import theme_colors, watch_theme

_WORDMARK_TEXT = "SplaReplay"
_SUBTITLE_TEXT = "适配 Splatoon 3"

_WORDMARK_FAMILIES = (
    "Avenir Next",
    "SF Pro Display",
    "Segoe UI Variable Display",
    "Segoe UI",
    "Helvetica Neue",
    "Inter",
    "Noto Sans",
    "DejaVu Sans",
    "Arial",
)

_SUBTITLE_FAMILIES = (
    "PingFang SC",
    "Microsoft YaHei UI",
    "Hiragino Sans GB",
    "Noto Sans CJK SC",
    "Segoe UI",
    "Helvetica Neue",
)

_RESOLVED_WORDMARK_FAMILY = None
_RESOLVED_SUBTITLE_FAMILY = None


def _is_dark(colors):
    return QColor(colors["window"]).lightness() < 128


def _pick_family(candidates):
    try:
        available = set(QFontDatabase.families())
    except Exception:
        available = set()
    for name in candidates:
        if name in available:
            return name
    return ""


def _wordmark_family():
    global _RESOLVED_WORDMARK_FAMILY
    if _RESOLVED_WORDMARK_FAMILY is None:
        _RESOLVED_WORDMARK_FAMILY = _pick_family(_WORDMARK_FAMILIES)
    return _RESOLVED_WORDMARK_FAMILY


def _subtitle_family():
    global _RESOLVED_SUBTITLE_FAMILY
    if _RESOLVED_SUBTITLE_FAMILY is None:
        _RESOLVED_SUBTITLE_FAMILY = _pick_family(_SUBTITLE_FAMILIES)
    return _RESOLVED_SUBTITLE_FAMILY


def brand_pixmap(size=32, *, dark=None, ratio=2.0):
    """Render the brand emblem to a crisp high-DPI QPixmap."""
    px = max(1, round(size * ratio))
    pixmap = QPixmap(px, px)
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    draw_brand_mark(painter, QRectF(0.0, 0.0, float(size), float(size)), dark=dark)
    painter.end()
    return pixmap


class _BrandMarkWidget(QWidget):
    """Resolution-independent vector brand mark rendered directly at native DPI."""

    def __init__(self, size=32, parent=None):
        super().__init__(parent)
        self._size = size
        self._dark = True
        self.setFixedSize(size, size)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_mark_size(self, size):
        if size != self._size:
            self._size = size
            self.setFixedSize(size, size)
            self.update()

    def set_dark(self, dark):
        if dark != self._dark:
            self._dark = dark
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        draw_brand_mark(painter, QRectF(self.rect()), dark=self._dark)
        painter.end()


class _WordmarkLabel(QLabel):
    """Editorial dual-weight 'SplaReplay' wordmark immune to ancestor QSS font overrides."""

    def __init__(self, text=_WORDMARK_TEXT, parent=None):
        super().__init__(text, parent)
        self._pixel_size = 16.0
        self._color = QColor("#F1F5F9")
        self.setWordWrap(False)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_typography(self, pixel_size, color):
        self._pixel_size = float(pixel_size)
        self._color = QColor(color)
        self.updateGeometry()
        self.update()

    def _fonts(self):
        family = _wordmark_family()
        base = QFont(family) if family else QFont(self.font())
        base.setPixelSize(max(10, round(self._pixel_size)))
        base.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -0.35 if self._pixel_size >= 15.0 else -0.25)

        lead = QFont(base)
        lead.setWeight(QFont.Weight.Bold)

        tail = QFont(base)
        tail.setWeight(QFont.Weight.Medium)
        return lead, tail

    def _split_text(self):
        text = self.text()
        if text.startswith("Spla") and len(text) > 4:
            return text[:4], text[4:]
        return text, ""

    def sizeHint(self):
        lead_font, tail_font = self._fonts()
        lead, tail = self._split_text()
        fm_lead = QFontMetricsF(lead_font)
        fm_tail = QFontMetricsF(tail_font)
        width = fm_lead.horizontalAdvance(lead) + (fm_tail.horizontalAdvance(tail) if tail else 0.0)
        height = max(fm_lead.height(), fm_tail.height())
        return QSize(math.ceil(width) + 2, math.ceil(height))

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        lead_font, tail_font = self._fonts()
        lead, tail = self._split_text()
        fm_lead = QFontMetricsF(lead_font)
        baseline = (self.height() + fm_lead.ascent() - fm_lead.descent()) / 2.0

        painter.setPen(self._color)
        painter.setFont(lead_font)
        painter.drawText(QPointF(0.0, baseline), lead)
        if tail:
            offset = fm_lead.horizontalAdvance(lead)
            painter.setFont(tail_font)
            painter.drawText(QPointF(offset, baseline), tail)
        painter.end()


class _SubtitleLabel(QLabel):
    """Crisp compact secondary line immune to ancestor QSS font-size rules."""

    def __init__(self, text=_SUBTITLE_TEXT, parent=None):
        super().__init__(text, parent)
        self._pixel_size = 11.0
        self._color = QColor("#94A3B8")
        self.setWordWrap(False)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_typography(self, pixel_size, color):
        self._pixel_size = float(pixel_size)
        self._color = QColor(color)
        self.updateGeometry()
        self.update()

    def _make_font(self):
        family = _subtitle_family()
        font = QFont(family) if family else QFont(self.font())
        font.setPixelSize(max(9, round(self._pixel_size)))
        font.setWeight(QFont.Weight.Medium)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.2)
        return font

    def sizeHint(self):
        fm = QFontMetricsF(self._make_font())
        return QSize(math.ceil(fm.horizontalAdvance(self.text())) + 2, math.ceil(fm.height()))

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        font = self._make_font()
        fm = QFontMetricsF(font)
        baseline = (self.height() + fm.ascent() - fm.descent()) / 2.0
        painter.setPen(self._color)
        painter.setFont(font)
        painter.drawText(QPointF(0.0, baseline), self.text())
        painter.end()


class BrandLockup(QWidget):
    """Reusable SplaReplay emblem + wordmark + Splatoon 3 subtitle lockup."""

    def __init__(self, parent=None, *, compact=False, mark_size=None):
        super().__init__(parent)
        self.setObjectName("brandLockup")
        self._compact = bool(compact)
        self._custom_mark_size = mark_size
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(10)

        self.mark = _BrandMarkWidget(self._resolved_mark_size(), self)
        self._row.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignVCenter)

        self._text_col = QVBoxLayout()
        self._text_col.setContentsMargins(0, 0, 0, 0)
        self._text_col.setSpacing(1)
        self.title = _WordmarkLabel(_WORDMARK_TEXT, self)
        self.subtitle = _SubtitleLabel(_SUBTITLE_TEXT, self)
        self._text_col.addWidget(self.title, 0, Qt.AlignmentFlag.AlignLeft)
        self._text_col.addWidget(self.subtitle, 0, Qt.AlignmentFlag.AlignLeft)
        self._row.addLayout(self._text_col)

        self.setAccessibleName(f"{_WORDMARK_TEXT} — {_SUBTITLE_TEXT}")
        self._theme = watch_theme(self, self.apply_theme)

    def _resolved_mark_size(self):
        if self._custom_mark_size is not None:
            return int(self._custom_mark_size)
        return 32 if self._compact else 40

    def set_compact(self, compact):
        compact = bool(compact)
        if compact == self._compact:
            return
        self._compact = compact
        self.apply_theme()

    def apply_theme(self):
        colors = theme_colors()
        dark = _is_dark(colors)
        mark_size = self._resolved_mark_size()
        self.mark.set_mark_size(mark_size)
        self.mark.set_dark(dark)
        self.mark.update()

        if self._compact:
            self._row.setSpacing(8)
            self._text_col.setSpacing(0)
            title_px = 17.0
            sub_px = 10.5
        else:
            self._row.setSpacing(10)
            self._text_col.setSpacing(1)
            scale = mark_size / 40.0
            title_px = max(17.0, 21.0 * scale)
            sub_px = max(10.5, 11.5 * scale)

        self.title.set_typography(title_px, colors["text"])
        self.subtitle.set_typography(sub_px, colors["muted"])
        self.updateGeometry()
        self.update()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange):
            self.apply_theme()
