"""Application appearance for native controls and custom-painted surfaces."""
from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from .interface_colors import DEFAULT_CUSTOM_COLOR, DEFAULT_PRESET, build_palette

CARD_RADIUS = 16
INNER_RADIUS = 12
CONTROL_RADIUS = 8
CONTROL_GAP = 8
# Adjacent controls, related rows and separate sections use increasing gutters.
ROW_GAP = 12
SECTION_GAP = 16
CARD_INSET = 16


def _brand_colors(preset, custom, dark):
    colors = build_palette(preset, custom, dark)
    colors["selection"] = colors["accent_soft"]
    return colors


LIGHT = {
    "window": "#f5f6f8", "surface": "#ffffff", "raised": "#eceef3", "hover": "#e3e6ee",
    "text": "#202735", "muted": "#596579", "disabled": "#848b99", "border": "#c6cedb",
    **_brand_colors(DEFAULT_PRESET, DEFAULT_CUSTOM_COLOR, False),
    "info": "#36475e", "danger": "#b32c38", "success": "#1f7049",
    "warning": "#8f5b00", "track": "#b2bdce", "pink": "#bd3976",
    # Timeline lanes: recorded coverage vs. unsaved gaps, and clip categories.
    "lane": "#eceff4", "gap": "#dfe3ea", "clip_kill": "#7e5cc9", "clip_death": "#c4505c",
    "clip_trade": "#486d76", "clip_manual": "#3f7fb8", "clip_other": "#6c7a91", "clip_text": "#ffffff", "scrim": "#141822cc",
}
DARK = {
    "window": "#0f1217", "surface": "#1a1f28", "raised": "#242a37", "hover": "#303849",
    "text": "#eef0fa", "muted": "#9da8bd", "disabled": "#8c96aa", "border": "#343c4c",
    **_brand_colors(DEFAULT_PRESET, DEFAULT_CUSTOM_COLOR, True),
    "info": "#b6c6dc", "danger": "#ffb4ab", "success": "#4fd18b",
    "warning": "#e9c46a", "track": "#59667f", "pink": "#ff8caf",
    "lane": "#20252f", "gap": "#2b3240", "clip_kill": "#ac80ed", "clip_death": "#dc8c8c",
    "clip_trade": "#95b2b8", "clip_manual": "#7fb6e6", "clip_other": "#8d99ae", "clip_text": "#111522", "scrim": "#10141ccc",
}


def interface_color_choice():
    manager = getattr(QApplication.instance(), "_splareplay_system_theme", None)
    return (manager.preset, manager.custom) if manager else (DEFAULT_PRESET, DEFAULT_CUSTOM_COLOR)


@lru_cache(maxsize=32)
def _interface_palette(dark, preset, custom):
    base = DARK if dark else LIGHT
    if preset == DEFAULT_PRESET:
        return base
    return {**base, **_brand_colors(preset, custom, dark)}


def is_dark_theme(colors):
    return QColor(colors["window"]).lightness() < 128


def theme_colors(dark=None):
    """Use the application palette, never a locally styled widget's palette."""
    app = QApplication.instance()
    if dark is None:
        dark = app is not None and app.palette().color(QPalette.ColorRole.Window).lightness() < 128
    return _interface_palette(dark, *interface_color_choice())


def primary_button_styles(selector, colors, *, padding=(7, 18)):
    """Share primary action states across the desktop, vault and dialogs."""
    c = colors
    vertical, horizontal = padding
    return f"""
        {selector} {{ background: {c['primary_fill']}; color: {c['primary_ink']};
            border: 1px solid {c['primary_border']}; padding: {vertical + 1}px {horizontal + 1}px; }}
        {selector}:hover {{ background: {c['primary_hover']}; border-color: {c['primary_hover_border']}; }}
        {selector}:pressed {{ background: {c['primary_pressed']}; border-color: {c['primary_pressed_border']}; }}
        {selector}:focus {{ border: 2px solid {c['primary_focus']}; padding: {vertical}px {horizontal}px; }}
        {selector}:disabled {{ background: {c['primary_disabled_bg']}; color: {c['disabled']};
            border-color: {c['primary_disabled_bg']}; }}
    """


def themed_palette(dark, *, colors=None):
    """Build both active and disabled roles, including native menu popups."""
    colors = colors or theme_colors(dark)
    palette = QPalette()
    roles = {
        "Window": "window", "WindowText": "text", "Base": "surface", "AlternateBase": "raised",
        "Text": "text", "Button": "raised", "ButtonText": "text", "ToolTipBase": "surface",
        "ToolTipText": "text", "Highlight": "accent_fill", "HighlightedText": "on_accent",
        "Link": "accent", "LinkVisited": "accent_text", "PlaceholderText": "muted",
        "Light": "surface", "Midlight": "raised", "Mid": "border", "Dark": "border", "Shadow": "border",
        "Accent": "accent",
    }
    for name, token in roles.items():
        palette.setColor(getattr(QPalette.ColorRole, name), QColor(colors[token]))
    for name in ("WindowText", "Text", "ButtonText", "PlaceholderText"):
        palette.setColor(QPalette.ColorGroup.Disabled, getattr(QPalette.ColorRole, name), QColor(colors["disabled"]))
    return palette


class SystemTheme(QObject):
    changed = Signal(bool)

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.dark = None
        self.scheme = "system"
        # Some Qt platform plugins report Unknown. Remember the original system
        # palette before this manager installs an explicit application palette.
        self.system_dark = app.palette().color(QPalette.ColorRole.Window).lightness() < 128
        self.preset, self.custom = DEFAULT_PRESET, DEFAULT_CUSTOM_COLOR
        app.styleHints().colorSchemeChanged.connect(self._system_changed)
        self._system_changed(app.styleHints().colorScheme())

    def _system_changed(self, scheme):
        if self.scheme == "system":
            if scheme != Qt.ColorScheme.Unknown:
                self.system_dark = scheme == Qt.ColorScheme.Dark
            self.apply(self.system_dark)

    def set_interface_colors(self, preset, custom, *, scheme=None):
        custom = custom.lower() if preset == "custom" else DEFAULT_CUSTOM_COLOR
        recolor = (preset, custom) != (self.preset, self.custom)
        self.preset, self.custom = preset, custom
        dark = self.dark
        if scheme is not None and scheme != self.scheme:
            self.scheme = scheme
            hints = self.app.styleHints()
            if scheme == "system":
                hints.unsetColorScheme()
                current = hints.colorScheme()
                if current != Qt.ColorScheme.Unknown:
                    self.system_dark = current == Qt.ColorScheme.Dark
                dark = self.system_dark
            else:
                dark = scheme == "dark"
                hints.setColorScheme(Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light)
        self.apply(dark, refresh=recolor)

    def apply(self, dark, *, refresh=False):
        """Apply a detected scheme; also usable by isolated visual QA."""
        dark = bool(dark)
        if self.dark == dark and not refresh:
            return
        from .squid_emblem import brand_icon
        self.dark = dark
        colors = _interface_palette(dark, self.preset, self.custom)
        self.app.setPalette(themed_palette(dark, colors=colors))
        self.app.setWindowIcon(brand_icon(dark=dark, preset=self.preset, custom=self.custom))
        # Refresh inherited colors on local stylesheets in Qt. Enumerating every
        # native widget in Python can wrap a Chromium or closing widget mid-teardown.
        self.app.setStyleSheet(self.app.styleSheet() or "/* Inherit the application palette. */")
        self.changed.emit(dark)


def install_system_theme(app=None):
    app = app or QApplication.instance()
    if app is None:
        raise RuntimeError("Create QApplication before installing its theme")
    manager = getattr(app, "_splareplay_system_theme", None)
    if manager is None:
        manager = SystemTheme(app)
        app._splareplay_system_theme = manager
    return manager


class _ThemeBinding(QObject):
    def __init__(self, widget, callback):
        super().__init__(widget)
        self.callback = callback
        self._last = None
        widget.installEventFilter(self)
        # A widget with its own stylesheet may not receive a new inherited
        # palette event. Listen at application level as well.
        QApplication.instance().paletteChanged.connect(self.refresh)
        self._manager = getattr(QApplication.instance(), "_splareplay_system_theme", None)
        if self._manager:
            self._manager.changed.connect(self.refresh)
        self.refresh()

    def dispose(self):
        self.parent().removeEventFilter(self)
        QApplication.instance().paletteChanged.disconnect(self.refresh)
        if self._manager:
            self._manager.changed.disconnect(self.refresh)

    def refresh(self, *_args):
        colors = theme_colors()
        if colors is self._last:
            return
        # Set before invoking: stylesheet updates can deliver PaletteChange.
        self._last = colors
        self.callback()

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange, QEvent.Type.ThemeChange):
            self.refresh()
        return False


def watch_theme(widget, callback):
    """Apply once, then refresh custom colors on live system palette changes."""
    return _ThemeBinding(widget, callback)


def chevron_path():
    from pathlib import Path
    name = "dark" if is_dark_theme(theme_colors()) else "light"
    return (Path(__file__).parent / "assets" / "ui" / f"chevron-{name}.svg").as_posix()


def _rgba(color: str, alpha: float) -> str:
    value = QColor(color)
    return f"rgba({value.red()}, {value.green()}, {value.blue()}, {max(0, min(255, round(alpha * 255)))})"


def _mix_color(foreground: str, background: str, weight: float) -> str:
    fg, bg = QColor(foreground), QColor(background)
    w = max(0.0, min(1.0, float(weight)))
    r = round(fg.red() * w + bg.red() * (1.0 - w))
    g = round(fg.green() * w + bg.green() * (1.0 - w))
    b = round(fg.blue() * w + bg.blue() * (1.0 - w))
    return f"#{r:02x}{g:02x}{b:02x}"


def slider_styles(scope: str = "", selectors=(".QSlider",), colors=None) -> str:
    """Shared QSS for standard horizontal QSliders matching AnimatedSettingSlider."""
    c = theme_colors() if colors is None else colors
    is_dark = is_dark_theme(c)
    raw = selectors.split(",") if isinstance(selectors, str) else selectors
    prefix = f"{scope.strip()} " if scope and scope.strip() else ""
    targets = [f"{prefix}{item.strip()}" for item in raw if item and item.strip()]
    if not targets:
        targets = [f"{prefix}.QSlider"]

    def sel(*suffixes: str) -> str:
        return ", ".join(f"{target}{suffix}" for target in targets for suffix in suffixes)

    rail = c["hover"] if is_dark else c["gap"]
    rail_disabled = _mix_color(rail, c["window"], 0.60 if is_dark else 0.65)
    fill_disabled = _mix_color(c["disabled"], c["window"], 0.55 if is_dark else 0.60)
    thumb_bg = c["text"] if is_dark else "#ffffff"
    thumb_hover_bg = "#ffffff"
    thumb_border = c["border"] if is_dark else c["track"]
    thumb_disabled_bg = c["raised"]
    thumb_disabled_border = _mix_color(c["disabled"], c["window"], 0.55)
    hover_bg = _rgba(c["accent"], 0.08 if is_dark else 0.06)
    focus_bg = _rgba(c["accent"], 0.12 if is_dark else 0.08)

    return f"""
        {sel("")} {{
            background: transparent;
            border: 2px solid transparent;
            border-radius: {CONTROL_RADIUS}px;
            padding: 2px 3px;
            min-height: 18px;
            outline: none;
        }}
        {sel(":hover")} {{
            background: {hover_bg};
        }}
        {sel(":focus")} {{
            border: 2px solid {c['accent']};
            background: {focus_bg};
        }}
        {sel(":disabled", ":disabled:hover", ":disabled:focus")} {{
            background: transparent;
            border-color: transparent;
        }}
        {sel("::groove:horizontal")} {{
            height: 4px;
            border: none;
            border-radius: 2px;
            background: {rail};
        }}
        {sel("::groove:horizontal:disabled")} {{
            background: {rail_disabled};
        }}
        {sel("::add-page:horizontal")} {{
            background: transparent;
            border: none;
        }}
        {sel("::sub-page:horizontal")} {{
            height: 4px;
            border: none;
            border-radius: 2px;
            background: {c['accent']};
        }}
        {sel("::sub-page:horizontal:disabled")} {{
            background: {fill_disabled};
        }}
        {sel("::handle:horizontal")} {{
            width: 14px;
            height: 14px;
            margin: -6px 0;
            border: 1px solid {thumb_border};
            border-radius: 8px;
            background: {thumb_bg};
        }}
        {sel("::handle:horizontal:hover")} {{
            width: 12px;
            height: 12px;
            margin: -6px 0;
            border: 2px solid {c['accent']};
            border-radius: 8px;
            background: {thumb_hover_bg};
        }}
        {sel("::handle:horizontal:pressed", "::handle:horizontal:focus")} {{
            width: 12px;
            height: 12px;
            margin: -6px 0;
            border: 2px solid {c['accent']};
            border-radius: 8px;
            background: {thumb_hover_bg};
        }}
        {sel("::handle:horizontal:disabled", "::handle:horizontal:disabled:hover", "::handle:horizontal:disabled:pressed")} {{
            width: 14px;
            height: 14px;
            margin: -6px 0;
            border: 1px solid {thumb_disabled_border};
            border-radius: 8px;
            background: {thumb_disabled_bg};
        }}
    """
