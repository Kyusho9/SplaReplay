"""Persistent match controls shared by the library and the analysis room."""
from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QSizePolicy, QStackedWidget, QWidget

from .choice_controls import ChoiceComboBox
from .review_transition import ReviewTransition
from .room_chrome import _prefers_reduced_motion
from .ui_theme import CONTROL_GAP, SECTION_GAP, theme_colors, watch_theme

PAGE_TITLES: tuple[str, str, str] = ("运行概览", "回放资料库", "对战分析室")


class WorkspaceHeading(QWidget):
    matchChosen = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("workspaceHeading")
        self.setAccessibleName("对战选择栏")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._page = 0
        self._match_pairs: list[tuple[str, str]] = []

        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(SECTION_GAP, 2, SECTION_GAP, 2)
        self._row.setSpacing(CONTROL_GAP)
        self._picker = QHBoxLayout()
        self._picker.setSpacing(CONTROL_GAP)
        self._row.addLayout(self._picker, 1)
        self._selector_label = QLabel("选择对战", self)
        self._selector_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._picker.addWidget(self._selector_label)
        self.selector = ChoiceComboBox(self)
        self.selector.setObjectName("workspaceMatchSelector")
        self.selector.setAccessibleName("选择对战回放")
        self.selector.setPlaceholderText("暂无可选对局")
        self.selector.setFixedHeight(36)
        self.selector.setMinimumWidth(1)
        self.selector.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.selector.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.selector.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.selector.activated.connect(self._on_selector_activated)
        self._selector_label.setBuddy(self.selector)
        self._picker.addWidget(self.selector)
        self._picker.addStretch(1)

        self._actions = QStackedWidget(self)
        self._actions.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._row.addWidget(self._actions)
        self._page_actions: dict[int, QWidget] = {}
        self._action_fade = ReviewTransition(self._actions)
        self._theme = watch_theme(self, self.refresh_theme)

    def add_page_action(self, page: int, button: QWidget) -> None:
        self._actions.addWidget(button)
        self._page_actions[page] = button
        # Both destinations occupy the same rectangle, including the shorter caption.
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def add_refresh(self, button: QWidget) -> None:
        self._picker.insertWidget(2, button)
        self.refresh_theme()

    def set_page(self, index: int) -> None:
        if index == self._page:
            self.setVisible(index in (1, 2))
            return
        changing_rooms = self._page in (1, 2) and index in (1, 2) and self.isVisible()
        self.selector.hidePopup()
        self._page = index
        self.setVisible(index in (1, 2))
        if index not in (1, 2):
            self._action_fade.cancel()
            return
        button = self._page_actions.get(index)
        animated = changing_rooms and not _prefers_reduced_motion()
        if button is not None:
            previous = self._actions.currentWidget()
            transfer_focus = previous is not None and previous.hasFocus()
            if animated:
                self._action_fade.crossfade_to(lambda: self._actions.setCurrentWidget(button))
            else:
                self._action_fade.cancel()
                self._actions.setCurrentWidget(button)
            if transfer_focus:
                target = button if button.isEnabled() else self.selector
                target.setFocus(Qt.FocusReason.OtherFocusReason)

    def set_matches(self, items: Sequence[tuple[str, str]], mid: str, enabled: bool) -> None:
        pairs = [(str(match_id), str(label)) for match_id, label in items]
        with QSignalBlocker(self.selector):
            if pairs != self._match_pairs:
                self.selector.clear()
                for match_id, label in pairs:
                    self.selector.addItem(label, match_id)
                self._match_pairs = pairs
            self.selector.setCurrentIndex(self.selector.findData(mid) if mid else -1)
            self.selector.setToolTip(self.selector.currentText())
            self.selector.setEnabled(enabled)

    def _on_selector_activated(self, index: int) -> None:
        self.selector.setToolTip(self.selector.currentText())
        match_id = self.selector.itemData(index)
        if isinstance(match_id, str) and match_id:
            self.matchChosen.emit(match_id)

    def refresh_theme(self) -> None:
        colors = theme_colors()
        palette = self._selector_label.palette()
        palette.setColor(QPalette.ColorRole.WindowText, QColor(colors["muted"]))
        self._selector_label.setPalette(palette)
        self.selector.update()
