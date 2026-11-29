"""Small, native-painted navigation controls for the tutorial carousel."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QSizePolicy, QWidget

from .ui_theme import theme_colors, watch_theme


class CarouselArrow(QAbstractButton):
    """A flat, circular chevron; the parent decides when to show it."""

    def __init__(self, direction, parent=None):
        super().__init__(parent)
        if direction not in (-1, 1):
            raise ValueError("direction must be -1 or 1")
        self.direction = direction
        title = "上一个操作" if direction < 0 else "下一个操作"
        self.setToolTip(title)
        self.setAccessibleName(title)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(40, 40)
        self._theme_binding = watch_theme(self, self.update)

    def sizeHint(self):
        return QSize(40, 40)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        body = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        colors = theme_colors()
        background = QColor(colors["hover"] if self.isDown() else colors["raised"] if self.underMouse() else colors["surface"])
        background.setAlpha(246 if self.underMouse() or self.isDown() else 224)
        border = QColor(colors["accent"] if self.hasFocus() else colors["border"])
        painter.setPen(QPen(border, 2 if self.hasFocus() else 1))
        painter.setBrush(background)
        painter.drawEllipse(body)
        center = body.center()
        if self.isDown():
            center += QPointF(0, 1)
        path = QPainterPath()
        path.moveTo(center.x()-self.direction*3, center.y()-6)
        path.lineTo(center.x()+self.direction*3, center.y())
        path.lineTo(center.x()-self.direction*3, center.y()+6)
        foreground = QColor(colors["text"] if self.isEnabled() else colors["disabled"])
        painter.setPen(QPen(foreground, 2.1, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.end()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            event.accept()
        else:
            super().keyPressEvent(event)


class CarouselDots(QWidget):
    """Centred page indicators with 24px hit areas and keyboard navigation.

    ``activated`` requests a page; the carousel owns selection and calls
    ``set_current`` when that page becomes active.
    """

    activated = Signal(int)
    _cell = 24

    def __init__(self, parent=None):
        super().__init__(parent)
        self._count = 0
        self._current = 0
        self._hover = None
        self._pressed = None
        self.setFixedHeight(28)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("跳到这一步继续观看；也可用左右方向键选择")
        self.setAccessibleName("教学动画操作节点")
        self._theme_binding = watch_theme(self, self.update)

    def sizeHint(self):
        return QSize(max(24, self._count*self._cell), 28)

    def set_count(self, count):
        self._count = max(0, int(count))
        self._current = min(self._current, max(0, self._count-1))
        self._hover = self._pressed = None
        self._describe()
        self.updateGeometry()
        self.update()

    def set_current(self, index):
        self._current = max(0, min(int(index), max(0, self._count-1)))
        self._describe()
        self.update()

    def _describe(self):
        self.setAccessibleDescription(
            f"第 {self._current+1} 个操作，共 {self._count} 个。左右方向键切换，Home 到开头，End 到最后一个。"
            if self._count else "无需操作示范。")

    def _center(self, index):
        left = (self.width()-self._count*self._cell)/2
        return QPointF(left+(index+.5)*self._cell, self.height()/2)

    def _hit(self, point):
        for index in range(self._count):
            center = self._center(index)
            if QRectF(center.x()-12, center.y()-12, 24, 24).contains(point):
                return index
        return None

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = theme_colors()
        for index in range(self._count):
            center = self._center(index)
            selected = index == self._current
            width = 18 if selected else 6
            shape = QRectF(center.x()-width/2, center.y()-3, width, 6)
            color = colors["accent"] if selected else colors["text"] if index == self._hover else colors["disabled"]
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(shape, 3, 3)
            if selected and self.hasFocus():
                painter.setPen(QPen(QColor(colors["accent"]), 1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(shape.adjusted(-3, -4, 3, 4), 7, 7)
        painter.end()

    def mouseMoveEvent(self, event):
        hover = self._hit(event.position())
        if hover != self._hover:
            self._hover = hover
            self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = self._hit(event.position())
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            index = self._hit(event.position())
            if index is not None and index == self._pressed:
                self.activated.emit(index)
            self._pressed = None
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        self._hover = None
        self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event):
        if not self._count:
            super().keyPressEvent(event)
            return
        target = {
            Qt.Key.Key_Left: (self._current-1) % self._count,
            Qt.Key.Key_Right: (self._current+1) % self._count,
            Qt.Key.Key_Home: 0,
            Qt.Key.Key_End: self._count-1,
        }.get(event.key())
        if target is None:
            super().keyPressEvent(event)
        else:
            self.activated.emit(target)
            event.accept()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()
