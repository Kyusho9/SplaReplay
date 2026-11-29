from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget
from .choice_controls import ChoiceComboBox

_MODES = (
    ("auto", "自动"),
    ("eco", "节能"),
    ("balanced", "均衡"),
    ("detail", "精细"),
    ("custom", "自定义"),
)
_MODE_HINTS = {
    "auto": "忙时降低取帧频率，负载持续回落后再提高。",
    "eco": "每秒检查 5 帧，交手时每秒最多保留 2 帧。适合同时推流时负载较高的设备。",
    "balanced": "每秒检查 8 帧，交手时每秒最多保留 5 帧。",
    "detail": "每秒检查 12 帧，交手时最多保留 12 帧。整局录像已对齐时，还可逐帧复核短暂出现的名牌。",
    "custom": "在本页「识别采样与内部路径」调整每秒截图次数。",
}


class SamplingControls(QWidget):
    modeChanged = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._recommendation = ""
        self.setAccessibleName("采样设置")

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        label = QLabel("识别频率", self)
        self._combo = ChoiceComboBox(self)
        self._combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._combo.setAccessibleName("采样模式")
        self._combo.setAccessibleDescription("选择实时采样与事件取证帧率档位")
        for key, text in _MODES:
            self._combo.addItem(text, key)
        label.setBuddy(self._combo)
        row.addWidget(label)
        row.addWidget(self._combo, 1)

        self.description = QLabel(self)
        self.description.setProperty("role", "hint")
        self.description.setWordWrap(True)
        self.description.setAccessibleName("采样模式说明")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(row)
        layout.addWidget(self.description)

        self._combo.currentIndexChanged.connect(self._on_index_changed)
        self._refresh_hint()

    def mode(self) -> str:
        return str(self._combo.currentData() or "auto")

    def set_mode(self, mode: str) -> None:
        idx = self._combo.findData(mode)
        if idx >= 0:
            with QSignalBlocker(self._combo):
                self._combo.setCurrentIndex(idx)
            self._refresh_hint()

    def set_recommendation(self, display_text: str | None) -> None:
        self._recommendation = (display_text or "").strip()
        self._refresh_hint()

    def _on_index_changed(self, _index: int) -> None:
        self._refresh_hint()
        self.modeChanged.emit(self.mode())

    def _refresh_hint(self) -> None:
        text = _MODE_HINTS[self.mode()]
        if self._recommendation:
            text = f"{self._recommendation}\n{text}"
        self.description.setText(text)
