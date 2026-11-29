"""Standalone window for reviewing registered recordings and choosing which ones to remove.

Presentation only: rows come from the host's registry, filtering is delegated to
``filter_managed_recordings`` and every destructive step (asynchronous scanning, in-use
protection, the last confirmation and the deletion itself) stays with the host.
Nothing here writes to disk or talks to OBS.
"""
from datetime import date, datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QDate, QEvent, QItemSelectionModel, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QDateEdit, QDialog, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QLabel, QProgressBar, QPushButton, QRadioButton, QStyledItemDelegate,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .platform_labels import TRASH
from .choice_controls import ChoiceComboBox
from .storage_management import filter_managed_recordings, format_size
from .ui_surfaces import CALLOUT_PADDING, CARD_PADDING, KeyboardFocusTracker, checkmark_path, surface_tokens
from .ui_theme import (
    CARD_RADIUS, CONTROL_GAP, CONTROL_RADIUS, INNER_RADIUS, SECTION_GAP,
    chevron_path, theme_colors, watch_theme,
)


CATEGORY_LABELS = {"full": "整局录像", "clip": "回放短片"}
_RANGES = (
    ("全部时间", None),
    ("今天", 1),
    ("最近 7 天", 7),
    ("最近 30 天", 30),
    ("最近 90 天", 90),
    ("自定义起止日期…", "custom"),
)
_COLUMNS = ("", "文件", "类型", "保存时间", "大小")
_ID_ROLE = Qt.ItemDataRole.UserRole
_SORT_ROLE = Qt.ItemDataRole.UserRole + 1
_CHECK_ROLE = Qt.ItemDataRole.UserRole + 2
_AUTO_ROLE = Qt.ItemDataRole.UserRole + 3


def _field(row, name, default=None):
    if isinstance(row, dict):
        return row.get(name, default)
    return getattr(row, name, default)


def _size_of(row):
    try:
        return max(0, int(_field(row, "size_bytes") or 0))
    except (TypeError, ValueError):
        return 0


def _saved_at(row):
    try:
        return float(_field(row, "saved_at") or 0)
    except (TypeError, ValueError):
        return 0.0


def _format_time(stamp):
    if stamp <= 0:
        return "—"
    try:
        return datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return "—"


def _mix(a, b, t):
    ca, cb = QColor(a), QColor(b)
    return QColor(
        round(ca.red() + (cb.red() - ca.red()) * t),
        round(ca.green() + (cb.green() - ca.green()) * t),
        round(ca.blue() + (cb.blue() - ca.blue()) * t),
    ).name()


def _native(sequence):
    return QKeySequence(sequence).toString(QKeySequence.SequenceFormat.NativeText)


class _Item(QTableWidgetItem):
    """Table cell that sorts by a typed key (time, bytes) rather than its display text."""

    def __init__(self, text, key):
        super().__init__(text)
        self.setData(_SORT_ROLE, key)

    def __lt__(self, other):
        a, b = self.data(_SORT_ROLE), other.data(_SORT_ROLE)
        if a is not None and b is not None:
            try:
                return a < b
            except TypeError:
                pass
        return super().__lt__(other)


class _CheckDelegate(QStyledItemDelegate):
    """Theme-drawn tick box so the pick state stays legible in light and dark palettes."""

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        c = theme_colors()
        on = bool(index.data(_CHECK_ROLE))
        auto = bool(index.data(_AUTO_ROLE))
        box = 16.0
        centre = QRectF(option.rect).center()
        r = QRectF(centre.x() - box / 2, centre.y() - box / 2, box, box)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if on:
            t = surface_tokens(c)
            fill = QColor(_mix(c["accent_fill"], c["surface"], 0.32) if auto else c["accent_fill"])
            border = QColor(t["accent_border"] if auto else c["accent"])
            painter.setPen(QPen(border, 1.0))
            painter.setBrush(fill)
            painter.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 4.5, 4.5)
            pen = QPen(QColor(c["on_accent"]), 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                       Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            tick = QPainterPath()
            tick.moveTo(r.left() + box * 0.27, r.top() + box * 0.53)
            tick.lineTo(r.left() + box * 0.44, r.top() + box * 0.70)
            tick.lineTo(r.left() + box * 0.74, r.top() + box * 0.34)
            painter.drawPath(tick)
        else:
            painter.setPen(QPen(QColor(c["muted"]), 1.3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(r.adjusted(0.65, 0.65, -0.65, -0.65), 4.5, 4.5)
        painter.restore()


class StorageManagerDialog(QDialog):
    """Filter registered recordings by type/date, pick a scope, and hand stable clip ids to the host."""

    refresh_requested = Signal()
    delete_requested = Signal(object)
    preview_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("storageManager")
        self.setWindowTitle("管理录像存储")
        self.setSizeGripEnabled(True)
        self.setMinimumSize(500, 460)
        self.resize(860, 660)
        self._rows = None        # Original host rows, kept untouched so every filter change starts fresh.
        self._by_id = {}
        self._visible = []       # Rows currently passing the filter, in host order.
        self._checked = {}       # clip_id -> file identity for individual picks; never grows without user action.
        self._busy = False
        self._asked_initial = False
        self._build()
        self._theme = watch_theme(self, self._apply_theme)
        self._apply_theme()
        self._range_changed()
        self._scope_changed()

    # ------------------------------------------------------------------ host interface
    def set_items(self, rows):
        self._rows = list(rows or [])
        self._by_id = {}
        for row in self._rows:
            self._by_id.setdefault(_field(row, "clip_id"), row)
        # A pick survives a refresh only if the same file is still registered under that id.
        self._checked = {
            cid: identity for cid, identity in self._checked.items()
            if cid in self._by_id and self._identity_of(cid) == identity
        }
        self._apply_filter()

    def set_busy(self, busy):
        self._busy = bool(busy)
        self.busy_bar.setVisible(self._busy)
        self.refresh_button.setEnabled(not self._busy)
        self._update_summary()

    def set_status(self, text):
        text = str(text or "").strip()
        self.status.setText(text)
        self.status.setVisible(bool(text))

    # ------------------------------------------------------------------ construction
    def _label(self, text, role, wrap=True):
        widget = QLabel(text)
        widget.setProperty("role", role)
        widget.setWordWrap(wrap)
        return widget

    def _button(self, text, role="", tooltip=""):
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.setDefault(False)
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        if role:
            button.setProperty("role", role)
        if tooltip:
            button.setToolTip(tooltip)
        button.installEventFilter(self)
        return button

    def _date_edit(self, value, name):
        edit = QDateEdit(value)
        edit.setCalendarPopup(True)
        edit.setDisplayFormat("yyyy-MM-dd")
        edit.setAccessibleName(name)
        edit.dateChanged.connect(self._dates_changed)
        return edit

    def _build(self):
        root = QVBoxLayout(self)
        self._root_layout = root
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(SECTION_GAP)

        header = QHBoxLayout()
        header.setSpacing(CONTROL_GAP)
        titles = QVBoxLayout()
        titles.setSpacing(4)
        titles.addWidget(self._label("管理已保存录像", "heading"))
        titles.addWidget(self._label(
            f"列表来自回放资料库登记的文件。先按类型和时间筛选，再选择处理范围；移至{TRASH}前还会再确认一次。", "muted"
        ))
        header.addLayout(titles, 1)
        self.refresh_button = self._button(
            "刷新列表", tooltip=f"重新读取回放资料库登记的文件（{_native('Ctrl+R')} / F5）"
        )
        self.refresh_button.clicked.connect(self._request_refresh)
        header.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(header)

        # Filters and scope share one label column so type, time and scope read as one surface.
        filters = QFrame()
        filters.setObjectName("panel")
        grid = QGridLayout(filters)
        grid.setContentsMargins(*CARD_PADDING)
        grid.setHorizontalSpacing(SECTION_GAP)
        grid.setVerticalSpacing(10)
        grid.addWidget(self._label("类型", "key", wrap=False), 0, 0)
        types = QHBoxLayout()
        types.setSpacing(SECTION_GAP)
        self.full_box = QCheckBox("整局录像")
        self.clip_box = QCheckBox("回放短片")
        self._focus_tracker = KeyboardFocusTracker(self)
        for box in (self.full_box, self.clip_box):
            box.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
            box.installEventFilter(self._focus_tracker)
            box.setChecked(True)
            box.toggled.connect(self._apply_filter)
            types.addWidget(box)
        types.addStretch()
        grid.addLayout(types, 0, 1)

        grid.addWidget(self._label("时间", "key", wrap=False), 1, 0)
        when = QHBoxLayout()
        when.setSpacing(CONTROL_GAP)
        self.range_combo = ChoiceComboBox()
        for text, value in _RANGES:
            self.range_combo.addItem(text, value)
        self.range_combo.setAccessibleName("时间范围")
        self.range_combo.currentIndexChanged.connect(self._range_changed)
        when.addWidget(self.range_combo)
        when.addStretch()
        grid.addLayout(when, 1, 1)

        self.custom_row = QWidget()
        custom_box = QVBoxLayout(self.custom_row)
        custom_box.setContentsMargins(0, 0, 0, 0)
        custom_box.setSpacing(4)
        custom = QHBoxLayout()
        custom.setContentsMargins(0, 0, 0, 0)
        custom.setSpacing(CONTROL_GAP)
        today = QDate.currentDate()
        self.start_edit = self._date_edit(today.addDays(-29), "开始日期")
        self.end_edit = self._date_edit(today, "结束日期")
        custom.addWidget(self._label("从", "muted", wrap=False))
        custom.addWidget(self.start_edit)
        custom.addWidget(self._label("至", "muted", wrap=False))
        custom.addWidget(self.end_edit)
        custom.addStretch()
        custom_box.addLayout(custom)
        custom_hint = self._label("含首尾两天", "caption", wrap=True)
        custom_hint.setMinimumWidth(0)
        custom_box.addWidget(custom_hint)
        grid.addWidget(self.custom_row, 2, 1)

        # Scope: everything matching, or an explicit pick list. Manual is the safe default.
        grid.addWidget(self._label("范围", "key", wrap=False), 3, 0)
        scope = QHBoxLayout()
        scope.setSpacing(SECTION_GAP)
        self.all_radio = QRadioButton("全部符合条件")
        self.pick_radio = QRadioButton("手动勾选")
        for radio in (self.all_radio, self.pick_radio):
            radio.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
            radio.installEventFilter(self._focus_tracker)
        self.scope_group = QButtonGroup(self)
        self.scope_group.addButton(self.all_radio)
        self.scope_group.addButton(self.pick_radio)
        self.pick_radio.setChecked(True)
        self.all_radio.toggled.connect(self._scope_changed)
        scope.addWidget(self.all_radio)
        scope.addWidget(self.pick_radio)
        scope.addStretch()
        grid.addLayout(scope, 3, 1)
        grid.setColumnStretch(1, 1)
        root.addWidget(filters)

        self.list_panel = QFrame()
        self.list_panel.setObjectName("panel")
        panel = QVBoxLayout(self.list_panel)
        panel.setContentsMargins(CARD_PADDING[0], 14, CARD_PADDING[2], 12)
        panel.setSpacing(CONTROL_GAP)
        self.list_hint = self._label("", "caption")
        self.list_hint.setMinimumWidth(0)
        panel.addWidget(self.list_hint)
        tools = QHBoxLayout()
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(CONTROL_GAP)
        self.preview_button = self._button("预览", "preview")
        self.preview_button.setIconSize(QSize(14, 14))
        self.preview_button.setAccessibleName("预览所选录像")
        self.preview_button.clicked.connect(self._request_preview)
        tools.addWidget(self.preview_button, 0, Qt.AlignmentFlag.AlignVCenter)
        tools.addStretch(1)
        self.pick_selected_button = self._button("勾选所选行", "ghost", "勾选或取消表格中已选中的行（空格键）")
        self.pick_selected_button.clicked.connect(self._toggle_selected)
        self.check_all_button = self._button("全选列表", "ghost", "勾选当前筛选结果中的所有文件")
        self.check_all_button.clicked.connect(self._check_visible)
        self.clear_button = self._button("清空勾选", "ghost", "取消所有已勾选的文件")
        self.clear_button.clicked.connect(self._clear_checks)
        for button in (self.pick_selected_button, self.check_all_button, self.clear_button):
            tools.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        panel.addLayout(tools)

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.horizontalHeaderItem(4).setTextAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.setShowGrid(False)
        self.table.setFrameShape(QFrame.Shape.NoFrame)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setItemDelegateForColumn(0, _CheckDelegate(self.table))
        head = self.table.horizontalHeader()
        head.setHighlightSections(False)
        head.setStretchLastSection(False)
        head.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        head.setMinimumSectionSize(36)
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        head.resizeSection(0, 40)
        head.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for column in (2, 3, 4):
            head.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(3, Qt.SortOrder.DescendingOrder)
        self.table.setAccessibleName("符合筛选条件的录像文件")
        self.table.setToolTip(
            "点击左侧方框勾选；选中单行点「预览」、按回车或双击行可打开私密预览（不勾选删除）；多选行后按空格键批量勾选。"
        )
        self.table.cellClicked.connect(self._cell_clicked)
        self.table.cellDoubleClicked.connect(self._cell_double_clicked)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.installEventFilter(self)
        panel.addWidget(self.table, 1)
        self.empty = self._label("", "empty")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        panel.addWidget(self.empty, 1)
        root.addWidget(self.list_panel, 1)

        self.busy_bar = QProgressBar()
        self.busy_bar.setRange(0, 0)
        self.busy_bar.setTextVisible(False)
        self.busy_bar.setFixedHeight(4)
        self.busy_bar.setAccessibleName("正在处理")
        self.busy_bar.hide()
        root.addWidget(self.busy_bar)
        self.status = self._label("", "status")
        self.status.setMinimumWidth(0)
        self.status.setContentsMargins(*CALLOUT_PADDING)
        self.status.hide()
        root.addWidget(self.status)

        footer = QHBoxLayout()
        footer.setSpacing(SECTION_GAP)
        summary = QVBoxLayout()
        summary.setSpacing(2)
        self.summary = self._label("", "summary")
        self.summary.setMinimumWidth(0)
        self.summary.setAccessibleName("将处理的文件")
        self.summary_detail = self._label("", "caption")
        self.summary_detail.setMinimumWidth(0)
        summary.addWidget(self.summary)
        summary.addWidget(self.summary_detail)
        footer.addLayout(summary, 1)
        actions = QHBoxLayout()
        actions.setSpacing(CONTROL_GAP)
        self.close_button = self._button("关闭")
        self.close_button.clicked.connect(self.reject)
        self.delete_button = self._button(
            f"移至{TRASH}…", "danger", f"把将处理的文件移至系统{TRASH}；执行前会再次确认，正在使用的文件会受到保护。"
        )
        self.delete_button.clicked.connect(self._request_delete)
        actions.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignVCenter)
        actions.addWidget(self.delete_button, 0, Qt.AlignmentFlag.AlignVCenter)
        footer.addLayout(actions)
        root.addLayout(footer)

        self.shortcuts = []
        for sequence in ("Ctrl+R", "F5"):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(self._request_refresh)
            self.shortcuts.append(shortcut)

    # ------------------------------------------------------------------ filtering
    def _categories(self):
        chosen = []
        if self.full_box.isChecked():
            chosen.append("full")
        if self.clip_box.isChecked():
            chosen.append("clip")
        return tuple(chosen)

    def _bounds(self):
        choice = self.range_combo.currentData()
        if choice == "custom":
            start, end = self.start_edit.date().toPython(), self.end_edit.date().toPython()
            return (start, end) if start <= end else (end, start)
        if isinstance(choice, int):
            return date.today() - timedelta(days=choice - 1), None
        return None, None

    def _range_changed(self, *_):
        self.custom_row.setVisible(self.range_combo.currentData() == "custom")
        self._apply_filter()

    def _dates_changed(self, *_):
        start, end = self.start_edit.date(), self.end_edit.date()
        if start > end:
            # Keep the pair ordered by moving the other bound, never silently dropping a day.
            other = self.end_edit if self.sender() is self.start_edit else self.start_edit
            other.blockSignals(True)
            other.setDate(start if other is self.end_edit else end)
            other.blockSignals(False)
        self._apply_filter()

    def _apply_filter(self, *_):
        categories = self._categories()
        if self._rows and categories:
            start, end = self._bounds()
            self._visible = list(filter_managed_recordings(self._rows, categories, start=start, end=end))
        else:
            self._visible = []
        self._populate()
        self._update_summary()

    # ------------------------------------------------------------------ table
    def _cid(self, row):
        return _field(row, "clip_id")

    def _identity_of(self, cid):
        row = self._by_id[cid]
        identity = _field(row, "identity") or {}
        return (str(_field(row, "path")), *(identity.get(key) for key in ("device", "inode", "size", "mtime_ns")))

    def _visible_ids(self):
        return [self._cid(row) for row in self._visible]

    def _populate(self):
        table = self.table
        keep = set(self._selected_ids())
        all_mode = self.all_radio.isChecked()
        table.setUpdatesEnabled(False)
        table.setSortingEnabled(False)
        table.clearSelection()
        table.setRowCount(0)
        table.setRowCount(len(self._visible))
        for index, row in enumerate(self._visible):
            cid = self._cid(row)
            path = str(_field(row, "path") or "")
            title = str(_field(row, "title") or "").strip() or Path(path).name or str(cid)
            category = str(_field(row, "category") or "")
            match_id = _field(row, "match_id")
            stamp = _saved_at(row)
            size = _size_of(row)
            tip = "\n".join(part for part in (
                title, path, f"对局 {match_id}" if match_id else "", f"文件 ID {cid}"
            ) if part)
            key = title.casefold()
            pick = _Item("", key)
            pick.setData(_ID_ROLE, cid)
            on = all_mode or cid in self._checked
            pick.setData(_CHECK_ROLE, on)
            pick.setData(_AUTO_ROLE, all_mode)
            pick.setData(Qt.ItemDataRole.AccessibleTextRole, "已勾选" if on else "未勾选")
            size_item = _Item(format_size(size), size)
            size_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            cells = (
                pick,
                _Item(title, key),
                _Item(CATEGORY_LABELS.get(category, category or "未知"), category),
                _Item(_format_time(stamp), stamp),
                size_item,
            )
            for column, item in enumerate(cells):
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                item.setToolTip(tip)
                table.setItem(index, column, item)
        table.setSortingEnabled(True)
        if keep:
            model = table.selectionModel()
            flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
            for r in range(table.rowCount()):
                item = table.item(r, 0)
                if item is not None and item.data(_ID_ROLE) in keep:
                    model.select(table.model().index(r, 0), flags)
        table.setUpdatesEnabled(True)
        self._selection_changed()
        self._update_empty()

    def _sync_checks(self):
        all_mode = self.all_radio.isChecked()
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 0)
            if item is None:
                continue
            on = all_mode or item.data(_ID_ROLE) in self._checked
            if bool(item.data(_CHECK_ROLE)) != on:
                item.setData(_CHECK_ROLE, on)
                item.setData(Qt.ItemDataRole.AccessibleTextRole, "已勾选" if on else "未勾选")
            if bool(item.data(_AUTO_ROLE)) != all_mode:
                item.setData(_AUTO_ROLE, all_mode)

    def _selected_ids(self):
        model = self.table.selectionModel()
        if model is None:
            return []
        rows = sorted({index.row() for index in model.selectedRows()})
        return [self.table.item(r, 0).data(_ID_ROLE) for r in rows if self.table.item(r, 0) is not None]

    def _toggle_ids(self, ids):
        ids = [cid for cid in ids if cid in self._by_id]
        if not ids:
            return
        if self.all_radio.isChecked():
            # Unticking inside "all matching" freezes the current result into an explicit pick list.
            drop = set(ids)
            self._checked = {cid: self._identity_of(cid) for cid in self._visible_ids() if cid not in drop}
            self.pick_radio.setChecked(True)
            return
        turn_on = any(cid not in self._checked for cid in ids)
        for cid in ids:
            if turn_on:
                self._checked[cid] = self._identity_of(cid)
            else:
                self._checked.pop(cid, None)
        self._sync_checks()
        self._update_summary()

    def _cell_clicked(self, row, column):
        item = self.table.item(row, 0)
        if column == 0 and item is not None:
            self._toggle_ids([item.data(_ID_ROLE)])

    def _cell_double_clicked(self, row, column):
        if column == 0:
            return
        if self._busy:
            self.set_status("正在处理中，请稍后再预览。")
            return
        ids = self._selected_ids()
        if len(ids) > 1:
            self.set_status("一次只能预览一个文件，请只选中一行。")
            return
        item = self.table.item(row, 0)
        if item is None:
            return
        self._emit_preview(item.data(_ID_ROLE))

    def _toggle_selected(self):
        ids = self._selected_ids()
        if ids:
            self._toggle_ids(ids)
        return bool(ids)

    def _check_visible(self):
        for cid in self._visible_ids():
            self._checked[cid] = self._identity_of(cid)
        self._sync_checks()
        self._update_summary()

    def _clear_checks(self):
        self._checked.clear()
        self._sync_checks()
        self._update_summary()

    def _update_preview_button(self):
        ids = self._selected_ids()
        can_preview = not self._busy and len(ids) == 1 and ids[0] in self._by_id
        self.preview_button.setEnabled(can_preview)
        if self._busy:
            tip = "正在处理中，完成后可预览所选录像。"
        elif len(ids) > 1:
            tip = f"已选中 {len(ids)} 个文件；一次只能预览 1 个文件，请单选一行。"
        elif not ids:
            tip = "选中单个录像后可打开私密预览窗口（回车键或双击行）；不会勾选或删除该文件。"
        else:
            tip = "在私密预览窗口播放所选录像（回车键或双击行）；不会勾选或删除该文件。"
        self.preview_button.setToolTip(tip)

    def _selection_changed(self):
        self.pick_selected_button.setEnabled(bool(self._selected_ids()) and not self.all_radio.isChecked())
        self._update_preview_button()

    def _scope_changed(self, *_):
        all_mode = self.all_radio.isChecked()
        for button in (self.pick_selected_button, self.check_all_button, self.clear_button):
            button.setVisible(not all_mode)
        self.list_hint.setText(
            "下方列出的全部文件都会被处理；单选行可预览，取消勾选任一文件会改为手动勾选。" if all_mode
            else "点击方框勾选文件；单选行可预览（不勾选），多选按空格批量勾选。"
        )
        self._sync_checks()
        self._selection_changed()
        self._update_summary()

    # ------------------------------------------------------------------ summary and actions
    def _effective_rows(self):
        if self.all_radio.isChecked():
            return list(self._visible)
        return [row for row in self._visible if self._cid(row) in self._checked]

    def _update_empty(self):
        if self._rows is None:
            text = "正在等待回放资料库文件列表…"
        elif not self._rows:
            text = "回放资料库中还没有登记的录像文件。"
        elif not self._categories():
            text = "请至少选择一种文件类型。"
        elif not self._visible:
            text = "没有符合当前筛选的文件，可以放宽时间范围或类型。"
        else:
            text = ""
        self.empty.setText(text)
        self.empty.setVisible(bool(text))
        self.table.setVisible(not text)

    def _update_summary(self):
        all_mode = self.all_radio.isChecked()
        chosen = self._effective_rows()
        count, size = len(chosen), sum(map(_size_of, chosen))
        shown = len(self._visible)
        self.all_radio.setText(f"全部符合条件（{shown}）")
        self.pick_radio.setText(f"手动勾选（{sum(1 for cid in self._visible_ids() if cid in self._checked)}）")
        if count:
            self.summary.setText(f"将处理 {count} 个文件 · 共 {format_size(size)}")
        elif all_mode:
            self.summary.setText("没有符合条件的文件")
        else:
            self.summary.setText("尚未勾选文件")
        parts = [
            f"当前筛选 {shown} 个 · {format_size(sum(map(_size_of, self._visible)))}",
            f"回放资料库登记 {len(self._rows or [])} 个",
        ]
        if not all_mode:
            visible = set(self._visible_ids())
            hidden = sum(1 for cid in self._checked if cid not in visible)
            if hidden:
                parts.append(f"另有 {hidden} 个已勾选文件不在当前筛选中，不会处理")
        self.summary_detail.setText("；".join(parts))
        if self._busy:
            self.delete_button.setText("正在处理…")
        else:
            self.delete_button.setText(f"移至{TRASH}（{count}）…" if count else f"移至{TRASH}…")
        self.delete_button.setEnabled(bool(count) and not self._busy)
        self.check_all_button.setEnabled(bool(self._visible))
        self.clear_button.setEnabled(bool(self._checked))
        self._update_preview_button()
        self._update_empty()

    def _request_refresh(self):
        if not self._busy:
            self.refresh_requested.emit()

    def _emit_preview(self, cid):
        if self._busy:
            self.set_status("正在处理中，请稍后再预览。")
            return False
        if cid is None or cid not in self._by_id:
            self.set_status("该录像已不在当前列表中，请刷新列表。")
            return False
        row = self._by_id[cid]
        if _field(row, "exists") is False or bool(_field(row, "missing")):
            self.set_status("未找到该录像文件，可能已被移动或删除，请刷新列表。")
            return False
        text = str(cid).strip()
        if not text:
            self.set_status("该录像缺少有效标识，无法预览。")
            return False
        self.set_status("")
        self.preview_requested.emit(text)
        return True

    def _request_preview(self):
        if self._busy:
            self.set_status("正在处理中，请稍后再预览。")
            return False
        ids = self._selected_ids()
        if not ids:
            if self._visible:
                self.set_status("请先选中一个录像文件再预览。")
            return False
        if len(ids) > 1:
            self.set_status("一次只能预览一个文件，请只选中一行。")
            return False
        return self._emit_preview(ids[0])

    def _request_delete(self):
        if self._busy:
            return
        ids = list(dict.fromkeys(self._cid(row) for row in self._effective_rows()))
        if ids:
            self.delete_requested.emit(ids)

    # ------------------------------------------------------------------ events
    def _update_margins(self):
        if self.width() < 660:
            self._root_layout.setContentsMargins(16, 16, 16, 16)
        else:
            self._root_layout.setContentsMargins(24, 20, 24, 20)

    def showEvent(self, event):
        super().showEvent(event)
        self._update_margins()
        if self._rows is None and not self._asked_initial:
            self._asked_initial = True
            QTimer.singleShot(0, self._request_refresh)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_margins()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if watched is self.table and key == Qt.Key.Key_Space and not event.modifiers():
                if self._toggle_selected():
                    return True
            elif (
                watched is self.table and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and not event.modifiers() and not event.isAutoRepeat()
            ):
                self._request_preview()
                return True
            elif (
                isinstance(watched, QPushButton) and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and not event.isAutoRepeat() and watched.isEnabled()
            ):
                watched.animateClick()
                return True
        return super().eventFilter(watched, event)

    @staticmethod
    def _play_icon(normal_color, disabled_color):
        icon = QIcon()
        for mode, color in (
            (QIcon.Mode.Normal, normal_color),
            (QIcon.Mode.Active, normal_color),
            (QIcon.Mode.Disabled, disabled_color),
        ):
            pixmap = QPixmap(28, 28)
            pixmap.setDevicePixelRatio(2.0)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            path = QPainterPath()
            path.moveTo(4.0, 2.6)
            path.lineTo(11.6, 7.0)
            path.lineTo(4.0, 11.4)
            path.closeSubpath()
            painter.drawPath(path)
            painter.end()
            icon.addPixmap(pixmap, mode, QIcon.State.Off)
        return icon

    def _apply_theme(self):
        c = theme_colors()
        t = surface_tokens(c)
        dark = QColor(c["window"]).lightness() < 128
        row_sep = t["divider"]
        danger_hover = _mix(c["danger"], c["surface"], 0.72 if dark else 0.8)
        ghost_hover = c["accent_soft"]
        arrow = chevron_path()
        check = checkmark_path(c["on_accent"])
        self.setStyleSheet(f"""
            QDialog#storageManager {{ background: {c['window']}; color: {c['text']}; }}
            QWidget {{ font-size: 14px; }}
            QLabel {{ color: {c['text']}; background: transparent; }}
            QLabel[role='heading'] {{ font-size: 22px; font-weight: 700; }}
            QLabel[role='muted'] {{ color: {c['muted']}; }}
            QLabel[role='key'] {{ color: {c['muted']}; font-size: 13px; font-weight: 600; }}
            QLabel[role='caption'] {{ color: {c['muted']}; font-size: 12px; }}
            QLabel[role='summary'] {{ font-size: 15px; font-weight: 650; }}
            QLabel[role='empty'] {{ color: {c['muted']}; padding: 36px 12px; }}
            QLabel[role='status'] {{ background: {c['surface']}; border: 1px solid {t['card_border']};
                border-radius: {INNER_RADIUS}px; padding: 0px; font-size: 13px; }}
            QFrame#panel {{ background: {c['surface']}; border: 1px solid {t['card_border']}; border-radius: {CARD_RADIUS}px; }}

            QCheckBox, QRadioButton {{ color: {c['text']}; background: transparent; spacing: 8px;
                border: 1px solid transparent; border-radius: {CONTROL_RADIUS}px; padding: 3px 6px 3px 3px; }}
            QCheckBox[keyboardFocus="true"]:focus, QRadioButton[keyboardFocus="true"]:focus {{
                border: 2px solid {c['accent']}; padding: 2px 5px 2px 2px; outline: none; }}
            QCheckBox:disabled, QRadioButton:disabled {{ color: {c['disabled']}; }}
            QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px;
                border: 1px solid {c['muted']}; background: {c['surface']}; }}
            QCheckBox::indicator:unchecked:hover {{ border-color: {c['accent']}; }}
            QCheckBox::indicator:checked {{ border-color: {c['accent']}; background: {c['accent_fill']};
                image: url("{check}"); }}
            QCheckBox::indicator:checked:hover {{ border-color: {c['accent']};
                background: {t['checked_hover']}; image: url("{check}"); }}
            QCheckBox::indicator:disabled {{ border-color: {t['divider']}; background: {t['disabled_card']}; image: none; }}
            QCheckBox::indicator:checked:disabled {{ border-color: {c['disabled']}; background: {c['disabled']};
                image: url("{check}"); }}
            QRadioButton::indicator {{ width: 16px; height: 16px; border-radius: 9px;
                border: 1px solid {c['muted']}; background: {c['surface']}; }}
            QRadioButton::indicator:unchecked:hover {{ border-color: {c['accent']}; }}
            QRadioButton::indicator:checked {{ border: 5px solid {c['accent']}; width: 8px; height: 8px;
                border-radius: 9px; background: {c['surface']}; }}
            QRadioButton::indicator:disabled {{ border-color: {t['divider']}; background: {t['disabled_card']}; }}
            QRadioButton::indicator:checked:disabled {{ border: 5px solid {c['disabled']}; width: 8px; height: 8px;
                border-radius: 9px; background: {t['disabled_card']}; }}
            QComboBox, QDateEdit {{ background: {c['raised']}; color: {c['text']}; border: 1px solid {t['input_border']};
                border-radius: {CONTROL_RADIUS}px; padding: 7px 11px; min-height: 22px; }}
            QComboBox {{ padding-right: 32px; }}
            QComboBox:hover, QDateEdit:hover {{ background: {c['hover']}; border-color: {c['border']}; }}
            QComboBox:focus, QDateEdit:focus {{ border: 2px solid {c['accent']}; padding: 6px 10px; background: {c['surface']}; }}
            QComboBox:focus {{ padding-right: 31px; }}
            QComboBox::drop-down, QDateEdit::drop-down {{ border: none; width: 24px;
                subcontrol-origin: padding; subcontrol-position: center right; }}
            QComboBox[customChoice="true"]::down-arrow {{ image: none; }}
            QDateEdit::down-arrow {{ image: url("{arrow}"); width: 14px; height: 14px; }}
            QComboBox QAbstractItemView {{ background: {c['surface']}; color: {c['text']}; border: 1px solid {t['input_border']};
                border-radius: {CONTROL_RADIUS}px; outline: none; }}
            QCalendarWidget QWidget#qt_calendar_navigationbar {{ background: {c['raised']}; }}
            QCalendarWidget QToolButton {{ color: {c['text']}; background: transparent; border: none; padding: 4px 8px; }}
            QCalendarWidget QToolButton:hover {{ background: {c['hover']}; border-radius: {CONTROL_RADIUS}px; }}
            QCalendarWidget QSpinBox {{ background: {c['surface']}; color: {c['text']}; }}
            QCalendarWidget QAbstractItemView {{ background: {c['surface']}; color: {c['text']};
                selection-background-color: {c['accent_fill']}; selection-color: {c['on_accent']}; }}
            QCalendarWidget QAbstractItemView:disabled {{ color: {c['disabled']}; }}

            QPushButton {{ color: {c['text']}; background: {c['raised']}; border: 1px solid {t['input_border']};
                border-radius: {CONTROL_RADIUS}px; padding: 8px 15px; font-weight: 500; }}
            QPushButton:hover {{ background: {c['hover']}; border-color: {c['border']}; }}
            QPushButton:pressed {{ background: {c['raised']}; }}
            QPushButton:focus {{ border: 2px solid {c['accent']}; padding: 7px 14px; }}
            QPushButton:disabled {{ background: {t['disabled_bg']}; color: {c['disabled']}; border-color: transparent; }}
            QPushButton[role='preview'] {{ background: {c['raised']}; color: {c['text']};
                border: 1px solid {t['input_border']}; border-radius: {CONTROL_RADIUS}px;
                padding: 5px 11px; font-size: 13px; font-weight: 600; }}
            QPushButton[role='preview']:hover {{ background: {c['hover']}; border-color: {c['border']}; }}
            QPushButton[role='preview']:pressed {{ background: {c['raised']}; }}
            QPushButton[role='preview']:focus {{ border: 2px solid {c['accent']}; padding: 4px 10px; }}
            QPushButton[role='preview']:disabled {{ background: transparent; color: {c['disabled']};
                border-color: {t['divider']}; }}
            QPushButton[role='ghost'] {{ background: transparent; color: {c['accent_text']}; border: 1px solid transparent;
                border-radius: {CONTROL_RADIUS}px; padding: 5px 9px; font-size: 13px; font-weight: 600; }}
            QPushButton[role='ghost']:hover {{ background: {ghost_hover}; border-color: transparent; }}
            QPushButton[role='ghost']:focus {{ border: 2px solid {c['accent']}; padding: 4px 8px; }}
            QPushButton[role='ghost']:disabled {{ background: transparent; color: {c['disabled']}; border-color: transparent; }}
            QPushButton[role='danger'] {{ background: {t['error_soft']}; color: {c['danger']};
                border: 1px solid {t['error_border']}; padding: 8px 16px; font-weight: 650; }}
            QPushButton[role='danger']:hover {{ background: {danger_hover}; border-color: {c['danger']}; }}
            QPushButton[role='danger']:pressed {{ background: {t['error_soft']}; }}
            QPushButton[role='danger']:focus {{ border: 2px solid {c['danger']}; padding: 7px 15px; background: {danger_hover}; }}
            QPushButton[role='danger']:disabled {{ background: {t['disabled_bg']}; color: {c['disabled']};
                border: 1px solid transparent; padding: 8px 16px; }}

            QTableWidget {{ background: transparent; color: {c['text']}; border: 2px solid transparent;
                border-radius: {CONTROL_RADIUS}px; gridline-color: transparent;
                selection-background-color: {c['selection']}; selection-color: {c['text']}; outline: none; }}
            QTableWidget:focus {{ border: 2px solid {c['accent']}; }}
            QTableWidget::item {{ border: none; border-bottom: 1px solid {row_sep}; padding: 7px 10px; }}
            QTableWidget::item:selected {{ background: {c['selection']}; color: {c['text']}; }}
            QHeaderView {{ background: transparent; border: none; }}
            QHeaderView::section {{ background: transparent; color: {c['muted']}; border: none;
                border-bottom: 1px solid {row_sep}; padding: 7px 10px; font-size: 12px; font-weight: 600; }}
            QTableCornerButton::section {{ background: transparent; border: none; }}

            QProgressBar {{ background: {c['raised']}; border: none; border-radius: 2px; }}
            QProgressBar::chunk {{ background: {c['accent_fill']}; border-radius: 2px; }}
            QScrollBar:vertical {{ width: 6px; background: transparent; }}
            QScrollBar::handle:vertical {{ background: {c['border']}; border-radius: 3px; min-height: 28px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar:horizontal {{ height: 6px; background: transparent; }}
            QScrollBar::handle:horizontal {{ background: {c['border']}; border-radius: 3px; min-width: 28px; }}
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
        """)
        self.preview_button.setIcon(self._play_icon(c["text"], c["disabled"]))
        self.table.viewport().update()
