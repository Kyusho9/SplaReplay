"""Small antialiased vector disclosure chevron with smooth rotation and reversal."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QSignalBlocker, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QApplication, QWidget

from .ui_theme import theme_colors, watch_theme


def disclosure_spacer_icon(width: int = 18, height: int = 16) -> QIcon:
    """Transparent icon reserving left chevron space on native disclosure buttons."""
    pixmap = QPixmap(max(1, width), max(1, height))
    pixmap.fill(Qt.GlobalColor.transparent)
    return QIcon(pixmap)


class DisclosureIndicator(QWidget):
    """Mouse-transparent vector chevron rotating from right (0 deg) to down (90 deg)."""

    def __init__(
        self,
        expanded: bool = False,
        *,
        size: int = 16,
        duration_ms: int = 150,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._expanded = bool(expanded)
        self._progress = 1.0 if self._expanded else 0.0
        self._target = self._progress
        self._duration_ms = max(40, int(duration_ms))
        self._highlighted = False

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedSize(size, size)

        self._animation = QVariantAnimation(self)
        self._animation.setDuration(self._duration_ms)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.valueChanged.connect(self._on_frame)

        self._theme = watch_theme(self, self.update) if QApplication.instance() is not None else None

    @property
    def expanded(self) -> bool:
        return self._expanded

    @property
    def progress(self) -> float:
        return self._progress

    @property
    def angle(self) -> float:
        return 90.0 * self._progress

    def set_highlighted(self, active: bool):
        active = bool(active)
        if self._highlighted != active:
            self._highlighted = active
            self.update()

    def _on_frame(self, value):
        self._progress = max(0.0, min(1.0, float(value)))
        self.update()

    def set_expanded(self, expanded: bool, *, animate: bool = True):
        expanded = bool(expanded)
        target = 1.0 if expanded else 0.0
        self._expanded = expanded
        if not animate or not self.isVisible():
            with QSignalBlocker(self._animation):
                if self._animation.state() == QVariantAnimation.State.Running:
                    self._animation.stop()
                self._animation.setCurrentTime(0)
            self._target = target
            self._progress = target
            self.update()
            return
        if self._animation.state() == QVariantAnimation.State.Running and self._target == target:
            return
        start = self._progress
        if abs(start - target) < 1e-4:
            with QSignalBlocker(self._animation):
                if self._animation.state() == QVariantAnimation.State.Running:
                    self._animation.stop()
                self._animation.setCurrentTime(0)
            self._target = target
            self._progress = target
            self.update()
            return
        duration = max(45, round(self._duration_ms * abs(target - start)))
        self._target = target
        with QSignalBlocker(self._animation):
            self._animation.stop()
            self._animation.setCurrentTime(0)
            self._animation.setDuration(duration)
            self._animation.setStartValue(start)
            self._animation.setEndValue(target)
        self._progress = start
        self._animation.start()
        self.update()

    def changeEvent(self, event: QEvent):
        super().changeEvent(event)
        if event.type() in (
            QEvent.Type.PaletteChange,
            QEvent.Type.ApplicationPaletteChange,
            QEvent.Type.ThemeChange,
            QEvent.Type.EnabledChange,
        ):
            self.update()

    def paintEvent(self, event):
        c = theme_colors()
        if not self.isEnabled():
            color = QColor(c["disabled"])
        elif self._highlighted:
            color = QColor(c["text"])
        else:
            color = QColor(c["muted"])

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        s = min(self.width(), self.height()) / 16.0
        painter.translate(self.width() / 2.0, self.height() / 2.0)
        painter.rotate(90.0 * self._progress)
        stroke = min(1.85, max(1.55, 1.72 * s))
        pen = QPen(
            color,
            stroke,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        half_h = 3.6 * s
        half_w = 1.8 * s
        painter.drawPolyline(QPolygonF([
            QPointF(-half_w, -half_h),
            QPointF(half_w, 0.0),
            QPointF(-half_w, half_h),
        ]))
        painter.end()
