"""One explicit range choice shared by local exports and OBS projection.

The timeline supplies file-relative bounds. This UI performs no media I/O and
never infers a full recording from disconnected highlight files.
"""
from __future__ import annotations

from dataclasses import dataclass
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont

from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QGroupBox, QHBoxLayout, QLabel, QPushButton, QRadioButton, QVBoxLayout,
)

from .replay_library import ReplayEntry
from .ui_surfaces import CARD_PADDING, RangeArrow, install_dialog_style, repolish

from .ui_theme import CONTROL_GAP


def _time(milliseconds: int) -> str:
    seconds, millis = divmod(max(0, int(milliseconds)), 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return (f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}" if hours else
            f"{minutes:02d}:{seconds:02d}.{millis:03d}")


@dataclass(frozen=True)
class ScopeChoice:
    key: str
    label: str
    entry: ReplayEntry | None
    start_ms: int = 0
    end_ms: int = 0
    enabled: bool = True
    reason: str = ""

    @property
    def duration_ms(self) -> int:
        return max(0, self.end_ms - self.start_ms)

    @property
    def unavailable_reason(self) -> str:
        if not self.enabled:
            return self.reason or "此范围暂不可用"
        if self.entry is None or not self.entry.available:
            return self.reason or "没有可读取的录像"
        if (type(self.start_ms) is not int or type(self.end_ms) is not int
                or not 0 <= self.start_ms < self.end_ms <= self.entry.duration_ms):
            return self.reason or "该范围没有被同一个录像文件完整覆盖"
        return ""

    @property
    def selectable(self) -> bool:
        return not self.unavailable_reason


class ExportScopeDialog(QDialog):
    """`selected_choice` is the checked, still-usable item.

For `cast`, accepting this dialog is the user's final projection confirmation.
Callers must still reject a stale timeline/controller context after exec().
"""

    def __init__(self, choices, kind="gif", parent=None, selected_key=None):
        super().__init__(parent)
        if kind not in {"gif", "video", "cast"}:
            raise ValueError("范围操作类型无效")
        self.choices = tuple(choices)
        self.kind = kind
        self.buttons = {}
        self.cards = []
        self.group = QButtonGroup(self)
        title = {"gif": "转换为 GIF", "video": "压缩视频", "cast": "投放到 OBS"}[kind]
        self.setWindowTitle(title + " · 选择范围")
        self.setMinimumWidth(440)
        self.resize(620, 420)
        layout = QVBoxLayout(self)
        header = QVBoxLayout()
        header.setSpacing(CONTROL_GAP)
        heading = QLabel("选择这次使用的画面范围")
        heading.setWordWrap(True)
        heading.setMinimumWidth(0)
        heading.setProperty("role", "heading")
        header.addWidget(heading)
        self.explanation = QLabel(
            "确认后会改变 OBS 的直播／录制输出。下一局登场会返回实时游戏；"
            "手动回放总时限仍然生效。" if kind == "cast" else
            "选定后可继续调整转换设置，结果会另存为新文件。")
        self.explanation.setWordWrap(True)
        self.explanation.setMinimumWidth(0)
        self.explanation.setProperty("role", "callout" if kind == "cast" else "hint")
        header.addWidget(self.explanation)
        layout.addLayout(header)
        cards_layout = QVBoxLayout()
        cards_layout.setSpacing(CONTROL_GAP)
        for index, choice in enumerate(self.choices):
            card = _ChoiceCard()
            box = QVBoxLayout(card)
            button = QRadioButton(choice.label)
            font = button.font()
            font.setWeight(QFont.Weight.DemiBold)
            button.setFont(font)
            button.setEnabled(choice.selectable)
            self.group.addButton(button, index)
            self.buttons[choice.key] = button
            card.choice_button = button
            card.setProperty("choiceCard", True)
            card.setProperty("unavailable", not choice.selectable)
            card.setCursor(Qt.CursorShape.PointingHandCursor if choice.selectable else Qt.CursorShape.ArrowCursor)
            self.cards.append(card)
            box.addWidget(button)
            if choice.selectable:
                start_text, end_text = _time(choice.start_ms), _time(choice.end_ms)
                duration_text = f"{choice.duration_ms / 1000:.2f} 秒"
                button.setAccessibleDescription(
                    f"{choice.entry.title}，{start_text} 至 {end_text}，共 {duration_text}"
                )
                title_label = QLabel(choice.entry.title)
                title_label.setWordWrap(True)
                title_label.setMinimumWidth(0)
                title_label.setContentsMargins(33, 0, 0, 0)
                title_label.setProperty("role", "hint")
                box.addWidget(title_label)
                range_row = QHBoxLayout()
                range_row.setContentsMargins(33, 0, 0, 0)
                range_row.setSpacing(6)
                start_label = QLabel(start_text)
                start_label.setProperty("role", "hint")
                range_row.addWidget(start_label)
                range_row.addWidget(RangeArrow(card))
                end_label = QLabel(end_text)
                end_label.setProperty("role", "hint")
                range_row.addWidget(end_label)
                duration_label = QLabel(f"·  {duration_text}")
                duration_label.setProperty("role", "hint")
                range_row.addWidget(duration_label)
                range_row.addStretch(1)
                box.addLayout(range_row)
            else:
                button.setAccessibleDescription(choice.unavailable_reason)
                label = QLabel(choice.unavailable_reason)
                label.setWordWrap(True)
                label.setMinimumWidth(0)
                label.setContentsMargins(33, 0, 0, 0)
                label.setProperty("role", "warning")
                box.addWidget(label)
            cards_layout.addWidget(card)
        layout.addLayout(cards_layout)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setMinimumWidth(0)
        self.status.setProperty("role", "warning")
        layout.addWidget(self.status)
        layout.addStretch()
        actions = QHBoxLayout()
        actions.setSpacing(CONTROL_GAP)
        self.confirm_button = QPushButton()
        self.confirm_button.setDefault(True)
        self.confirm_button.setText("确认投放到 OBS" if kind == "cast" else
                                    "下一步：GIF 设置" if kind == "gif" else "下一步：压缩设置")
        cancel = QPushButton("取消")
        cancel.setAutoDefault(False)
        self.confirm_button.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)
        actions.addStretch()
        actions.addWidget(cancel)
        actions.addWidget(self.confirm_button)
        self.group.idToggled.connect(lambda *_args: self._update_choice())
        layout.addLayout(actions)
        preferred = next((index for index, choice in enumerate(self.choices)
                          if choice.key == selected_key and choice.selectable), None)
        if preferred is None:
            preferred = next((index for index, choice in enumerate(self.choices) if choice.selectable), None)
        if preferred is not None:
            self.group.button(preferred).setChecked(True)
        install_dialog_style(self, primary=(self.confirm_button,))
        for card in self.cards:
            card.layout().setContentsMargins(CARD_PADDING[0], 14, CARD_PADDING[2], 14)
            card.layout().setSpacing(6)
        self._update_choice()

    @property
    def selected_choice(self) -> ScopeChoice | None:
        index = self.group.checkedId()
        if 0 <= index < len(self.choices):
            choice = self.choices[index]
            return choice if choice.selectable else None
        return None

    def _update_choice(self):
        choice = self.selected_choice
        self.confirm_button.setEnabled(choice is not None)
        message = ("所选范围超过 30 秒；下一步请缩短 GIF 的开始／结束范围。"
                   if choice and self.kind == "gif" and choice.duration_ms > 30000 else
                   "当前没有可用的录像范围，请返回回放资料库重新选择。" if choice is None else "")
        self.status.setText(message)
        self.status.setVisible(bool(message))
        for card in self.cards:
            card.setProperty("selected", card.choice_button.isChecked())
            repolish(card)

    def accept(self):
        if self.selected_choice is None:
            self._update_choice()
            self.status.setText("该录像范围已不可用，请重新选择。")
            self.status.setVisible(True)
            return
        super().accept()


class _ChoiceCard(QGroupBox):
    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.choice_button.isEnabled():
            self.choice_button.setFocus(Qt.FocusReason.MouseFocusReason)
            self.choice_button.setChecked(True)
            event.accept()
            return
        super().mouseReleaseEvent(event)


def choose_scope(choices, kind="gif", parent=None, selected_key=None) -> ScopeChoice | None:
    if kind not in {"gif", "video", "cast"}:
        raise ValueError("范围操作类型无效")
    choices = tuple(choices)
    unique = {}
    for choice in choices:
        if choice.selectable:
            identity = (str(choice.entry.path), choice.start_ms, choice.end_ms)
            if identity not in unique or choice.key == selected_key:
                unique[identity] = choice
    if len(unique) == 1:
        return next(iter(unique.values()))
    if not unique:
        return None
    dialog = ExportScopeDialog(choices, kind, parent, selected_key)
    return dialog.selected_choice if dialog.exec() == QDialog.DialogCode.Accepted else None
