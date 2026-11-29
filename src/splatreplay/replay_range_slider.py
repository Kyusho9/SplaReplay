"""Playback slider with optional I/O marks; middle clicks never seek the video."""
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSlider, QStyle, QStyleOptionSlider


class ReplayRangeSlider(QSlider):
    middle_clicked = Signal(int, str)

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.in_ms = None
        self.out_ms = None
        self.setMinimumHeight(46)
        self.setToolTip("拖动：定位播放。中键：先设入点 I，再设出点 O；中键点标记可清除该边界。")

    def set_selection(self, in_ms, out_ms):
        self.in_ms, self.out_ms = in_ms, out_ms
        self.update()

    def _geometry(self):
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        groove = self.style().subControlRect(QStyle.ComplexControl.CC_Slider, option,
                                             QStyle.SubControl.SC_SliderGroove, self)
        handle = self.style().subControlRect(QStyle.ComplexControl.CC_Slider, option,
                                             QStyle.SubControl.SC_SliderHandle, self)
        start = groove.left() + handle.width() / 2
        length = max(1, groove.width() - handle.width())
        return option, start, length, groove.center().y()

    def position_for_value(self, value):
        option, start, length, _ = self._geometry()
        offset = QStyle.sliderPositionFromValue(self.minimum(), self.maximum(), int(value),
                                                round(length), option.upsideDown)
        return start + offset

    def value_for_position(self, x):
        option, start, length, _ = self._geometry()
        return QStyle.sliderValueFromPosition(self.minimum(), self.maximum(),
                                              max(0, min(round(x - start), round(length))),
                                              round(length), option.upsideDown)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            if self.isEnabled() and self.maximum() > self.minimum():
                self.setFocus(Qt.FocusReason.MouseFocusReason)
                x = event.position().x()
                nearest = sorted((abs(x - self.position_for_value(value)), name)
                                 for name, value in (("in", self.in_ms), ("out", self.out_ms))
                                 if value is not None)
                hit = nearest[0][1] if nearest and nearest[0][0] <= 10 else ""
                self.middle_clicked.emit(self.value_for_position(x), hit)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.maximum() <= self.minimum() or self.in_ms is None and self.out_ms is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        _, _, _, y = self._geometry()
        start = self.position_for_value(self.in_ms if self.in_ms is not None else self.minimum())
        end = self.position_for_value(self.out_ms if self.out_ms is not None else self.maximum())
        painter.fillRect(QRectF(min(start, end), y - 3, abs(end - start), 6), QColor(214, 250, 76, 145))
        for name, value, color in (("I", self.in_ms, "#d6fa4c"), ("O", self.out_ms, "#ffad70")):
            if value is None:
                continue
            x = self.position_for_value(value)
            painter.setPen(QPen(QColor(color), 2))
            painter.drawLine(QPointF(x, y - 8), QPointF(x, y + 8))
            painter.setBrush(QColor(color))
            painter.drawPolygon(QPolygonF([QPointF(x - 4, y - 10), QPointF(x + 4, y - 10),
                                           QPointF(x, y - 5)]))
            painter.drawText(QRectF(x - 8, y + 7, 16, 15), Qt.AlignmentFlag.AlignCenter, name)
