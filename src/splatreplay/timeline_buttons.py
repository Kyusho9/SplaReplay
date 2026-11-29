"""Centered Qt transport and editing buttons for the replay timeline."""
from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QIcon, QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyleOptionButton,
    QStyleOptionToolButton,
    QToolButton,
    QWidget,
)

from .player_icons import icon
from .ui_theme import theme_colors


def _palette_group(widget: QWidget, state: QStyle.StateFlag) -> QPalette.ColorGroup:
    if not widget.isEnabled():
        return QPalette.ColorGroup.Disabled
    if state & QStyle.StateFlag.State_Active:
        return QPalette.ColorGroup.Active
    return QPalette.ColorGroup.Inactive


def _draw_label(painter: QPainter, text: str, x: float, width: float, height: float, color: QColor) -> None:
    painter.setPen(color)
    painter.drawText(
        QRectF(x, 0, width + 2, height),
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        text,
    )


class TransportPill(QToolButton):
    """Centered icon+text transport control compatible with InstantPopup menus and checkable toggles."""

    _HEIGHT = 34
    _H_INSET = 14
    _GAP = 7

    def __init__(self, reserve_text: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._reserve_text = reserve_text
        self.setAttribute(Qt.WidgetAttribute.WA_LayoutUsesWidgetRect)
        self.setAutoRaise(False)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setIconSize(QSize(16, 16))
        self.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(self._HEIGHT)

    def set_glyph(self, name: str, active: bool) -> None:
        if self.property("transportActive") != active:
            self.setProperty("transportActive", active)
            self.style().unpolish(self)
            self.style().polish(self)
        colors = theme_colors()
        glyph = icon(name, color=colors["accent_text" if active else "text"], disabled_color=colors["disabled"])
        if glyph.cacheKey() != self.icon().cacheKey():
            self.setIcon(glyph)

    def sizeHint(self) -> QSize:
        fm = QFontMetricsF(self.font())
        label_width = max(fm.horizontalAdvance(self.text()), fm.horizontalAdvance(self._reserve_text))
        width = self._H_INSET * 2 + self.iconSize().width() + self._GAP + math.ceil(label_width) + 2
        return QSize(width, self._HEIGHT)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        opt = QStyleOptionToolButton()
        self.initStyleOption(opt)
        state = opt.state
        # Draw the native frame without reserving space for a menu arrow.
        opt.text = ""
        opt.icon = QIcon()
        opt.iconSize = QSize(0, 0)
        opt.arrowType = Qt.ArrowType.NoArrow
        opt.toolButtonStyle = Qt.ToolButtonStyle.ToolButtonTextOnly
        opt.features &= ~(
            QStyleOptionToolButton.ToolButtonFeature.HasMenu
            | QStyleOptionToolButton.ToolButtonFeature.MenuButtonPopup
            | QStyleOptionToolButton.ToolButtonFeature.Arrow
        )
        opt.subControls = QStyle.SubControl.SC_ToolButton
        opt.activeSubControls = QStyle.SubControl.SC_None
        self.style().drawComplexControl(QStyle.ComplexControl.CC_ToolButton, opt, painter, self)

        icon_size = self.iconSize()
        rect = QRectF(self.rect())
        text_width = QFontMetricsF(painter.font()).horizontalAdvance(self.text())
        x = (rect.width() - icon_size.width() - self._GAP - text_width) * 0.5
        y = (rect.height() - icon_size.height()) * 0.5
        icon_rect = QRect(round(x), round(y), icon_size.width(), icon_size.height())
        mode = QIcon.Mode.Normal if self.isEnabled() else QIcon.Mode.Disabled
        self.icon().paint(painter, icon_rect, Qt.AlignmentFlag.AlignCenter, mode)
        color = opt.palette.color(_palette_group(self, state), QPalette.ColorRole.ButtonText)
        _draw_label(painter, self.text(), x + icon_size.width() + self._GAP, text_width, rect.height(), color)


class RangeMarkButton(QPushButton):
    """I/O shortcut keycap, mark or timecode, and the active clear affordance."""

    _HEIGHT = 34
    _H_INSET = 11
    _KEY_SIZE = 18
    _GAP = 6
    _CLEAR_GAP = 6
    _CLEAR_SIZE = 7

    def __init__(self, text: str, parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setAttribute(Qt.WidgetAttribute.WA_LayoutUsesWidgetRect)
        self.setAutoDefault(False)
        self.setDefault(False)
        self.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(self._HEIGHT)

    def _content_width(self, text_width: float) -> float:
        clear_width = self._CLEAR_GAP + self._CLEAR_SIZE if self.property("ioActive") else 0
        return self._KEY_SIZE + self._GAP + text_width + clear_width

    def sizeHint(self) -> QSize:
        text_width = QFontMetricsF(self.font()).horizontalAdvance(self.text())
        width = self._H_INSET * 2 + math.ceil(self._content_width(text_width)) + 2
        return QSize(width, self._HEIGHT)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def event(self, e: QEvent) -> bool:
        handled = super().event(e)
        if e.type() == QEvent.Type.DynamicPropertyChange and e.propertyName() in (b"ioRole", b"ioActive"):
            self.updateGeometry()
            self.update()
        return handled

    def _draw_keycap(self, painter: QPainter, box: QRectF, active: bool, hovered: bool, is_out: bool) -> None:
        c = theme_colors()
        active = active and self.isEnabled()
        fill = c["primary_fill"] if active else c["hover"] if hovered else c["raised"]
        glyph = c["primary_ink"] if active else c["text"] if self.isEnabled() else c["disabled"]
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(c["accent_border"] if active else c["border"]))
        painter.drawRoundedRect(box, 4., 4.)
        painter.setBrush(QColor(fill))
        painter.drawRoundedRect(box.adjusted(.8, .8, -.8, -1.7), 3.2, 3.2)
        # The serifs distinguish I from a vertical timeline cursor at small sizes.
        cx, cy = box.center().x(), box.center().y() - .5
        painter.setPen(QPen(QColor(glyph), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if is_out:
            painter.drawEllipse(QRectF(cx - 3., cy - 3.8, 6., 7.6))
        else:
            painter.drawLine(QPointF(cx, cy - 3.5), QPointF(cx, cy + 3.5))
            for y in (cy - 3.5, cy + 3.5):
                painter.drawLine(QPointF(cx - 2.2, y), QPointF(cx + 2.2, y))

    def _draw_clear_glyph(self, painter: QPainter, box: QRectF, color: QColor) -> None:
        box = box.adjusted(0.8, 0.8, -0.8, -0.8)
        pen = QPen(color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(box.topLeft(), box.bottomRight())
        painter.drawLine(box.topRight(), box.bottomLeft())

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        state = opt.state
        # Paint the platform's pressed, focus and disabled states behind our marker.
        opt.text = ""
        opt.icon = QIcon()
        opt.iconSize = QSize(0, 0)
        opt.features &= ~QStyleOptionButton.ButtonFeature.HasMenu
        self.style().drawControl(QStyle.ControlElement.CE_PushButton, opt, painter, self)

        label = self.text()
        active = bool(self.property("ioActive"))
        is_out = self.property("ioRole") == "out"

        rect = QRectF(self.rect())
        text_w = QFontMetricsF(painter.font()).horizontalAdvance(label)
        x = (rect.width() - self._content_width(text_w)) * 0.5
        cy = rect.center().y()

        fg = opt.palette.color(_palette_group(self, state), QPalette.ColorRole.ButtonText)
        glyph_rect = QRectF(x, cy - self._KEY_SIZE * 0.5, self._KEY_SIZE, self._KEY_SIZE)
        self._draw_keycap(painter, glyph_rect, active, bool(state & QStyle.StateFlag.State_MouseOver), is_out)
        x += self._KEY_SIZE + self._GAP
        _draw_label(painter, label, x, text_w, rect.height(), fg)

        if active:
            x += text_w + self._CLEAR_GAP
            clear_color = QColor(fg)
            if not self.isEnabled():
                clear_color.setAlphaF(fg.alphaF() * 0.45)
            elif state & QStyle.StateFlag.State_MouseOver:
                clear_color.setAlphaF(fg.alphaF() * 0.95)
            else:
                clear_color.setAlphaF(fg.alphaF() * 0.68)
            clear_rect = QRectF(x, cy - self._CLEAR_SIZE * 0.5, self._CLEAR_SIZE, self._CLEAR_SIZE)
            self._draw_clear_glyph(painter, clear_rect, clear_color)
