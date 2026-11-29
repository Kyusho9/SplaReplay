"""Settings controls require an intentional click before accepting the wheel."""
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QDoubleSpinBox, QSpinBox


class _ClickWheel:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._wheel_armed = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.lineEdit().installEventFilter(self)

    def eventFilter(self, watched, event):
        if watched is self.lineEdit():
            if event.type() == QEvent.Type.MouseButtonPress:
                self._wheel_armed = True
            elif event.type() == QEvent.Type.FocusOut:
                self._wheel_armed = False
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event):
        self._wheel_armed = True
        super().mousePressEvent(event)

    def focusInEvent(self, event):
        if event.reason() in {Qt.FocusReason.MouseFocusReason, Qt.FocusReason.TabFocusReason,
                              Qt.FocusReason.BacktabFocusReason}:
            self._wheel_armed = True
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self._wheel_armed = False
        super().focusOutEvent(event)

    def wheelEvent(self, event):
        if not self._wheel_armed or not (self.hasFocus() or self.lineEdit().hasFocus()):
            # Propagate to the settings scroll area instead of changing a value.
            event.ignore()
            return
        super().wheelEvent(event)


class ClickSpinBox(_ClickWheel, QSpinBox):
    pass


class ClickDoubleSpinBox(_ClickWheel, QDoubleSpinBox):
    def textFromValue(self, value):
        text = super().textFromValue(value)
        decimal = self.locale().decimalPoint()
        return text.rstrip("0").rstrip(decimal) if decimal in text else text
