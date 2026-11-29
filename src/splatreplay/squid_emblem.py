from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QGuiApplication, QIcon, QIconEngine, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer

from .interface_colors import logo_paints
from .ui_theme import interface_color_choice

__all__ = ["draw_brand_mark", "brand_icon", "emblem_svg"]


@lru_cache(maxsize=32)
def emblem_svg(preset: str, custom: str, dark: bool) -> bytes:
    source = (Path(__file__).with_name("assets") / "squid-emblem.svg").read_text(encoding="utf-8")
    paints = logo_paints(preset, custom, dark)
    return re.sub(r"#[0-9A-Fa-f]{6}\b", lambda m: paints.get(m[0].upper(), m[0]), source).encode("utf-8")


@lru_cache(maxsize=32)
def _emblem(preset, custom, dark):
    return QSvgRenderer(QByteArray(emblem_svg(preset, custom, dark)))


def draw_brand_mark(painter: QPainter, rect: QRect | QRectF, *, dark: bool | None = None,
                    preset: str | None = None, custom: str | None = None) -> None:
    """Paint the full-color emblem directly at the target device resolution."""
    box = QRectF(rect)
    side = min(box.width(), box.height())
    if side <= 0:
        return
    target = QRectF(0, 0, side, side)
    target.moveCenter(box.center())
    if dark is None:
        app = QGuiApplication.instance()
        dark = isinstance(app, QGuiApplication) and app.palette().color(QPalette.ColorRole.Window).lightness() < 128
    painter.save()
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        active_preset, active_custom = interface_color_choice()
        _emblem(preset or active_preset, custom or active_custom, dark).render(painter, target)
    finally:
        painter.restore()


class _BrandIconEngine(QIconEngine):
    def __init__(self, dark, preset, custom) -> None:
        super().__init__()
        self._dark = dark
        self._preset, self._custom = preset, custom

    def key(self) -> str:
        return "SplaReplayBrandIconEngine"

    def clone(self) -> QIconEngine:
        return _BrandIconEngine(self._dark, self._preset, self._custom)

    def paint(self, painter: QPainter, rect: QRect, mode: QIcon.Mode, state: QIcon.State) -> None:
        del state
        painter.save()
        try:
            if mode == QIcon.Mode.Disabled:
                painter.setOpacity(painter.opacity() * 0.45)
            draw_brand_mark(painter, QRectF(rect), dark=self._dark, preset=self._preset, custom=self._custom)
        finally:
            painter.restore()

    def _render_pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State, scale: float) -> QPixmap:
        if size.width() <= 0 or size.height() <= 0:
            return QPixmap()
        dpr = max(1.0, min(4.0, float(scale)))
        pw = max(1, round(size.width() * dpr))
        ph = max(1, round(size.height() * dpr))
        pm = QPixmap(pw, ph)
        pm.fill(Qt.GlobalColor.transparent)
        pm.setDevicePixelRatio(dpr)
        painter = QPainter(pm)
        try:
            if mode == QIcon.Mode.Disabled:
                painter.setOpacity(0.45)
            draw_brand_mark(painter, QRectF(0.0, 0.0, pw / dpr, ph / dpr), dark=self._dark,
                            preset=self._preset, custom=self._custom)
        finally:
            painter.end()
        del state
        return pm

    def scaledPixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State, scale: float) -> QPixmap:
        return self._render_pixmap(size, mode, state, scale)

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:
        app = QGuiApplication.instance()
        dpr = float(app.devicePixelRatio()) if isinstance(app, QGuiApplication) else 1.0
        return self._render_pixmap(size, mode, state, dpr)


def brand_icon(*, dark: bool | None = None, preset: str | None = None, custom: str | None = None) -> QIcon:
    active_preset, active_custom = interface_color_choice()
    return QIcon(_BrandIconEngine(dark, preset or active_preset, custom or active_custom))
