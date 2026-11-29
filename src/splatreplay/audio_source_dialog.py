"""Choose existing OBS audio inputs without silently repairing stale names."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout

from .audio_sources import live_audio_error
from .ui_surfaces import install_dialog_style

from .ui_theme import CONTROL_GAP


class AudioSourceDialog(QDialog):
    def __init__(self, selected, inputs, media_input, overlay_input, parent=None):
        super().__init__(parent)
        self.setWindowTitle("选择游戏声音源")
        self.setMinimumSize(400, 300)
        self.resize(530, 370)
        layout = QVBoxLayout(self)
        header = QVBoxLayout()
        header.setSpacing(CONTROL_GAP)
        title = QLabel("选择游戏音源")
        title.setWordWrap(True)
        title.setMinimumWidth(0)
        title.setProperty("role", "heading")
        header.addWidget(title)
        label = QLabel("勾选 OBS 混音器中随游戏发声的源。采集卡可能自带声音，也可能使用单独的音频输入；不要选择麦克风。")
        label.setWordWrap(True)
        label.setMinimumWidth(0)
        label.setProperty("role", "hint")
        header.addWidget(label)
        layout.addLayout(header)
        self.warning = QLabel(live_audio_error(selected, media_input, inputs))
        self.warning.setWordWrap(True)
        self.warning.setMinimumWidth(0)
        self.warning.setProperty("role", "warningBox")
        self.warning.setVisible(bool(self.warning.text()))
        layout.addWidget(self.warning)
        self.choices = QListWidget()
        self.choices.setAccessibleName("OBS 游戏音源列表")
        self.choices.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.choices.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        available = {row.get("inputName", "") for row in inputs}
        for name in dict.fromkeys([*selected, *(row.get("inputName", "") for row in inputs)]):
            if not name:
                continue
            excluded = name in {media_input, overlay_input} or name.startswith("SplaReplay ")
            if excluded and name not in selected:
                continue
            invalid = name not in available or excluded
            title = ("已缺失 · " if name not in available else "不可选择 · " if excluded else "") + name
            item = QListWidgetItem(title, self.choices)
            item.setData(Qt.ItemDataRole.UserRole, name)
            if invalid:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                item.setToolTip("请从下面当前存在的游戏音源重新选择；应用选择后会移除此旧名称。")
            else:
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if name in selected else Qt.CheckState.Unchecked)
                item.setToolTip(title)
        self.choices.setMinimumHeight(108)
        layout.addWidget(self.choices, 1)
        self.count_label = QLabel()
        self.count_label.setProperty("role", "hint")
        self.choices.itemChanged.connect(self._update_count)
        self._update_count()
        buttons = QHBoxLayout()
        buttons.setSpacing(CONTROL_GAP)
        cancel, apply = QPushButton("取消"), QPushButton("使用所选音源")
        cancel.setAutoDefault(False)
        apply.setDefault(True)
        cancel.clicked.connect(self.reject)
        apply.clicked.connect(self.accept)
        buttons.addWidget(self.count_label)
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(apply)
        layout.addLayout(buttons)
        install_dialog_style(self, primary=(apply,))

    def _update_count(self, *_args):
        if self.choices.count() == 0:
            self.count_label.setText("当前没有可选的 OBS 音源")
        else:
            self.count_label.setText(f"已选 {len(self.selected_names())} 个")

    def selected_names(self):
        return [self.choices.item(index).data(Qt.ItemDataRole.UserRole)
                for index in range(self.choices.count())
                if self.choices.item(index).flags() & Qt.ItemFlag.ItemIsEnabled
                and self.choices.item(index).checkState() == Qt.CheckState.Checked]
