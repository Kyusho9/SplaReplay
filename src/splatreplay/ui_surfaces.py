"""Shared native dialog controls: one palette, focus treatment and spacing system."""
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractSpinBox, QCheckBox, QComboBox, QFormLayout, QFrame,
    QPushButton, QRadioButton, QToolButton, QWidget,
)

from .setting_controls import SettingsWheelGuard, SwitchIndicator
from .ui_theme import (
    CARD_RADIUS, CONTROL_RADIUS, INNER_RADIUS,
    ROW_GAP, SECTION_GAP, chevron_path, is_dark_theme, primary_button_styles, theme_colors, watch_theme,
)

# Semantic padding hierarchy: (left, top, right, bottom) with distinct H > V rhythm.
CARD_PADDING = (18, 16, 18, 16)
INNER_CARD_PADDING = (14, 12, 14, 12)
CALLOUT_PADDING = (16, 12, 16, 12)
BANNER_PADDING = (16, 10, 16, 10)
BADGE_PADDING = (9, 3, 9, 3)
DIALOG_MARGINS = (20, 18, 20, 18)

_REPOLISHING: set[int] = set()


def surface_tokens(colors=None):
    """Derived semantic tones for borders, soft callouts and focus rings."""
    c = colors or theme_colors()
    accent = {name: c[name] for name in ("accent_soft", "accent_border", "accent_text", "checked_hover")}
    if is_dark_theme(c):
        return {
            "card_border": "#272f3e",
            "divider": "#232a38",
            "input_border": "#30394a",
            **accent,
            "disabled_bg": "#222834",
            "warning_soft": "#2a2418",
            "warning_border": "#5a4a24",
            "ok_soft": "#1b291e",
            "ok_border": "#34573b",
            "error_soft": "#2d1d21",
            "error_border": "#68383f",
            "error_hover": "#392228",
            "info_soft": "#202733",
            "info_border": "#7c8fa8",
            "disabled_card": "#141820",
        }
    return {
        "card_border": "#dfe4ec",
        "divider": "#e2e6ee",
        "input_border": "#d0d7e3",
        **accent,
        "disabled_bg": "#e5e9f0",
        "warning_soft": "#fdf6e7",
        "warning_border": "#e5c78a",
        "ok_soft": "#edf7e8",
        "ok_border": "#a8d49a",
        "error_soft": "#fdf0f1",
        "error_border": "#e4aeb3",
        "error_hover": "#f9e3e6",
        "info_soft": "#eef2f7",
        "info_border": "#4b5c73",
        "disabled_card": "#f0f2f6",
    }


def set_surface_role(widget, role, *, state=None):
    """Update semantic role/state and refresh QFrame styled padding and layout geometry."""
    if widget.property("role") != role:
        widget.setProperty("role", role)
    if state is not None and widget.property("state") != state:
        widget.setProperty("state", state)
    repolish(widget)
    return widget


def repolish(widget):
    """Refresh Qt stylesheet state, QFrame styled frame widths, and layout geometry."""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget_id = id(widget)
    if isinstance(widget, QFrame) and widget_id not in _REPOLISHING:
        _REPOLISHING.add(widget_id)
        try:
            QCoreApplication.sendEvent(widget, QEvent(QEvent.Type.StyleChange))
        finally:
            _REPOLISHING.discard(widget_id)
    widget.updateGeometry()
    parent = widget.parentWidget()
    if parent is not None and parent.layout() is not None:
        parent.layout().invalidate()
    widget.update()


def menu_button(button):
    """Reserve arrow space on the original button; keep native menu/keyboard handling."""
    button.setProperty("menuButton", True)
    repolish(button)
    return button


class KeyboardFocusTracker(QObject):
    """Mark non-switch checkboxes/radios only on explicit keyboard focus, never mouse or initial show."""

    _KEYBOARD_REASONS = {
        Qt.FocusReason.TabFocusReason,
        Qt.FocusReason.BacktabFocusReason,
        Qt.FocusReason.ShortcutFocusReason,
    }

    def eventFilter(self, watched, event):
        etype = event.type()
        if etype == QEvent.Type.FocusIn:
            if event.reason() in self._KEYBOARD_REASONS:
                self._set_flag(watched, True)
            elif event.reason() != Qt.FocusReason.ActiveWindowFocusReason:
                self._set_flag(watched, False)
        elif etype == QEvent.Type.FocusOut:
            if event.reason() != Qt.FocusReason.ActiveWindowFocusReason:
                self._set_flag(watched, False)
        elif etype == QEvent.Type.MouseButtonPress:
            self._set_flag(watched, False)
        elif etype == QEvent.Type.KeyPress and event.key() in (
            Qt.Key.Key_Space, Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Left, Qt.Key.Key_Right,
        ):
            self._set_flag(watched, True)
        return False

    @staticmethod
    def _set_flag(widget, active):
        active = bool(active)
        if bool(widget.property("keyboardFocus")) != active:
            widget.setProperty("keyboardFocus", active)
            repolish(widget)


class RangeArrow(QWidget):
    """Theme-aware vector range separator replacing literal '→' graphics."""

    def __init__(self, parent=None, *, accessible_name="至"):
        super().__init__(parent)
        self.setFixedSize(18, 16)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName(accessible_name)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._theme = watch_theme(self, self.update)

    def paintEvent(self, event):
        c = theme_colors()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = c["muted"] if self.isEnabled() else c["disabled"]
        pen = QPen(
            QColor(color), 1.6,
            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin,
        )
        painter.setPen(pen)
        cy = self.height() / 2.0
        left = 3.0
        right = self.width() - 3.5
        painter.drawLine(QPointF(left, cy), QPointF(right, cy))
        painter.drawPolyline(QPolygonF([
            QPointF(right - 4.0, cy - 3.5),
            QPointF(right, cy),
            QPointF(right - 4.0, cy + 3.5),
        ]))


@lru_cache(maxsize=1)
def _checkmark_directory():
    return TemporaryDirectory(prefix="splareplay-checkmarks-")


@lru_cache(maxsize=64)
def checkmark_path(color, *, menu=False):
    """Qt stylesheets require a file URL for their checked-indicator artwork."""
    filename, original = ("menu-check-light.svg", "#526c00") if menu else ("check.svg", "#171b17")
    source = Path(__file__).parent / "assets" / "ui" / filename
    if color == original:
        return source.as_posix()
    try:
        target = Path(_checkmark_directory().name) / f"{color[1:]}-{filename}"
        target.write_text(source.read_text().replace(original, color), encoding="utf-8")
        return target.as_posix()
    except OSError:
        return source.as_posix()


def menu_styles(selector=""):
    c = theme_colors()
    t = surface_tokens(c)
    root = selector + " " if selector else ""
    def q(name):
        return ", ".join(root + part.strip() for part in name.split(","))
    tick = checkmark_path(c["accent"], menu=True)
    return f"""
        {q('QPushButton[menuButton="true"], QToolButton[menuButton="true"]')} {{ padding-right: 32px; }}
        {q('QPushButton[menuButton="true"]:focus, QToolButton[menuButton="true"]:focus')} {{ padding-right: 31px; }}
        {q('QPushButton[menuButton="true"]::menu-indicator, QToolButton[menuButton="true"]::menu-indicator')} {{
            image: url("{chevron_path()}"); width: 14px; height: 14px;
            subcontrol-origin: padding; subcontrol-position: center right; right: 10px;
            background: transparent; border: none; }}
        {q('QMenu')} {{ background: {c['surface']}; color: {c['text']}; font-size: 14px;
            border: 1px solid {t['input_border']}; border-radius: {INNER_RADIUS}px; padding: 5px; }}
        {q('QMenu::item')} {{ padding: 7px 26px; min-height: 22px; border: none; border-radius: {CONTROL_RADIUS}px; }}
        {q('QMenu::item:selected')} {{ color: {c['text']}; background: {c['raised']}; }}
        {q('QMenu::item:disabled')} {{ color: {c['disabled']}; background: transparent; }}
        {q('QMenu::separator')} {{ height: 1px; background: {t['divider']}; margin: 5px 10px; }}
        {q('QMenu::indicator')} {{ width: 16px; height: 16px; background: transparent; border: none; }}
        {q('QMenu::indicator:checked')} {{ image: url("{tick}"); }}
        {q('QMenu::indicator:unchecked')} {{ image: none; }}
    """


def surface_styles(selector=""):
    """A scoped sheet so video pixels and custom timelines are never recolored."""
    c = theme_colors()
    t = surface_tokens(c)
    root = selector + " " if selector else ""
    def q(name):
        return ", ".join(root + part.strip() for part in name.split(","))
    check = checkmark_path(c["on_accent"])
    badge_radius = max(4, CONTROL_RADIUS - 2)
    badge_pad = f"{BADGE_PADDING[1]}px {BADGE_PADDING[2]}px {BADGE_PADDING[3]}px {BADGE_PADDING[0]}px"
    callout_pad = f"{CALLOUT_PADDING[1]}px {CALLOUT_PADDING[2]}px {CALLOUT_PADDING[3]}px {CALLOUT_PADDING[0]}px"
    return f"""
        {q('QLabel')} {{ color: {c['text']}; background: transparent; }}
        {q('QLabel[role="eyebrow"], QLabel[role="badge"]')} {{ color: {t['accent_text']}; background: {t['accent_soft']};
            border: 1px solid {t['accent_border']}; border-radius: {badge_radius}px;
            padding: {badge_pad}; font-size: 12px; font-weight: 600; }}
        {q('QLabel[role="badge"][state="info"]')} {{ color: {c['info']}; background: {t['info_soft']};
            border: 1px solid {t['info_border']}; }}
        {q('QLabel[role="badge"][state="ok"]')} {{ color: {c['success']}; background: {t['ok_soft']};
            border: 1px solid {t['ok_border']}; }}
        {q('QLabel[role="badge"][state="warning"]')} {{ color: {c['warning']}; background: {t['warning_soft']};
            border: 1px solid {t['warning_border']}; }}
        {q('QLabel[role="badge"][state="error"]')} {{ color: {c['danger']}; background: {t['error_soft']};
            border: 1px solid {t['error_border']}; }}
        {q('QLabel[role="hint"]')} {{ color: {c['muted']}; font-size: 12px; }}
        {q('QLabel[role="hint"][statusState="error"]')} {{ color: {c['danger']}; }}
        {q('QLabel[role="hint"][statusState="warning"]')} {{ color: {c['warning']}; }}
        {q('QLabel[role="hint"][statusState="ok"]')} {{ color: {c['success']}; }}
        {q('QLabel[role="fieldLabel"]')} {{ color: {c['text']}; font-size: 14px; font-weight: 500; }}
        {q('QLabel[role="heading"]')} {{ font-size: 22px; font-weight: 700; color: {c['text']}; }}
        {q('QLabel[role="subtitle"]')} {{ font-size: 14px; font-weight: 500; color: {c['text']}; }}
        {q('QLabel[role="cardTitle"]')} {{ color: {c['muted']}; font-size: 13px; font-weight: 600; }}
        {q('QLabel[role="result"]')} {{ color: {c['text']}; background: {c['surface']};
            border: 1px solid {t['card_border']}; border-radius: {INNER_RADIUS}px; padding: {callout_pad}; }}
        {q('QLabel[role="result"][state="ok"]')} {{ color: {c['success']}; background: {t['ok_soft']};
            border: 1px solid {t['ok_border']}; }}
        {q('QLabel[role="result"][state="pending"]')} {{ color: {c['muted']}; background: {c['raised']};
            border: 1px solid {t['card_border']}; }}
        {q('QLabel[role="result"][state="warning"]')} {{ color: {c['warning']}; background: {t['warning_soft']};
            border: 1px solid {t['warning_border']}; }}
        {q('QLabel[role="result"][state="error"]')} {{ color: {c['danger']}; background: {t['error_soft']};
            border: 1px solid {t['error_border']}; }}
        {q('QLabel[role="callout"]')} {{ color: {c['text']}; background: {t['warning_soft']};
            border: 1px solid {t['warning_border']}; border-radius: {INNER_RADIUS}px; padding: {callout_pad}; font-size: 13px; }}
        {q('QLabel[role="callout"][state="info"]')} {{ color: {c['text']}; background: {t['info_soft']};
            border: 1px solid {t['info_border']}; }}
        {q('QLabel[role="callout"][state="ok"]')} {{ color: {c['success']}; background: {t['ok_soft']};
            border: 1px solid {t['ok_border']}; }}
        {q('QLabel[role="callout"][state="error"]')} {{ color: {c['danger']}; background: {t['error_soft']};
            border: 1px solid {t['error_border']}; }}
        {q('QLabel[role="warning"]')} {{ color: {c['warning']}; font-size: 12px; }}
        {q('QLabel[role="error"]')} {{ color: {c['danger']}; font-size: 12px; }}
        {q('QLabel[role="warningBox"]')} {{ color: {c['warning']}; background: {t['warning_soft']};
            border: 1px solid {t['warning_border']}; border-radius: {INNER_RADIUS}px; padding: {callout_pad}; font-size: 13px; }}
        {q('QLabel[role="statusBar"]')} {{ color: {c['muted']}; font-size: 12px; }}
        {q('QLabel[role="statusBar"][statusState="ok"]')} {{ color: {c['success']}; }}
        {q('QLabel[role="statusBar"][statusState="error"]')} {{ color: {c['danger']}; }}
        {q('QLabel[role="statusBar"][statusState="warning"]')} {{ color: {c['warning']}; }}
        {q('QFrame[role="divider"]')} {{ background: {t['divider']}; border: none; }}
        {q('QWidget[role="card"], QGroupBox')} {{ background: {c['surface']};
            border: 1px solid {t['card_border']}; border-radius: {CARD_RADIUS}px; padding: 0; margin: 0; }}
        {q('QGroupBox[settingsContainer="true"]')} {{ background: transparent;
            border: none; border-radius: 0px; padding: 0; margin: 0; }}
        {q('QWidget[role="innerCard"], QFrame[role="innerCard"]')} {{ background: {c['raised']};
            border: 1px solid {t['card_border']}; border-radius: {INNER_RADIUS}px; }}
        {q('QWidget[role="statusStrip"]')} {{ background: {c['surface']};
            border: 1px solid {t['card_border']}; border-radius: {INNER_RADIUS}px; }}
        {q('QWidget[role="banner"]')} {{ background: {t['info_soft']};
            border: 1px solid {t['info_border']}; border-radius: {INNER_RADIUS}px; }}
        {q('QWidget[role="banner"][state="accent"]')} {{ background: {t['accent_soft']};
            border: 1px solid {t['accent_border']}; }}
        {q('QWidget[role="banner"][state="error"]')} {{ background: {t['error_soft']};
            border: 1px solid {t['error_border']}; }}
        {q('QWidget[role="banner"][state="warning"]')} {{ background: {t['warning_soft']};
            border: 1px solid {t['warning_border']}; }}
        {q('QWidget[role="banner"][state="ok"]')} {{ background: {t['ok_soft']};
            border: 1px solid {t['ok_border']}; }}
        {q('QGroupBox[choiceCard="true"]')} {{ background: {c['surface']};
            border: 1px solid {t['card_border']}; border-radius: {CARD_RADIUS}px; padding: 1px; }}
        {q('QGroupBox[choiceCard="true"]:hover')} {{ border-color: {c['border']}; background: {c['surface']}; }}
        {q('QGroupBox[choiceCard="true"][selected="true"]')} {{ border: 2px solid {c['accent']};
            background: {t['accent_soft']}; padding: 0px; }}
        {q('QGroupBox[choiceCard="true"][unavailable="true"]')} {{ background: {t['disabled_card']};
            border: 1px solid {t['divider']}; padding: 1px; }}
        {q('QGroupBox[choiceCard="true"][unavailable="true"]:hover')} {{ background: {t['disabled_card']};
            border-color: {t['divider']}; }}
        {q('QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox')} {{ background: {c['raised']}; color: {c['text']};
            border: 1px solid {t['input_border']}; border-radius: {CONTROL_RADIUS}px; padding: 7px 11px; min-height: 22px; }}
        {q('QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover')} {{ border-color: {c['border']}; }}
        {q('QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus')} {{
            border: 2px solid {c['accent']}; padding: 6px 10px; background: {c['surface']}; }}
        {q('QLineEdit[state="error"], QSpinBox[state="error"], QDoubleSpinBox[state="error"], QComboBox[state="error"]')} {{
            border-color: {c['danger']}; }}
        {q('QLineEdit:read-only')} {{ color: {c['muted']}; }}
        {q('QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled')} {{
            color: {c['disabled']}; background: {t['disabled_card']}; border-color: {t['divider']}; }}
        {q('QComboBox')} {{ padding-right: 32px; }}
        {q('QComboBox:focus')} {{ padding-right: 31px; }}
        {q('QComboBox::drop-down')} {{ width: 26px; border: none; background: transparent; }}
        {q('QComboBox::down-arrow')} {{ image: url("{chevron_path()}"); width: 16px; height: 16px; }}
        {q('QComboBox[customChoice="true"]::down-arrow')} {{ image: none; }}
        {q('QComboBox[segmentedChoice="true"]')} {{ background: transparent; border: none; padding: 0px; min-height: 0px; }}
        {q('QComboBox[segmentedChoice="true"]:focus')} {{ background: transparent; border: none; padding: 0px; min-height: 0px; }}
        {q('QComboBox QAbstractItemView')} {{ background: {c['surface']}; color: {c['text']};
            border: 1px solid {t['input_border']}; border-radius: {INNER_RADIUS}px; padding: 5px; outline: none;
            selection-background-color: {c['selection']}; }}
        {q('QPushButton, QToolButton')} {{ background: {c['raised']}; color: {c['text']};
            border: 1px solid {t['input_border']}; border-radius: {CONTROL_RADIUS}px; padding: 8px 15px; font-weight: 500; }}
        {q('QPushButton:hover, QToolButton:hover')} {{ background: {c['hover']}; border-color: {c['border']}; }}
        {q('QPushButton:pressed, QToolButton:pressed')} {{ background: {c['raised']}; }}
        {q('QPushButton:focus, QToolButton:focus')} {{ border: 2px solid {c['accent']}; padding: 7px 14px; }}
        {q('QPushButton[role="primary"]')} {{ font-weight: 600; }}
        {q('QPushButton[role="danger"]')} {{ background: {t['error_soft']}; color: {c['danger']};
            border: 1px solid {t['error_border']}; font-weight: 600; padding: 8px 15px; }}
        {q('QPushButton[role="danger"]:hover')} {{ background: {t['error_hover']}; border-color: {c['danger']}; }}
        {q('QPushButton[role="danger"]:pressed')} {{ background: {t['error_soft']}; }}
        {q('QPushButton[role="danger"]:focus')} {{ border: 2px solid {c['danger']}; padding: 7px 14px; }}
        {q('QPushButton[role="danger"]:disabled')} {{ background: {t['disabled_bg']}; color: {c['disabled']};
            border-color: transparent; }}
        {q('QPushButton[role="quiet"]')} {{ background: transparent; color: {c['muted']};
            border: 1px solid transparent; padding: 7px 11px; }}
        {q('QPushButton[role="quiet"]:hover')} {{ background: {c['raised']}; color: {c['text']}; border-color: transparent; }}
        {q('QPushButton[role="quiet"]:focus')} {{ border: 2px solid {c['accent']}; padding: 6px 10px; }}
        {q('QPushButton[role="disclosure"]')} {{ background: transparent; color: {c['muted']};
            border: 1px solid transparent; border-radius: {CONTROL_RADIUS}px; text-align: left;
            padding: 7px 12px 7px 8px; font-weight: 500; }}
        {q('QPushButton[role="disclosure"]:hover')} {{ background: {c['hover']}; color: {c['text']}; }}
        {q('QPushButton[role="disclosure"]:checked')} {{ color: {c['text']}; }}
        {q('QPushButton[role="disclosure"]:focus')} {{ border: 2px solid {c['accent']}; padding: 6px 11px 6px 7px; }}
        {q('QPushButton[role="step"]')} {{ background: transparent; color: {c['muted']};
            border: 1px solid transparent; border-radius: {CONTROL_RADIUS}px; padding: 7px 11px; font-size: 13px; font-weight: 500; }}
        {q('QPushButton[role="step"]:hover')} {{ background: {c['hover']}; color: {c['text']}; }}
        {q('QPushButton[role="step"][stepState="done"]')} {{ background: {c['surface']}; color: {c['text']};
            border: 1px solid {t['card_border']}; }}
        {q('QPushButton[role="step"][stepState="done"]:hover')} {{ background: {c['hover']}; border-color: {c['border']}; }}
        {q('QPushButton[role="step"][stepState="current"], QPushButton[role="step"]:checked')} {{
            background: {c['nav_bg']}; color: {c['nav_ink']};
            border: 1px solid {c['nav_mark']}; font-weight: 600; }}
        {q('QPushButton[role="step"][stepState="upcoming"], QPushButton[role="step"]:disabled')} {{
            background: transparent; color: {c['disabled']}; border: 1px solid {t['divider']}; }}
        {q('QPushButton[role="step"]:focus')} {{ border: 2px solid {c['nav_focus']}; padding: 6px 10px; }}
        {q('QPushButton:disabled, QToolButton:disabled')} {{ background: {t['disabled_bg']}; color: {c['disabled']}; border-color: transparent; }}
        {q('QCheckBox, QRadioButton')} {{ color: {c['text']}; spacing: 10px; min-height: 28px;
            border: 1px solid transparent; border-radius: {CONTROL_RADIUS}px; padding: 2px 6px 2px 3px; background: transparent; }}
        {q('QCheckBox[keyboardFocus="true"]:focus, QRadioButton[keyboardFocus="true"]:focus')} {{
            border: 2px solid {c['accent']}; padding: 1px 5px 1px 2px; outline: none; }}
        {q('QCheckBox::indicator, QListWidget::indicator')} {{ width: 18px; height: 18px; border-radius: 5px;
            border: 1px solid {c['muted']}; background: {c['surface']}; }}
        {q('QCheckBox::indicator:unchecked:hover, QListWidget::indicator:unchecked:hover')} {{ border-color: {c['accent']}; }}
        {q('QCheckBox::indicator:checked, QListWidget::indicator:checked')} {{ border-color: {c['accent']}; background: {c['accent_fill']}; image: url("{check}"); }}
        {q('QCheckBox::indicator:checked:hover, QListWidget::indicator:checked:hover')} {{ border-color: {c['accent']}; background: {t['checked_hover']}; image: url("{check}"); }}
        {q('QCheckBox::indicator:disabled, QListWidget::indicator:disabled')} {{ border-color: {t['divider']}; background: {t['disabled_card']}; image: none; }}
        {q('QCheckBox::indicator:checked:disabled, QListWidget::indicator:checked:disabled')} {{ border-color: {c['disabled']}; background: {c['disabled']}; image: url("{check}"); }}
        {q('QCheckBox[animatedSwitch="true"], QCheckBox[animatedSwitch="true"]:hover, QCheckBox[animatedSwitch="true"]:focus, QCheckBox[animatedSwitch="true"]:disabled')} {{
            border: none; border-radius: 0px; padding: 0px; background: transparent; outline: none; }}
        {q('QCheckBox[animatedSwitch="true"]::indicator, QCheckBox[animatedSwitch="true"]::indicator:checked, QCheckBox[animatedSwitch="true"]::indicator:unchecked, QCheckBox[animatedSwitch="true"]::indicator:hover, QCheckBox[animatedSwitch="true"]::indicator:pressed, QCheckBox[animatedSwitch="true"]::indicator:checked:hover, QCheckBox[animatedSwitch="true"]::indicator:unchecked:hover, QCheckBox[animatedSwitch="true"]::indicator:checked:pressed, QCheckBox[animatedSwitch="true"]::indicator:unchecked:pressed, QCheckBox[animatedSwitch="true"]::indicator:disabled, QCheckBox[animatedSwitch="true"]::indicator:checked:disabled, QCheckBox[animatedSwitch="true"]::indicator:unchecked:disabled')} {{
            width: 40px; height: 28px; border: none; background: transparent; image: none; }}
        {q('QRadioButton::indicator')} {{ width: 18px; height: 18px; border-radius: 10px;
            border: 1px solid {c['muted']}; background: {c['surface']}; }}
        {q('QRadioButton::indicator:unchecked:hover')} {{ border-color: {c['accent']}; }}
        {q('QRadioButton::indicator:checked')} {{ border: 5px solid {c['accent']}; width: 10px; height: 10px; border-radius: 10px; background: {c['surface']}; }}
        {q('QRadioButton::indicator:disabled')} {{ border-color: {t['divider']}; background: {t['disabled_card']}; }}
        {q('QRadioButton::indicator:checked:disabled')} {{ border: 5px solid {c['disabled']}; width: 10px; height: 10px; border-radius: 10px; background: {t['disabled_card']}; }}
        {q('QRadioButton:disabled, QCheckBox:disabled')} {{ color: {c['disabled']}; }}
        {q('QScrollArea')} {{ border: none; background: transparent; }}
        {q('QScrollBar:vertical')} {{ width: 6px; background: transparent; }}
        {q('QScrollBar::handle:vertical')} {{ background: {c['border']}; border-radius: 3px; min-height: 28px; }}
        {q('QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical')} {{ height: 0; }}
        {q('QListWidget')} {{ background: {c['surface']}; color: {c['text']};
            border: 1px solid {t['card_border']}; border-radius: {INNER_RADIUS}px; padding: 5px; outline: none; }}
        {q('QListWidget:focus')} {{ border: 2px solid {c['accent']}; padding: 4px; }}
        {q('QListWidget::item')} {{ padding: 9px 12px; border-radius: {CONTROL_RADIUS}px; }}
        {q('QListWidget::item:hover')} {{ background: {c['raised']}; }}
        {q('QListWidget::item:selected')} {{ background: {c['selection']}; color: {c['text']}; }}
        {q('QListWidget::item:disabled')} {{ color: {c['disabled']}; background: transparent; }}
        {q('QProgressBar')} {{ background: {c['raised']}; color: {c['text']}; border: none; border-radius: 3px; text-align: center; }}
        {q('QProgressBar::chunk')} {{ background: {c['accent_fill']}; border-radius: 3px; }}
    """ + primary_button_styles(q('QPushButton[role="primary"]'), c) + menu_styles(selector)


def install_dialog_style(dialog, *, primary=(), toggles=(), flexible=()):
    """Keep original controls/signals; apply independent live system theme support."""
    dialog.setObjectName('modernDialog')
    if dialog.layout():
        dialog.layout().setContentsMargins(*DIALOG_MARGINS)
        dialog.layout().setSpacing(SECTION_GAP)
    dialog._modern_wheel = SettingsWheelGuard(dialog)
    for button in dialog.findChildren(QPushButton) + dialog.findChildren(QToolButton):
        if button.menu() is not None:
            menu_button(button)
    for spin in dialog.findChildren(QAbstractSpinBox):
        spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        spin.setMaximumWidth(160)
        spin.setAlignment(Qt.AlignmentFlag.AlignRight)
    for combo in dialog.findChildren(QComboBox):
        combo.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        combo.installEventFilter(dialog._modern_wheel)
        if combo not in flexible:
            combo.setMaximumWidth(360)
    for form in dialog.findChildren(QFormLayout):
        form.setHorizontalSpacing(SECTION_GAP)
        form.setVerticalSpacing(ROW_GAP)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    for button in primary:
        button.setProperty('role', 'primary')
    dialog._modern_focus = KeyboardFocusTracker(dialog)
    toggle_set = set(toggles)
    for control in dialog.findChildren(QCheckBox) + dialog.findChildren(QRadioButton):
        control.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
        if control not in toggle_set:
            control.installEventFilter(dialog._modern_focus)
    dialog._modern_switches = []
    for checkbox in toggles:
        checkbox.setProperty('animatedSwitch', True)
        dialog._modern_switches.append(SwitchIndicator(checkbox))
    def apply():
        c = theme_colors()
        base_controls = (
            "#modernDialog QLabel, #modernDialog QPushButton, #modernDialog QToolButton, "
            "#modernDialog QLineEdit, #modernDialog QSpinBox, #modernDialog QDoubleSpinBox, "
            "#modernDialog QComboBox, #modernDialog QCheckBox, #modernDialog QRadioButton, "
            "#modernDialog QListWidget { font-size:14px; }"
        )
        dialog.setStyleSheet(
            f"QDialog#modernDialog {{ background:{c['window']}; color:{c['text']}; font-size:14px; }}"
            + base_controls + surface_styles('#modernDialog')
        )
    dialog._modern_theme = watch_theme(dialog, apply)
