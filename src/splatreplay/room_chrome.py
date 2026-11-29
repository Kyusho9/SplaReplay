"""Native Qt navigation and broadcast-overlay chromes for Battle Analysis.

Provides:
- ``RoomHeader``: Bridges the Replay Vault (回放资料库) and Battle Analysis (对战分析室)
  with a contextual return button, title, and match selector.
- ``BroadcastCorner``: Child overlay card anchored inside the Battle Analysis
  viewport that reflects live vault broadcast output (still frames or a
  host-owned video mirror widget) while keeping private viewing independent.
"""
from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from functools import lru_cache, partial

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSignalBlocker,
    QSize,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QStyleOptionComboBox,
    QStylePainter,
    QVBoxLayout,
    QWidget,
)

from .ui_theme import CARD_INSET, CONTROL_GAP, CONTROL_RADIUS, DARK, INNER_RADIUS, SECTION_GAP, theme_colors, watch_theme


__all__ = ["RoomHeader", "BroadcastCorner"]

_QWIDGETSIZE_MAX = 16777215
_HEADER_STACK_ENTER_WIDTH = 460
_HEADER_STACK_EXIT_WIDTH = 500
_CORNER_COMPACT_ENTER_WIDTH = 500
_CORNER_COMPACT_EXIT_WIDTH = 540
_CORNER_NARROW_ENTER_WIDTH = 360
_CORNER_NARROW_EXIT_WIDTH = 396


def _is_dark(colors: dict[str, str]) -> bool:
    return colors is DARK or QColor(colors["window"]).lightness() < 128


def _mix_qcolor(first: QColor, second: QColor, weight: float) -> QColor:
    w = max(0.0, min(1.0, float(weight)))
    inv = 1.0 - w
    return QColor(
        round(first.red() * inv + second.red() * w),
        round(first.green() * inv + second.green() * w),
        round(first.blue() * inv + second.blue() * w),
        round(first.alpha() * inv + second.alpha() * w),
    )


def _rgba_css(color: str, alpha: float) -> str:
    c = QColor(color)
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {max(0, min(255, round(alpha * 255)))})"


@lru_cache(maxsize=1)
def _mac_motion_reader():
    """Bind AppKit's public accessibility preference, without requiring PyObjC."""
    import ctypes

    try:
        ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
        objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        pointer = ctypes.c_void_p
        lookup = ctypes.CFUNCTYPE(pointer, ctypes.c_char_p)
        get_class = lookup(("objc_getClass", objc))
        selector = lookup(("sel_registerName", objc))
        send_object = ctypes.CFUNCTYPE(pointer, pointer, pointer)(("objc_msgSend", objc))
        send_bool = ctypes.CFUNCTYPE(ctypes.c_bool, pointer, pointer)(("objc_msgSend", objc))
        workspace = send_object(get_class(b"NSWorkspace"), selector(b"sharedWorkspace"))
        if workspace:
            # Cache only the binding. The user can change this preference while
            # the app is open, so read its current value for each navigation.
            return partial(send_bool, workspace, selector(b"accessibilityDisplayShouldReduceMotion"))
    except (OSError, AttributeError):
        pass
    return None


def _prefers_reduced_motion() -> bool:
    env = os.environ.get("SPLATREPLAY_REDUCED_MOTION", "").strip().lower()
    if env in ("1", "true", "yes", "on"):
        return True
    if env in ("0", "false", "no", "off"):
        return False
    if sys.platform == "darwin":
        reader = _mac_motion_reader()
        return bool(reader and reader())
    app = QApplication.instance()
    if app is not None and not QApplication.isEffectEnabled(Qt.UIEffect.UI_AnimateMenu):
        return True
    return False


def _layout_contains_widget(layout: QLayout | None, target: QWidget) -> bool:
    if layout is None:
        return False
    for index in range(layout.count()):
        item = layout.itemAt(index)
        if item is None:
            continue
        if item.widget() is target:
            return True
        nested = item.layout()
        if nested is not None and _layout_contains_widget(nested, target):
            return True
    return False


def _is_managed_by_parent_layout(widget: QWidget) -> bool:
    parent = widget.parentWidget()
    if parent is None:
        return False
    return _layout_contains_widget(parent.layout(), widget)


def _draw_vector_icon(
    painter: QPainter,
    kind: str,
    rect: QRectF,
    color: QColor,
    stroke_width: float = 1.65,
) -> None:
    """Paint crisp geometric icons with QPainterPath (no Unicode stand-ins)."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(color, stroke_width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    cx = rect.center().x()
    cy = rect.center().y()
    size = min(rect.width(), rect.height())

    if kind in ("arrow_left", "arrow_right"):
        if kind == "arrow_right":
            painter.translate(2 * cx, 0)
            painter.scale(-1, 1)
        path = QPainterPath()
        path.moveTo(cx + size * 0.34, cy)
        path.lineTo(cx - size * 0.34, cy)
        path.moveTo(cx - size * 0.02, cy - size * 0.31)
        path.lineTo(cx - size * 0.35, cy)
        path.lineTo(cx - size * 0.02, cy + size * 0.31)
        painter.drawPath(path)
    elif kind == "chevron_down":
        path = QPainterPath()
        path.moveTo(cx - size * 0.30, cy - size * 0.14)
        path.lineTo(cx, cy + size * 0.18)
        path.lineTo(cx + size * 0.30, cy - size * 0.14)
        painter.drawPath(path)
    elif kind == "chevron_up":
        path = QPainterPath()
        path.moveTo(cx - size * 0.30, cy + size * 0.14)
        path.lineTo(cx, cy - size * 0.18)
        path.lineTo(cx + size * 0.30, cy + size * 0.14)
        painter.drawPath(path)
    elif kind == "broadcast_screen":
        frame_w = size * 0.84
        frame_h = size * 0.56
        frame = QRectF(cx - frame_w * 0.5, cy - size * 0.34, frame_w, frame_h)
        painter.drawRoundedRect(frame, size * 0.10, size * 0.10)
        stem = QPainterPath()
        stem.moveTo(cx, frame.bottom())
        stem.lineTo(cx, frame.bottom() + size * 0.14)
        stem.moveTo(cx - size * 0.19, frame.bottom() + size * 0.14)
        stem.lineTo(cx + size * 0.19, frame.bottom() + size * 0.14)
        painter.drawPath(stem)

    painter.restore()


class _ElidedLabel(QLabel):
    """Single-line label that elides gracefully on narrow widths."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._color = QColor()
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def set_text_color(self, color: str | QColor) -> None:
        self._color = QColor(color)
        self.update()

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self.font())
        width = fm.horizontalAdvance(self.text()) + 2
        height = fm.height() + 4
        return QSize(max(12, width), max(18, height))

    def minimumSizeHint(self) -> QSize:
        fm = QFontMetrics(self.font())
        min_w = min(fm.horizontalAdvance(self.text()) + 2, max(28, fm.height() * 2))
        return QSize(min_w, fm.height() + 4)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setFont(self.font())
        color = self._color if self._color.isValid() else self.palette().color(QPalette.ColorRole.WindowText)
        painter.setPen(color)
        rect = self.contentsRect()
        fm = QFontMetrics(self.font())
        elided = fm.elidedText(self.text(), Qt.TextElideMode.ElideRight, max(1, rect.width()))
        painter.drawText(rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), elided)


class _ChromeButton(QPushButton):
    """Theme-aware vector-icon button with subtle hover transition and focus ring."""

    def __init__(
        self,
        text: str = "",
        icon_kind: str = "",
        *,
        variant: str = "subtle",
        compact: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self._icon_kind = icon_kind
        self._variant = variant  # "subtle" | "ghost" | "icon"
        self._compact = compact
        self._colors = theme_colors()
        self._hover_progress = 0.0
        self._keyboard_focus = False
        self._reduced_motion = _prefers_reduced_motion()

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        font = self.font()
        font.setPointSize(12 if compact else 13)
        font.setWeight(QFont.Weight.Medium)
        self.setFont(font)

        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover_value)

    def set_icon_kind(self, icon_kind: str) -> None:
        if self._icon_kind != icon_kind:
            self._icon_kind = icon_kind
            self.update()

    def set_reduced_motion(self, enabled: bool) -> None:
        self._reduced_motion = bool(enabled)
        if self._reduced_motion and self._hover_anim.state() == QAbstractAnimation.State.Running:
            target = float(self._hover_anim.endValue())
            self._hover_anim.stop()
            self._hover_progress = target
            self.update()

    def apply_theme(self, colors: dict[str, str]) -> None:
        self._colors = colors
        self.update()

    def _animate_hover(self, target: float, duration_ms: int) -> None:
        if self._hover_anim.state() == QAbstractAnimation.State.Running:
            self._hover_anim.stop()
        if self._reduced_motion or not self.isVisible():
            self._hover_progress = target
            self.update()
            return
        self._hover_anim.setStartValue(self._hover_progress)
        self._hover_anim.setEndValue(target)
        self._hover_anim.setDuration(duration_ms)
        self._hover_anim.start()

    def _on_hover_value(self, value) -> None:
        self._hover_progress = float(value)
        self.update()

    def enterEvent(self, event) -> None:  # type: ignore[override]
        super().enterEvent(event)
        if self.isEnabled():
            self._animate_hover(1.0, 120)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        super().leaveEvent(event)
        self._animate_hover(0.0, 150)

    def hideEvent(self, event) -> None:  # type: ignore[override]
        super().hideEvent(event)
        if self._hover_anim.state() == QAbstractAnimation.State.Running:
            self._hover_anim.stop()
        self._hover_progress = 0.0

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange and not self.isEnabled():
            if self._hover_anim.state() == QAbstractAnimation.State.Running:
                self._hover_anim.stop()
            self._hover_progress = 0.0
            self.update()

    def focusInEvent(self, event) -> None:  # type: ignore[override]
        self._keyboard_focus = event.reason() not in (
            Qt.FocusReason.MouseFocusReason,
            Qt.FocusReason.PopupFocusReason,
        )
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:  # type: ignore[override]
        self._keyboard_focus = False
        super().focusOutEvent(event)
        self.update()

    def sizeHint(self) -> QSize:
        if self._variant == "icon":
            side = 24 if self._compact else 28
            return QSize(side, side)
        fm = QFontMetrics(self.font())
        pad_x = 8 if self._compact else 11
        icon_w = (13 if self._compact else 14) if self._icon_kind else 0
        gap = (4 if self._compact else 6) if (self._icon_kind and self.text()) else 0
        text_w = fm.horizontalAdvance(self.text()) if self.text() else 0
        height = 26 if self._compact else 32
        return QSize(pad_x * 2 + icon_w + gap + text_w, max(height, fm.height() + 8))

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        c = self._colors
        enabled = self.isEnabled()
        pressed = self.isDown() and enabled
        radius = float(CONTROL_RADIUS - 2 if self._compact else CONTROL_RADIUS)

        if self._variant == "subtle":
            base_bg = QColor(c["raised"])
            hover_bg = QColor(c["hover"])
            border_color = QColor(c["border"])
        else:
            base_bg = QColor(c["hover"])
            base_bg.setAlpha(0)
            hover_bg = QColor(c["hover"])
            border_color = QColor(0, 0, 0, 0)

        if not enabled:
            bg = base_bg
            fg = QColor(c["disabled"])
            icon_fg = QColor(c["disabled"])
        else:
            bg = _mix_qcolor(base_bg, hover_bg, self._hover_progress)
            if pressed:
                bg = _mix_qcolor(hover_bg, QColor(c["border"]), 0.35)
            fg = QColor(c["text"])
            icon_fg = QColor(c["muted"] if self._variant == "icon" else c["text"])
            if self._variant == "icon" and (self._hover_progress > 0.2 or pressed):
                icon_fg = QColor(c["text"])

        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        painter.setPen(Qt.PenStyle.NoPen)
        if bg.alpha() > 0:
            painter.setBrush(bg)
            painter.drawRoundedRect(rect, radius, radius)

        if self._keyboard_focus and self.hasFocus() and enabled:
            focus_pen = QPen(QColor(c["accent"]), 2.0)
            painter.setPen(focus_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
        elif border_color.alpha() > 0:
            painter.setPen(QPen(border_color, 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

        content = self.rect()
        icon_size = 12.0 if self._compact else 14.0
        text = self.text()

        if self._icon_kind and not text:
            icon_rect = QRectF(
                content.center().x() - icon_size * 0.5,
                content.center().y() - icon_size * 0.5,
                icon_size,
                icon_size,
            )
            _draw_vector_icon(painter, self._icon_kind, icon_rect, icon_fg, stroke_width=1.6)
            return

        painter.setFont(self.font())
        fm = QFontMetrics(self.font())
        gap = 4.0 if self._compact else 6.0
        pad_x = 8.0 if self._compact else 10.0
        avail_w = max(8.0, content.width() - pad_x * 2.0)
        text_avail = max(4.0, avail_w - (icon_size + gap if self._icon_kind else 0.0))
        elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, int(text_avail))
        elided_w = float(fm.horizontalAdvance(elided))
        total_w = elided_w + (icon_size + gap if self._icon_kind else 0.0)
        start_x = max(pad_x, (content.width() - total_w) * 0.5)

        if self._icon_kind:
            icon_rect = QRectF(
                start_x,
                content.center().y() - icon_size * 0.5,
                icon_size,
                icon_size,
            )
            _draw_vector_icon(painter, self._icon_kind, icon_rect, icon_fg, stroke_width=1.6)
            text_x = start_x + icon_size + gap
        else:
            text_x = start_x

        painter.setPen(fg)
        text_rect = QRectF(text_x, 0.0, max(4.0, content.width() - text_x - pad_x * 0.5), float(content.height()))
        painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), elided)


class _MatchComboBox(QComboBox):
    """Themed match picker with elided display text and vector-painted chevron."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._colors = theme_colors()
        self._hovered = False

        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(10)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(32)
        self.setMaximumHeight(32)
        self.setPlaceholderText("选择对战")

        font = self.font()
        font.setPointSize(13)
        self.setFont(font)

        view = self.view()
        if view is not None:
            view.setTextElideMode(Qt.TextElideMode.ElideRight)

    def wheelEvent(self, event):
        event.ignore()

    def apply_theme(self, colors: dict[str, str]) -> None:
        self._colors = colors
        dark = _is_dark(colors)
        bg = colors["raised"] if dark else colors["surface"]
        hover_bg = colors["hover"]
        disabled_bg = colors["raised"]
        focus_bg = _rgba_css(colors["accent"], 0.09 if dark else 0.06)

        self.setStyleSheet(
            f"""
            QComboBox {{
                background: {bg};
                color: {colors['text']};
                border: 1px solid {colors['border']};
                border-radius: {CONTROL_RADIUS}px;
                padding: 4px 30px 4px 10px;
                min-height: 22px;
            }}
            QComboBox:hover {{
                background: {hover_bg};
                border-color: {colors['track']};
            }}
            QComboBox:focus, QComboBox:on {{
                border: 2px solid {colors['accent']};
                background: {focus_bg};
                padding: 3px 29px 3px 9px;
            }}
            QComboBox:disabled {{
                background: {disabled_bg};
                color: {colors['disabled']};
                border-color: {colors['border']};
            }}
            QComboBox::drop-down {{
                subcontrol-origin: padding;
                subcontrol-position: top right;
                width: 26px;
                border: none;
                background: transparent;
            }}
            QComboBox::down-arrow {{
                image: none;
                width: 0px;
                height: 0px;
            }}
            QComboBox QAbstractItemView {{
                background: {colors['surface']};
                color: {colors['text']};
                border: 1px solid {colors['border']};
                border-radius: {CONTROL_RADIUS}px;
                padding: 4px;
                outline: none;
                selection-background-color: {colors['accent_fill']};
                selection-color: {colors['on_accent']};
            }}
            QComboBox QAbstractItemView::item {{
                min-height: 28px;
                padding: 4px 8px;
                border-radius: {CONTROL_RADIUS - 2}px;
            }}
            QComboBox QAbstractItemView::item:hover {{
                background: {colors['hover']};
                color: {colors['text']};
            }}
            QComboBox QAbstractItemView::item:selected {{
                background: {colors['accent_fill']};
                color: {colors['on_accent']};
            }}
            """
        )
        self.update()

    def enterEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = True
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = False
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        opt = QStyleOptionComboBox()
        self.initStyleOption(opt)

        edit_rect = self.style().subControlRect(
            QStyle.ComplexControl.CC_ComboBox,
            opt,
            QStyle.SubControl.SC_ComboBoxEditField,
            self,
        )
        avail_w = max(16, (edit_rect.width() if edit_rect.isValid() else self.width() - 40) - 4)
        fm = QFontMetrics(self.font())

        is_placeholder = self.currentIndex() < 0 and bool(self.placeholderText())
        if is_placeholder:
            opt.currentText = fm.elidedText(self.placeholderText(), Qt.TextElideMode.ElideRight, avail_w)
            muted = QColor(self._colors["disabled"] if not self.isEnabled() else self._colors["muted"])
            opt.palette.setColor(QPalette.ColorRole.ButtonText, muted)
            opt.palette.setColor(QPalette.ColorRole.Text, muted)
        elif opt.currentText:
            opt.currentText = fm.elidedText(opt.currentText, Qt.TextElideMode.ElideRight, avail_w)

        style_painter = QStylePainter(self)
        style_painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, opt)
        style_painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, opt)

        if not self.isEnabled():
            arrow_color = QColor(self._colors["disabled"])
        elif self._hovered or self.hasFocus():
            arrow_color = QColor(self._colors["text"])
        else:
            arrow_color = QColor(self._colors["muted"])

        chevron_rect = QRectF(self.width() - 22.0, (self.height() - 12.0) * 0.5, 12.0, 12.0)
        _draw_vector_icon(style_painter, "chevron_down", chevron_rect, arrow_color, stroke_width=1.6)
        style_painter.end()


class RoomHeader(QWidget):
    """Compact navigation chrome bridging Replay Vault and Battle Analysis."""

    matchChosen = Signal(str)
    returnToVault = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items: list[tuple[str, str]] = []
        self._current_id: str = ""
        self._stacked: bool = False
        self._colors = theme_colors()
        self._refreshing_theme = False
        self._reduced_motion = _prefers_reduced_motion()

        self.setObjectName("roomHeader")
        self.setAccessibleName("对战分析室顶栏")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self._return_btn = _ChromeButton("回放资料库", "arrow_left", variant="subtle", parent=self)
        self._return_btn.setObjectName("roomHeaderReturnButton")
        self._return_btn.setAccessibleName("返回回放资料库")
        self._return_btn.setToolTip("返回回放资料库")
        self._return_btn.clicked.connect(self.returnToVault.emit)

        self._divider = QFrame(self)
        self._divider.setFixedSize(1, 18)
        self._divider.setFrameShape(QFrame.Shape.NoFrame)

        self._title_label = _ElidedLabel("对战分析室", self)
        self._title_label.setObjectName("roomHeaderTitle")
        self._title_label.setAccessibleName("对战分析室")
        title_font = self._title_label.font()
        title_font.setPointSize(14)
        title_font.setWeight(QFont.Weight.DemiBold)
        self._title_label.setFont(title_font)

        self._combo = _MatchComboBox(self)
        self._combo.setObjectName("roomHeaderMatchSelector")
        self._combo.setAccessibleName("选择分析对战")
        self._combo.setAccessibleDescription("切换当前正在分析的对战记录")
        self._combo.setToolTip("暂无可分析对战")
        self._combo.setPlaceholderText("暂无对战")
        self._combo.setEnabled(False)
        self._combo.currentIndexChanged.connect(self._on_combo_index_changed)

        self._trailing_spacer = QWidget(self)
        self._trailing_spacer.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._trailing_spacer.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._trailing_spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)

        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(CARD_INSET, 8, CARD_INSET, 9)
        self._grid.setHorizontalSpacing(CONTROL_GAP + 2)
        self._grid.setVerticalSpacing(CONTROL_GAP)
        self._apply_layout_mode(stacked=False)

        self.setTabOrder(self._return_btn, self._combo)
        self._theme_binding = watch_theme(self, self.refresh_theme)

    def current_match_id(self) -> str:
        return self._current_id

    def set_reduced_motion(self, enabled: bool) -> None:
        self._reduced_motion = bool(enabled)
        self._return_btn.set_reduced_motion(self._reduced_motion)

    def set_matches(self, items: Sequence[tuple[str, str]], current_id: str = "") -> None:
        """Populate match choices without emitting ``matchChosen`` or resetting when unchanged."""
        normalized: list[tuple[str, str]] = [
            (str(match_id), str(label) if str(label) else str(match_id))
            for match_id, label in items
        ]
        target_id = str(current_id) if current_id is not None else ""

        resolved_index = -1
        resolved_id = ""
        if target_id:
            for idx, (match_id, _label) in enumerate(normalized):
                if match_id == target_id:
                    resolved_index = idx
                    resolved_id = match_id
                    break

        items_identical = normalized == self._items
        if items_identical and resolved_id == self._current_id:
            return

        self._items = normalized
        self._current_id = resolved_id

        with QSignalBlocker(self._combo):
            if not items_identical:
                self._combo.clear()
                for idx, (match_id, label) in enumerate(normalized):
                    self._combo.addItem(label, match_id)
                    self._combo.setItemData(idx, label, Qt.ItemDataRole.ToolTipRole)

            if not normalized:
                self._combo.setPlaceholderText("暂无对战")
                self._combo.setCurrentIndex(-1)
                self._combo.setEnabled(False)
            else:
                self._combo.setPlaceholderText("选择对战")
                self._combo.setEnabled(True)
                self._combo.setCurrentIndex(resolved_index)

        self._sync_combo_tooltip()

    def refresh_theme(self) -> None:
        if self._refreshing_theme:
            return
        self._refreshing_theme = True
        try:
            colors = theme_colors()
            self._colors = colors
            self._return_btn.apply_theme(colors)
            self._title_label.set_text_color(colors["text"])
            self._divider.setStyleSheet(f"background: {colors['border']}; border: none;")
            self._combo.apply_theme(colors)
            self.update()
        finally:
            self._refreshing_theme = False

    def _on_combo_index_changed(self, index: int) -> None:
        if index < 0:
            self._current_id = ""
            self._sync_combo_tooltip()
            return
        data = self._combo.itemData(index)
        match_id = str(data) if data is not None else ""
        if not match_id or match_id == self._current_id:
            self._sync_combo_tooltip()
            return
        self._current_id = match_id
        self._sync_combo_tooltip()
        self.matchChosen.emit(match_id)

    def _sync_combo_tooltip(self) -> None:
        if not self._items:
            self._combo.setToolTip("暂无可分析对战")
            return
        idx = self._combo.currentIndex()
        if 0 <= idx < len(self._items):
            self._combo.setToolTip(f"当前对战：{self._items[idx][1]}")
        else:
            self._combo.setToolTip("选择要分析的对战")

    def _apply_layout_mode(self, *, stacked: bool) -> None:
        self._stacked = stacked
        while self._grid.count():
            self._grid.takeAt(0)

        align_v = Qt.AlignmentFlag.AlignVCenter
        if stacked:
            self._grid.setContentsMargins(12, 8, 12, 9)
            self._grid.addWidget(self._return_btn, 0, 0, align_v)
            self._grid.addWidget(self._divider, 0, 1, align_v)
            self._grid.addWidget(self._title_label, 0, 2, align_v)
            self._grid.addWidget(self._trailing_spacer, 0, 3)
            self._grid.addWidget(self._combo, 1, 0, 1, 4)

            self._combo.setMinimumWidth(120)
            self._combo.setMaximumWidth(_QWIDGETSIZE_MAX)
            self._grid.setColumnStretch(0, 0)
            self._grid.setColumnStretch(1, 0)
            self._grid.setColumnStretch(2, 0)
            self._grid.setColumnStretch(3, 1)
            self._grid.setColumnStretch(4, 0)
        else:
            self._grid.setContentsMargins(CARD_INSET, 8, CARD_INSET, 9)
            self._grid.addWidget(self._return_btn, 0, 0, align_v)
            self._grid.addWidget(self._divider, 0, 1, align_v)
            self._grid.addWidget(self._title_label, 0, 2, align_v)
            self._grid.addWidget(self._combo, 0, 3, align_v)
            self._grid.addWidget(self._trailing_spacer, 0, 4)

            self._combo.setMinimumWidth(150)
            self._combo.setMaximumWidth(520)
            self._grid.setColumnStretch(0, 0)
            self._grid.setColumnStretch(1, 0)
            self._grid.setColumnStretch(2, 0)
            self._grid.setColumnStretch(3, 1)
            self._grid.setColumnStretch(4, 0)

        self.updateGeometry()

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        width = event.size().width()
        if not self._stacked and width < _HEADER_STACK_ENTER_WIDTH:
            self._apply_layout_mode(stacked=True)
        elif self._stacked and width >= _HEADER_STACK_EXIT_WIDTH:
            self._apply_layout_mode(stacked=False)

    def minimumSizeHint(self) -> QSize:
        base = super().minimumSizeHint()
        return QSize(min(base.width(), 220), base.height())

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        rect = self.rect()
        painter.fillRect(rect, QColor(self._colors["surface"]))
        painter.fillRect(QRect(0, rect.height() - 1, rect.width(), 1), QColor(self._colors["border"]))


class _LiveDot(QWidget):
    """Calm live-broadcast status indicator dot with optional reduced motion."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = QColor(theme_colors()["accent"])
        self._pulse = 0.35
        self._reduced_motion = _prefers_reduced_motion()
        self.setFixedSize(12, 12)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(2200)
        self._anim.setKeyValueAt(0.0, 0.0)
        self._anim.setKeyValueAt(0.5, 1.0)
        self._anim.setKeyValueAt(1.0, 0.0)
        self._anim.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._anim.setLoopCount(-1)
        self._anim.valueChanged.connect(self._on_pulse)

    def set_color(self, color: str | QColor) -> None:
        self._color = QColor(color)
        self.update()

    def set_reduced_motion(self, enabled: bool) -> None:
        self._reduced_motion = bool(enabled)
        self._sync_animation()

    def _on_pulse(self, value) -> None:
        self._pulse = float(value)
        self.update()

    def _sync_animation(self) -> None:
        if self._reduced_motion or not self.isVisible():
            if self._anim.state() == QAbstractAnimation.State.Running:
                self._anim.stop()
            self._pulse = 0.35
            self.update()
        elif self._anim.state() != QAbstractAnimation.State.Running:
            self._anim.start()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self._sync_animation()

    def hideEvent(self, event) -> None:  # type: ignore[override]
        super().hideEvent(event)
        self._sync_animation()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)

        center = QPointF(self.width() * 0.5, self.height() * 0.5)
        halo = QColor(self._color)
        halo.setAlphaF(0.14 + 0.24 * self._pulse)
        painter.setBrush(halo)
        painter.drawEllipse(center, 5.4, 5.4)

        painter.setBrush(self._color)
        painter.drawEllipse(center, 3.0, 3.0)


class _StillPreviewCanvas(QWidget):
    """Letterboxed still-frame viewport preserving original broadcast pixels."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pixmap: QPixmap | None = None
        self._scaled_cache: QPixmap | None = None
        self._scaled_cache_key: tuple[int, int, int, float] | None = None
        self._message: str = ""
        self._colors = theme_colors()

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAccessibleName("投放画面预览")

    def apply_theme(self, colors: dict[str, str]) -> None:
        self._colors = colors
        self.update()

    def set_still(self, pixmap: QPixmap | None, message: str = "") -> None:
        clean_msg = message.strip() if message else ""
        incoming_key = pixmap.cacheKey() if pixmap is not None and not pixmap.isNull() else 0
        current_key = self._pixmap.cacheKey() if self._pixmap is not None and not self._pixmap.isNull() else 0
        if incoming_key == current_key and clean_msg == self._message:
            return

        self._pixmap = pixmap if incoming_key else None
        self._scaled_cache = None
        self._scaled_cache_key = None
        self._message = clean_msg
        if clean_msg:
            self.setAccessibleDescription(clean_msg)
        else:
            self.setAccessibleDescription("正在投放的回放资料库画面预览")
        self.update()

    def _get_scaled_pixmap(self, target_size: QSize) -> QPixmap | None:
        if self._pixmap is None or self._pixmap.isNull():
            return None
        dpr = max(1.0, float(self.devicePixelRatioF()))
        phys_w = max(1, round(target_size.width() * dpr))
        phys_h = max(1, round(target_size.height() * dpr))
        key = (self._pixmap.cacheKey(), phys_w, phys_h, dpr)
        if self._scaled_cache is not None and self._scaled_cache_key == key:
            return self._scaled_cache

        scaled = self._pixmap.scaled(
            QSize(phys_w, phys_h),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        scaled.setDevicePixelRatio(dpr)
        self._scaled_cache = scaled
        self._scaled_cache_key = key
        return scaled

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = QRectF(self.rect())
        radius = float(CONTROL_RADIUS)
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        painter.setClipPath(clip)

        # Keep video/still letterbox dark and neutral so broadcast pixels stay true.
        dark = _is_dark(self._colors)
        letterbox_bg = QColor("#0c1017" if dark else "#151a24")
        painter.fillRect(rect, letterbox_bg)

        if self._pixmap is not None and not self._pixmap.isNull():
            scaled = self._get_scaled_pixmap(self.size())
            if scaled is not None:
                logical_size = scaled.deviceIndependentSize()
                dx = (rect.width() - logical_size.width()) * 0.5
                dy = (rect.height() - logical_size.height()) * 0.5
                painter.drawPixmap(QPointF(dx, dy), scaled)

            if self._message:
                self._paint_scrim_caption(painter, rect, self._message)
        else:
            icon_color = QColor("#8f9ab0")
            has_msg = bool(self._message)
            icon_size = min(24.0, rect.height() * 0.28)
            icon_y = rect.center().y() - (icon_size * 0.72 if has_msg else icon_size * 0.5)
            icon_rect = QRectF(rect.center().x() - icon_size * 0.5, icon_y, icon_size, icon_size)
            _draw_vector_icon(painter, "broadcast_screen", icon_rect, icon_color, stroke_width=1.5)

            if has_msg:
                font = self.font()
                font.setPointSize(11)
                painter.setFont(font)
                painter.setPen(QColor("#c7cfde"))
                fm = QFontMetrics(font)
                text_rect = QRectF(10.0, icon_rect.bottom() + 4.0, max(12.0, rect.width() - 20.0), fm.height() + 4.0)
                elided = fm.elidedText(self._message, Qt.TextElideMode.ElideRight, int(text_rect.width()))
                painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop), elided)

        # Subtle crisp inner rim around preview viewport.
        painter.setClipping(False)
        rim = QColor(255, 255, 255, 24 if dark else 30)
        painter.setPen(QPen(rim, 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

    def _paint_scrim_caption(self, painter: QPainter, rect: QRectF, text: str) -> None:
        font = self.font()
        font.setPointSize(11)
        painter.setFont(font)
        fm = QFontMetrics(font)
        max_text_w = max(20, int(rect.width()) - 24)
        elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, max_text_w)
        pill_w = min(rect.width() - 12.0, float(fm.horizontalAdvance(elided)) + 14.0)
        pill_h = float(fm.height()) + 6.0
        pill = QRectF(6.0, rect.height() - pill_h - 6.0, pill_w, pill_h)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._colors["scrim"]))
        painter.drawRoundedRect(pill, 6.0, 6.0)
        painter.setPen(QColor("#f4f6fb"))
        painter.drawText(pill, int(Qt.AlignmentFlag.AlignCenter), elided)


class BroadcastCorner(QFrame):
    """Child overlay showing active vault broadcast output above another viewport.

    Anchored by its parent via layout or resize positioning. Never opens a
    top-level floating dialog, never touches OBS/bookmarks, and never mutates
    the Battle Analysis private viewing position.
    """

    returnToVault = Signal()
    collapsedChanged = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._colors = theme_colors()
        self._collapsed = False
        self._tier = "standard"  # "standard" | "compact" | "narrow"
        self._refreshing_theme = False
        self._reduced_motion = _prefers_reduced_motion()
        self._video_widget: QWidget | None = None
        self._watched_parent: QWidget | None = None

        self.setObjectName("broadcastCorner")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAccessibleName("正在投放悬浮预览")
        self.setAccessibleDescription("显示回放资料库当前投放画面，可折叠以避免遮挡图表，或一键返回回放资料库")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        self._root_layout = QVBoxLayout(self)
        self._root_layout.setContentsMargins(10, 8, 10, 10)
        self._root_layout.setSpacing(8)

        # Header row: status dot + "正在投放" + (collapsed inline return) + collapse toggle
        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(6)

        self._live_dot = _LiveDot(self)
        self._status_label = _ElidedLabel("正在投放", self)
        self._status_label.setObjectName("broadcastCornerStatus")
        self._status_label.setAccessibleName("正在投放")
        status_font = self._status_label.font()
        status_font.setPointSize(12)
        status_font.setWeight(QFont.Weight.DemiBold)
        self._status_label.setFont(status_font)

        self._inline_return_btn = _ChromeButton(
            "回放资料库",
            "arrow_left",
            variant="subtle",
            compact=True,
            parent=self,
        )
        self._inline_return_btn.setObjectName("broadcastCornerCompactReturn")
        self._inline_return_btn.setAccessibleName("返回回放资料库")
        self._inline_return_btn.setToolTip("返回回放资料库")
        self._inline_return_btn.clicked.connect(self.returnToVault.emit)
        self._inline_return_btn.hide()

        self._toggle_btn = _ChromeButton(
            "",
            "chevron_down",
            variant="icon",
            compact=True,
            parent=self,
        )
        self._toggle_btn.setObjectName("broadcastCornerToggle")
        self._toggle_btn.clicked.connect(self.toggle_collapsed)

        header_row.addWidget(self._live_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        header_row.addWidget(self._status_label, 1, Qt.AlignmentFlag.AlignVCenter)
        header_row.addWidget(self._inline_return_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        header_row.addWidget(self._toggle_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        self._root_layout.addLayout(header_row)

        # Collapsible body: 16:9 preview stage + return action button
        self._body = QWidget(self)
        self._body.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._body_layout = QVBoxLayout(self._body)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(8)

        self._stage = QStackedWidget(self._body)
        self._stage.setObjectName("broadcastCornerPreviewStage")
        self._stage.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        self._still_canvas = _StillPreviewCanvas(self._stage)
        self._video_container = QWidget(self._stage)
        self._video_layout = QVBoxLayout(self._video_container)
        self._video_layout.setContentsMargins(0, 0, 0, 0)
        self._video_layout.setSpacing(0)

        self._stage.addWidget(self._still_canvas)
        self._stage.addWidget(self._video_container)
        self._stage.setCurrentWidget(self._still_canvas)

        self._return_btn = _ChromeButton(
            "返回回放资料库",
            "arrow_left",
            variant="subtle",
            compact=True,
            parent=self._body,
        )
        self._return_btn.setObjectName("broadcastCornerReturnButton")
        self._return_btn.setAccessibleName("返回回放资料库")
        self._return_btn.setToolTip("返回回放资料库")
        self._return_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._return_btn.clicked.connect(self.returnToVault.emit)

        self._body_layout.addWidget(self._stage, 0, Qt.AlignmentFlag.AlignHCenter)
        self._body_layout.addWidget(self._return_btn)
        self._root_layout.addWidget(self._body)

        self._collapse_anim = QVariantAnimation(self)
        self._collapse_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._collapse_anim.valueChanged.connect(self._on_collapse_anim_value)
        self._collapse_anim.finished.connect(self._on_collapse_anim_finished)

        self._sync_toggle_chrome()
        self._apply_tier("standard", force=True)
        self._install_parent_watcher(parent)

        self.setTabOrder(self._inline_return_btn, self._toggle_btn)
        self.setTabOrder(self._toggle_btn, self._return_btn)
        self._theme_binding = watch_theme(self, self.refresh_theme)

    def is_collapsed(self) -> bool:
        return self._collapsed

    def set_reduced_motion(self, enabled: bool) -> None:
        self._reduced_motion = bool(enabled)
        self._live_dot.set_reduced_motion(self._reduced_motion)
        self._inline_return_btn.set_reduced_motion(self._reduced_motion)
        self._toggle_btn.set_reduced_motion(self._reduced_motion)
        self._return_btn.set_reduced_motion(self._reduced_motion)
        if self._reduced_motion and self._collapse_anim.state() == QAbstractAnimation.State.Running:
            self._collapse_anim.stop()
            self._finalize_collapse_state()

    def set_preview(self, image: QImage | QPixmap | None, message: str = "") -> None:
        """Update the still preview frame (and optional caption/fallback message)."""
        pixmap: QPixmap | None
        if isinstance(image, QPixmap):
            pixmap = image if not image.isNull() else None
        elif isinstance(image, QImage):
            pixmap = QPixmap.fromImage(image) if not image.isNull() else None
        else:
            pixmap = None
        self._still_canvas.set_still(pixmap, message)

    def set_video_widget(self, widget: QWidget | None) -> None:
        """Optionally host a caller-owned live video mirror without breaking still fallback."""
        if widget is self._video_widget:
            return

        previous = self._video_widget
        self._video_widget = None
        if previous is not None:
            try:
                previous.destroyed.disconnect(self._on_video_widget_destroyed)
            except (RuntimeError, TypeError):
                pass
            self._video_layout.removeWidget(previous)
            if previous.parent() is self._video_container:
                previous.hide()
                previous.setParent(None)

        if widget is not None:
            self._video_widget = widget
            self._video_layout.addWidget(widget)
            widget.show()
            widget.destroyed.connect(self._on_video_widget_destroyed)
            self._stage.setCurrentWidget(self._video_container)
        else:
            self._stage.setCurrentWidget(self._still_canvas)

    def toggle_collapsed(self) -> None:
        self.set_collapsed(not self._collapsed, animate=True)

    def set_collapsed(self, collapsed: bool, *, animate: bool = True) -> None:
        target = bool(collapsed)
        if target == self._collapsed:
            return
        self._collapsed = target

        if self._collapse_anim.state() == QAbstractAnimation.State.Running:
            self._collapse_anim.stop()

        should_animate = animate and not self._reduced_motion and self.isVisible()
        self._sync_toggle_chrome(animating=should_animate)
        if not should_animate:
            self._finalize_collapse_state()
            self.collapsedChanged.emit(self._collapsed)
            return

        if self._collapsed:
            start_h = max(0, self._body.height())
            end_h = 0
            self._body.setMaximumHeight(start_h)
            duration = 165
        else:
            self._body.setMaximumHeight(_QWIDGETSIZE_MAX)
            target_h = self._body.sizeHint().height()
            self._body.setMaximumHeight(0)
            self._body.show()
            start_h = 0
            end_h = max(1, target_h)
            duration = 180

        self._collapse_anim.setStartValue(start_h)
        self._collapse_anim.setEndValue(end_h)
        self._collapse_anim.setDuration(duration)
        self._collapse_anim.start()
        self.collapsedChanged.emit(self._collapsed)

    def reposition_in_parent(
        self,
        margin: int = SECTION_GAP,
        alignment: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
    ) -> None:
        """Convenience helper for parents anchoring this overlay in ``resizeEvent``."""
        parent = self.parentWidget()
        if parent is None:
            return
        self._update_tier_for_width(parent.width())
        self.adjustSize()

        w = self.width()
        h = self.height()
        pw = parent.width()
        ph = parent.height()
        inset = max(4, min(margin, max(4, (pw - w) // 2)))

        if alignment & Qt.AlignmentFlag.AlignLeft:
            x = inset
        elif alignment & Qt.AlignmentFlag.AlignHCenter:
            x = (pw - w) // 2
        else:
            x = pw - w - inset

        if alignment & Qt.AlignmentFlag.AlignTop:
            y = inset
        elif alignment & Qt.AlignmentFlag.AlignVCenter:
            y = (ph - h) // 2
        else:
            y = ph - h - inset

        x = max(4, min(x, max(4, pw - w - 4)))
        y = max(4, min(y, max(4, ph - h - 4)))
        self.move(x, y)

    def refresh_theme(self) -> None:
        if self._refreshing_theme:
            return
        self._refreshing_theme = True
        try:
            colors = theme_colors()
            self._colors = colors
            self._live_dot.set_color(colors["accent"])
            self._status_label.set_text_color(colors["text"])
            self._inline_return_btn.apply_theme(colors)
            self._toggle_btn.apply_theme(colors)
            self._return_btn.apply_theme(colors)
            self._still_canvas.apply_theme(colors)
            bg = "#0c1017" if _is_dark(colors) else "#151a24"
            self._video_container.setStyleSheet(f"background: {bg}; border-radius: {CONTROL_RADIUS}px;")
            self.update()
        finally:
            self._refreshing_theme = False

    def _on_video_widget_destroyed(self, *_args) -> None:
        self._video_widget = None
        self._stage.setCurrentWidget(self._still_canvas)

    def _sync_toggle_chrome(self, *, animating: bool = False) -> None:
        if self._collapsed:
            self._toggle_btn.set_icon_kind("chevron_up")
            self._toggle_btn.setAccessibleName("展开投放预览")
            self._toggle_btn.setToolTip("展开投放预览")
            if not animating:
                self._inline_return_btn.show()
                self._root_layout.setContentsMargins(10, 6, 8, 6)
                self._root_layout.setSpacing(0)
        else:
            self._toggle_btn.set_icon_kind("chevron_down")
            self._toggle_btn.setAccessibleName("收起投放预览")
            self._toggle_btn.setToolTip("收起投放预览以查看完整图表")
            self._inline_return_btn.hide()
            pad = 10 if self._tier == "standard" else 8
            self._root_layout.setContentsMargins(pad, 8, pad, pad)
            self._root_layout.setSpacing(8)

    def _on_collapse_anim_value(self, value) -> None:
        self._body.setMaximumHeight(max(0, int(value)))
        self._resize_preserving_anchor()

    def _on_collapse_anim_finished(self) -> None:
        self._finalize_collapse_state()

    def _finalize_collapse_state(self) -> None:
        if self._collapsed:
            self._body.setMaximumHeight(0)
            self._body.hide()
        else:
            self._body.setMaximumHeight(_QWIDGETSIZE_MAX)
            self._body.show()
        self._sync_toggle_chrome(animating=False)
        self._resize_preserving_anchor()

    def _resize_preserving_anchor(self) -> None:
        self._root_layout.activate()
        self.updateGeometry()
        if _is_managed_by_parent_layout(self):
            return
        parent = self.parentWidget()
        old_geom = self.geometry()
        target = self.sizeHint()
        if parent is not None and (old_geom.x() > 0 or old_geom.y() > 0 or self.isVisible()):
            anchor_br = old_geom.bottomRight()
            self.resize(target)
            new_x = anchor_br.x() - target.width() + 1
            new_y = anchor_br.y() - target.height() + 1
            max_x = max(4, parent.width() - target.width() - 4)
            max_y = max(4, parent.height() - target.height() - 4)
            self.move(QPoint(max(4, min(new_x, max_x)), max(4, min(new_y, max_y))))
        else:
            self.resize(target)

    def _apply_tier(self, tier: str, *, force: bool = False) -> None:
        if tier == self._tier and not force:
            return
        self._tier = tier
        if tier == "narrow":
            stage_size = QSize(144, 81)
        elif tier == "compact":
            stage_size = QSize(176, 99)
        else:
            stage_size = QSize(224, 126)

        self._stage.setFixedSize(stage_size)
        if not self._collapsed:
            pad = 10 if tier == "standard" else 8
            self._root_layout.setContentsMargins(pad, 8, pad, pad)
        self._resize_preserving_anchor()

    def _update_tier_for_width(self, parent_width: int) -> None:
        if parent_width <= 0:
            return
        tier = self._tier
        if tier == "standard":
            if parent_width < _CORNER_NARROW_ENTER_WIDTH:
                tier = "narrow"
            elif parent_width < _CORNER_COMPACT_ENTER_WIDTH:
                tier = "compact"
        elif tier == "compact":
            if parent_width < _CORNER_NARROW_ENTER_WIDTH:
                tier = "narrow"
            elif parent_width >= _CORNER_COMPACT_EXIT_WIDTH:
                tier = "standard"
        else:  # narrow
            if parent_width >= _CORNER_COMPACT_EXIT_WIDTH:
                tier = "standard"
            elif parent_width >= _CORNER_NARROW_EXIT_WIDTH:
                tier = "compact"
        self._apply_tier(tier)

    def _install_parent_watcher(self, parent: QWidget | None) -> None:
        if self._watched_parent is parent:
            return
        if self._watched_parent is not None:
            try:
                self._watched_parent.removeEventFilter(self)
            except RuntimeError:
                pass
        self._watched_parent = parent
        if parent is not None:
            parent.installEventFilter(self)
            if parent.width() > 0:
                self._update_tier_for_width(parent.width())

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._watched_parent and event.type() == QEvent.Type.Resize:
            width = event.size().width() if isinstance(event, QResizeEvent) else self._watched_parent.width()
            self._update_tier_for_width(width)
        return super().eventFilter(watched, event)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.ParentChange:
            self._install_parent_watcher(self.parentWidget())

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        parent = self.parentWidget()
        if parent is not None and parent.width() > 0:
            self._update_tier_for_width(parent.width())

    def hideEvent(self, event) -> None:  # type: ignore[override]
        super().hideEvent(event)
        if self._collapse_anim.state() == QAbstractAnimation.State.Running:
            self._collapse_anim.stop()
            self._finalize_collapse_state()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = float(INNER_RADIUS)

        # Subtle outer contrast hairline + surface card fill (no QGraphicsEffect,
        # preserving hardware-accelerated video child widgets).
        dark = _is_dark(self._colors)
        card_bg = QColor(self._colors["surface"])
        border = QColor(self._colors["border"])

        painter.setPen(QPen(border, 1.0))
        painter.setBrush(card_bg)
        painter.drawRoundedRect(rect, radius, radius)

        if dark:
            inner_highlight = QColor(255, 255, 255, 14)
            painter.setPen(QPen(inner_highlight, 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(1.0, 1.0, -1.0, -1.0), max(2.0, radius - 1.0), max(2.0, radius - 1.0))
