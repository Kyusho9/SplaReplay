from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QSize, Qt, QTimer
from PySide6.QtGui import QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QBoxLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QWidget,
)


class MatchFooter(QWidget):
    """Adaptive footer pairing a highlight label with compact action buttons."""

    _HORIZONTAL_SPACING = 12
    _VERTICAL_SPACING = 8
    _ACTION_SPACING = 8
    _MIN_INLINE_HIGHLIGHT_WIDTH = 180
    _MAX_INLINE_HIGHLIGHT_PREF = 460
    _HYSTERESIS = 16

    def __init__(self, highlight: QLabel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.highlight = highlight
        self._is_stacked = False
        self._updating_layout = False

        self.highlight.setWordWrap(True)
        self.highlight.setSizePolicy(
            QSizePolicy.Policy.Maximum,
            QSizePolicy.Policy.Preferred,
        )

        self._actions_container = QWidget(self)
        self._actions_container.setSizePolicy(
            QSizePolicy.Policy.Fixed,
            QSizePolicy.Policy.Fixed,
        )
        self._actions_layout = QHBoxLayout(self._actions_container)
        self._actions_layout.setContentsMargins(0, 0, 0, 0)
        self._actions_layout.setSpacing(self._ACTION_SPACING)

        self.view_button = self._create_action_button("查看本局片段")
        self.analysis_button = self._create_action_button("对战分析室")
        self._actions_layout.addWidget(self.view_button)
        self._actions_layout.addWidget(self.analysis_button)

        self._layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(self._HORIZONTAL_SPACING)
        self._layout.addWidget(self.highlight, 1, Qt.AlignmentFlag.AlignLeft)
        self._layout.addWidget(
            self._actions_container,
            0,
            Qt.AlignmentFlag.AlignVCenter,
        )

        policy = QSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def _create_action_button(self, text: str) -> QPushButton:
        button = QPushButton(text, self._actions_container)
        button.setProperty("role", "subtleAction")
        button.setAutoDefault(False)
        button.setDefault(False)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setSizePolicy(
            QSizePolicy.Policy.Fixed,
            QSizePolicy.Policy.Fixed,
        )
        return button

    def _actions_size(self) -> QSize:
        hint = self._actions_container.sizeHint()
        min_hint = self._actions_container.minimumSizeHint()
        return QSize(
            max(hint.width(), min_hint.width()),
            max(hint.height(), min_hint.height()),
        )

    def _highlight_height_for_width(self, width: int) -> int:
        if self.highlight.isHidden():
            return 0
        available = max(1, width)
        height = (
            self.highlight.heightForWidth(available)
            if self.highlight.hasHeightForWidth()
            else -1
        )
        if height <= 0:
            height = self.highlight.sizeHint().height()
        return max(height, self.highlight.minimumSizeHint().height())

    def _inline_threshold(self) -> int:
        margins = self._layout.contentsMargins()
        margins_h = margins.left() + margins.right()
        actions_w = self._actions_size().width()
        natural_w = self.highlight.sizeHint().width()
        desired_hl_w = min(
            max(natural_w, self._MIN_INLINE_HIGHLIGHT_WIDTH),
            self._MAX_INLINE_HIGHLIGHT_PREF,
        )
        return margins_h + actions_w + self._HORIZONTAL_SPACING + desired_hl_w

    def _should_stack(self, width: int) -> bool:
        if self.highlight.isHidden() or width <= 0:
            return False
        threshold = self._inline_threshold()
        if self._is_stacked:
            return width < threshold + self._HYSTERESIS
        return width < threshold

    def _apply_direction(self, stacked: bool) -> None:
        self._is_stacked = stacked
        if stacked:
            self._layout.setDirection(QBoxLayout.Direction.TopToBottom)
            self._layout.setSpacing(self._VERTICAL_SPACING)
            self._layout.setStretch(0, 0)
            self._layout.setStretch(1, 0)
            self._layout.setAlignment(
                self._actions_container,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            )
        else:
            self._layout.setDirection(QBoxLayout.Direction.LeftToRight)
            self._layout.setSpacing(self._HORIZONTAL_SPACING)
            self._layout.setStretch(0, 1)
            self._layout.setStretch(1, 0)
            self._layout.setAlignment(
                self._actions_container,
                Qt.AlignmentFlag.AlignVCenter,
            )

    def _update_layout_direction(self, width: int) -> None:
        if self._updating_layout or width <= 0:
            return
        stacked = self._should_stack(width)
        required = self.heightForWidth(width)
        if self.minimumHeight() != required:
            self.setMinimumHeight(required)
        if stacked == self._is_stacked:
            return
        self._updating_layout = True
        try:
            self._apply_direction(stacked)
            self._layout.invalidate()
            self._layout.activate()
            self.updateGeometry()
        finally:
            self._updating_layout = False

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        margins = self._layout.contentsMargins()
        margins_h = margins.left() + margins.right()
        margins_v = margins.top() + margins.bottom()
        actions_sz = self._actions_size()

        if self.highlight.isHidden():
            return margins_v + actions_sz.height()

        if self._should_stack(width):
            hl_h = self._highlight_height_for_width(width - margins_h)
            return margins_v + hl_h + self._VERTICAL_SPACING + actions_sz.height()

        hl_w = width - margins_h - self._HORIZONTAL_SPACING - actions_sz.width()
        hl_h = self._highlight_height_for_width(hl_w)
        return margins_v + max(hl_h, actions_sz.height())

    def minimumSizeHint(self) -> QSize:
        return QSize(self._actions_size().width(), self.heightForWidth(self.width()))

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._update_layout_direction(self.width())

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._update_layout_direction(event.size().width())

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._update_layout_direction(self.width())
            self.updateGeometry()

    def event(self, event: QEvent) -> bool:
        handled = super().event(event)
        if event.type() == QEvent.Type.LayoutRequest and not self._updating_layout:
            if self.width() > 0:
                self._update_layout_direction(self.width())
        return handled


@dataclass(frozen=True)
class _ColumnSpec:
    min_width: int
    max_auto_width: int | None
    weight: float


_KNOWN_COLUMN_SPECS: dict[str, _ColumnSpec] = {
    "时间": _ColumnSpec(min_width=106, max_auto_width=136, weight=0.14),
    "事件": _ColumnSpec(min_width=112, max_auto_width=240, weight=0.24),
    "说明": _ColumnSpec(min_width=180, max_auto_width=None, weight=0.62),
    "类型": _ColumnSpec(min_width=84, max_auto_width=152, weight=0.16),
    "保存状态": _ColumnSpec(min_width=123, max_auto_width=144, weight=0.16),
    "已播出": _ColumnSpec(min_width=72, max_auto_width=116, weight=0.13),
    "文件": _ColumnSpec(min_width=160, max_auto_width=None, weight=0.55),
}


class OverviewTable(QTableWidget):
    """Compact overview table with viewport-scaled, freely draggable columns."""

    _MIN_SECTION_SIZE = 48
    _HEADER_HORIZONTAL_PADDING = 24

    def __init__(
        self,
        headers: Sequence[str],
        parent: QWidget | None = None,
    ) -> None:
        header_list = [str(label) for label in headers]
        super().__init__(0, len(header_list), parent)

        self._headers: list[str] = header_list
        self._specs: list[_ColumnSpec] = [_KNOWN_COLUMN_SPECS[name] for name in header_list]
        self._manual_widths: dict[int, int] = {}
        self._applying_auto_widths = False

        header = self.horizontalHeader()
        vheader = self.verticalHeader()

        self.setHorizontalHeaderLabels(self._headers)
        for column, name in enumerate(header_list):
            self.horizontalHeaderItem(column).setToolTip(f"{name} · 拖动表头右边缘调整列宽")
        header.setStretchLastSection(False)
        header.setCascadingSectionResizes(False)
        header.setMinimumSectionSize(self._MIN_SECTION_SIZE)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        vheader.setVisible(False)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setWordWrap("说明" in headers)
        self.setTextElideMode(Qt.TextElideMode.ElideRight if self.wordWrap() else Qt.TextElideMode.ElideMiddle)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setMinimumHeight(160)
        self._row_resize = QTimer(self, singleShot=True)
        self._row_resize.timeout.connect(self.resizeRowsToContents)
        self._sync_column_widths()
        header.sectionResized.connect(self._on_section_resized)

    def _on_section_resized(
        self,
        logical_index: int,
        old_size: int,
        new_size: int,
    ) -> None:
        if self.wordWrap() and self.rowCount():
            self._row_resize.start(60)
        if self._applying_auto_widths or new_size <= 0 or new_size == old_size:
            return
        if 0 <= logical_index < self.columnCount():
            self._manual_widths[logical_index] = new_size

    def _effective_min_width(self, column: int) -> int:
        spec_min = self._specs[column].min_width
        label = self._headers[column] if column < len(self._headers) else ""
        header_w = (
            self.horizontalHeader().fontMetrics().horizontalAdvance(label)
            + self._HEADER_HORIZONTAL_PADDING
        )
        return max(self._MIN_SECTION_SIZE, spec_min, header_w)

    def _compute_auto_widths(
        self,
        available_width: int,
        auto_cols: list[int],
    ) -> dict[int, int]:
        if not auto_cols:
            return {}

        mins = {col: self._effective_min_width(col) for col in auto_cols}
        maxs = {
            col: (
                max(self._specs[col].max_auto_width, mins[col])
                if self._specs[col].max_auto_width is not None
                else None
            )
            for col in auto_cols
        }

        total_min = sum(mins.values())
        if available_width <= total_min:
            return mins

        widths: dict[int, int] = {}
        remaining_cols = list(auto_cols)
        remaining_width = available_width

        while remaining_cols:
            pass_width = remaining_width
            total_weight = sum(
                self._specs[col].weight if self._specs[col].weight > 0 else 1.0
                for col in remaining_cols
            )
            locked = False
            for col in list(remaining_cols):
                weight = self._specs[col].weight if self._specs[col].weight > 0 else 1.0
                proposed = pass_width * (weight / total_weight)
                if proposed < mins[col]:
                    widths[col] = mins[col]
                    remaining_width -= mins[col]
                    remaining_cols.remove(col)
                    locked = True
                elif maxs[col] is not None and proposed > maxs[col]:
                    widths[col] = maxs[col]
                    remaining_width -= maxs[col]
                    remaining_cols.remove(col)
                    locked = True

            if not locked:
                allocated = 0
                for idx, col in enumerate(remaining_cols):
                    if idx == len(remaining_cols) - 1:
                        width = remaining_width - allocated
                    else:
                        weight = (
                            self._specs[col].weight
                            if self._specs[col].weight > 0
                            else 1.0
                        )
                        width = int(round(remaining_width * (weight / total_weight)))
                    width = max(mins[col], width)
                    if maxs[col] is not None:
                        width = min(maxs[col], width)
                    widths[col] = width
                    allocated += width
                break

        return widths

    def _sync_column_widths(self) -> None:
        col_count = self.columnCount()
        if self._applying_auto_widths or col_count == 0:
            return

        header = self.horizontalHeader()
        viewport_w = self.viewport().width()
        manual_cols = {
            col: width
            for col, width in self._manual_widths.items()
            if 0 <= col < col_count
        }
        auto_cols = [col for col in range(col_count) if col not in manual_cols]
        remaining_w = viewport_w - sum(manual_cols.values())
        auto_widths = self._compute_auto_widths(remaining_w, auto_cols)

        self._applying_auto_widths = True
        try:
            for col, width in manual_cols.items():
                if header.sectionSize(col) != width:
                    header.resizeSection(col, width)
            for col, width in auto_widths.items():
                if header.sectionSize(col) != width:
                    header.resizeSection(col, width)
        finally:
            self._applying_auto_widths = False

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._sync_column_widths()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._sync_column_widths()

    def viewportEvent(self, event: QEvent) -> bool:
        handled = super().viewportEvent(event)
        if event.type() == QEvent.Type.Resize and hasattr(self, "_specs"):
            self._sync_column_widths()
        return handled
