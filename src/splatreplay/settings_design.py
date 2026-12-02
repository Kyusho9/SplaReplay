"""Task-oriented settings architecture reviewed with Opus; existing fields stay authoritative."""
from collections.abc import Callable
from dataclasses import dataclass
from html import escape
from pathlib import Path

from packaging.version import Version
from PySide6.QtCore import QEvent, QObject, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QBoxLayout, QComboBox, QFormLayout, QFrame, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QStyle,
    QStyledItemDelegate, QTabWidget, QToolTip, QVBoxLayout, QWidget,
)

from . import __version__
from .config import replay_buffer_advice, replay_buffer_requirements
from .disclosure_indicator import DisclosureIndicator, disclosure_spacer_icon
from .ui_surfaces import CARD_PADDING, set_surface_role
from .ui_theme import CONTROL_GAP, CONTROL_RADIUS, ROW_GAP, SECTION_GAP, theme_colors


def _format_seconds(value: float) -> str:
    return f"{float(value):.2f}".rstrip("0").rstrip(".")


def _build_selection_budget_text(
    max_clips: int,
    total_budget: float,
    per_clip: float,
) -> str:
    clips = max(1, int(max_clips))
    total = max(0.0, float(total_budget))
    per = max(0.0, float(per_clip))
    total_s = _format_seconds(total)
    per_s = _format_seconds(per)
    eff = min(per, total)
    eff_s = _format_seconds(eff)
    rule = (
        f"选播规则：每段可用秒数取剩余总时长与单段上限（{per_s} 秒）之小；完整短片能放下就可选（即使只有 4 秒），"
        "超长片段仅在可用 ≥ 5 秒且尾部保有有效事件时裁开头，否则尝试下一段。"
    )
    if eff <= 0.0:
        example = f"例：当前可用 0 秒（总时长 {total_s} 秒、单段上限 {per_s} 秒），无法选播片段。"
    elif eff < 5.0:
        fit_s = _format_seconds(min(eff, 4.0))
        over_s = _format_seconds(eff + 5.0)
        if clips == 1:
            example = (
                f"例：限播 1 段且可用 {eff_s} 秒（< 5 秒）：{fit_s} 秒完整短片可选，"
                f"{over_s} 秒超长片不裁开头、尝试下一段。"
            )
        else:
            limit_by = "单段上限" if per <= total else "总时长"
            example = (
                f"例：受{limit_by}限制，每段最多可用 {eff_s} 秒（< 5 秒）：{fit_s} 秒完整短片放得下就可选，"
                f"{over_s} 秒超长片不裁开头、尝试下一段。"
            )
    elif clips == 1:
        sample_raw = _format_seconds(eff + 8.0)
        example = (
            f"例：限播 1 段，可用 {eff_s} 秒：≤ {eff_s} 秒完整短片直接播；"
            f"{sample_raw} 秒超长片尾部有有效事件时裁开头留 {eff_s} 秒，否则尝试下一段。"
        )
    elif per < total:
        sample_raw = _format_seconds(per + 7.0)
        rem = max(0.0, total - per)
        rem_s = _format_seconds(rem)
        if rem >= 5.0:
            next_cap_s = _format_seconds(min(per, rem))
            if clips == 2:
                example = (
                    f"例：最多 2 段、总 {total_s} 秒：第 1 段 {sample_raw} 秒裁留 {per_s} 秒后剩 {rem_s} 秒，"
                    f"第 2 段可用 {next_cap_s} 秒（完整短片直接播，超长片需尾部有事件才裁）。"
                )
            else:
                example = (
                    f"例：最多 {clips} 段、总 {total_s} 秒：第 1 段 {sample_raw} 秒裁留 {per_s} 秒后剩 {rem_s} 秒，"
                    f"第 2 段可用 {next_cap_s} 秒；后续若只剩 4 秒仍可选 4 秒短片，不裁超长片。"
                )
        else:
            fit_rem_s = _format_seconds(min(rem, 4.0))
            example = (
                f"例：最多 {clips} 段、总 {total_s} 秒：第 1 段 {sample_raw} 秒裁留 {per_s} 秒后仅剩 {rem_s} 秒（< 5 秒），"
                f"第 2 段只选 ≤ {rem_s} 秒完整短片（如 {fit_rem_s} 秒），不裁超长片。"
            )
    elif total >= 12.0:
        first = float(int(total * 0.55))
        rem = max(0.0, total - first)
        first_s = _format_seconds(first)
        rem_s = _format_seconds(rem)
        second_raw = _format_seconds(rem + 7.0)
        example = (
            f"例：最多 {clips} 段、总 {total_s} 秒：第 1 段播 {first_s} 秒后剩 {rem_s} 秒，"
            f"第 2 段 {second_raw} 秒尾部有事件时裁留 {rem_s} 秒；若只剩 4 秒仍可选 4 秒短片，不裁超长片。"
        )
    else:
        sample_raw = _format_seconds(total + 7.0)
        first = max(4.0, total - 4.0) if total >= 8.0 else 4.0
        rem = max(0.0, total - first)
        first_s = _format_seconds(first)
        rem_s = _format_seconds(rem)
        example = (
            f"例：最多 {clips} 段、总 {total_s} 秒：可用 {total_s} 秒（{sample_raw} 秒超长片尾部有事件时裁留 {total_s} 秒）；"
            f"若先播 {first_s} 秒短片仅剩 {rem_s} 秒（< 5 秒），下一段只选 ≤ {rem_s} 秒完整短片，不裁超长片。"
        )
    where = "单段上限可在下方「片段剪辑细节」调整。原录像保留完整。"
    return f"{rule}\n{example}\n{where}"


def _build_policy_text(cfg, skip_delay_seconds: float) -> str:
    if cfg.results_required:
        hold = max(0.0, float(cfg.results_hold_seconds))
        skip_delay = max(0.0, float(skip_delay_seconds))
        hold_text = (
            f"团队战绩表（击杀／阵亡）出现后等 {_format_seconds(hold)} 秒开播。"
            if hold > 0
            else "团队战绩表（击杀／阵亡）出现后立即开播。"
        )
        skip_text = (
            f"挑战结算取代团队战绩时，识别到挑战汇总页再等 {_format_seconds(skip_delay)} 秒开播。"
            "个人成绩后直接回到大厅或匹配时立即开播。"
            if skip_delay > 0
            else "识别到挑战汇总页，或个人成绩后直接回到大厅／匹配时立即开播。"
        )
        start_policy = hold_text + "\n" + skip_text
    else:
        start_policy = "确认本局结束后立即开播，不等待结算画面。"

    if cfg.wait_for_intro:
        intro_wait = max(0.0, float(cfg.intro_wait_seconds))
        if intro_wait > 0:
            end_policy = f"下一局地图或队伍登场时回到游戏，匹配成功后最多等待 {_format_seconds(intro_wait)} 秒。"
        else:
            end_policy = "下一局地图或队伍登场、或匹配成功时回到游戏。"
    else:
        end_policy = "下一局匹配成功或地图／队伍登场时立即回到游戏。"
    return start_policy + "\n" + end_policy


def _divider() -> QFrame:
    line = QFrame()
    line.setFrameShape(QFrame.Shape.NoFrame)
    line.setFixedHeight(1)
    line.setProperty("role", "divider")
    return line

LABELS = {
    "multikill_min": "至少几连杀算精彩（次）", "multikill_window": "相邻两杀最大间隔（秒）",
    "max_clips": "最多精选段数（段）", "max_playback_seconds": "回放总时长上限（秒）",
    "post_roll": "事件后多保留（秒）", "highlight_pre_roll": "连杀前回溯（秒）",
    "death_pre_roll": "被击倒前回溯（秒）", "multikill_max_span": "整串连杀最长跨度（秒）",
    "max_clip_seconds": "单段选播上限（秒）", "replay_session_seconds": "手动／循环回放强制结束（秒）",
    "results_skip_delay_seconds": "跳过团队战绩后等待（秒）", "duck_multiplier": "回放时游戏音量比例（倍率）",
    "capture_width": "识别截图宽度（像素）", "sample_fps": "识别采样频率（帧/秒）",
    "buffer_seconds": "OBS 回放缓存长度（秒）", "full_record_max_seconds": "整局最长录制时长（秒）",
    "full_record_results_timeout_seconds": "等待个人成绩最长（秒）",
}

# Concrete examples shown on hover, on Tab focus and with F1 / Shift+F1.
HELP = {
    "multikill_window": (
        "只比较前后相邻的两次击杀：两杀之间不超过这个间隔，就算同一串连杀。",
        "例：设为 8 秒，00:10、00:16、00:23 各击倒一人——间隔 6 秒、7 秒都不超过 8 秒，算一串 3 连杀；"
        "若第三杀在 00:27（与上一杀隔 11 秒），连杀从这一杀重新计数。",
        "整串从第一杀到最后一杀最长能拉多久，另由“片段剪辑细节 → 整串连杀最长跨度”决定。",
    ),
    "highlight_pre_roll": (
        "连杀片段从第一杀之前多久开始，用来看清交战前的走位。",
        "例：设为 4 秒，第一杀在 02:10，片段从 02:06 开始。",
    ),
    "death_pre_roll": (
        "被击倒片段从倒地之前多久开始，用来看清被谁、从哪里击倒。",
        "例：设为 6 秒，02:30 被击倒，片段从 02:24 开始。",
    ),
    "post_roll": (
        "最后一杀或被击倒之后继续保留的时长，避免画面戛然而止。",
        "例：设为 2 秒，连杀最后一杀在 02:15，片段到 02:17 结束。",
    ),
    "multikill_max_span": (
        "这一串连杀可占的总时长，包含第一杀之前的回溯与最后一杀之后的保留时间。",
        "例如设为 30 秒，前面留 3 秒、后面留 2 秒，第一杀到最后一杀最多相隔 25 秒。"
        "相邻间隔设为 8 秒时，00:10、00:17、00:24、00:31 的四杀可连成一段。00:38 的第五杀已超过这串的总时长。",
        "跨度可以长于 OBS 回放缓存：连杀期间会多次保存缓存，再合成为一段。",
    ),
    "max_clip_seconds": (
        "自动精选时，每个片段最多播出多久；每段可用秒数取剩余总时长与本上限之小，回放资料库保留完整原片。",
        "例如回放资料库有一段 32 秒连杀，设为 25 秒且本轮时间充足、尾部保有有效事件时，会裁去开头 7 秒保留最后 25 秒。"
        "完整短片能放下即可选播（即使只有 4 秒）；超长片段仅当可用 ≥ 5 秒且尾部留有有效事件才裁开头，否则尝试下一段。",
    ),
    "results_skip_delay_seconds": (
        "跳过团队战绩表时生效：看到个人成绩后的挑战或战绩结算摘要，再等待这段时间开播。",
        "若未出现摘要而直接回到大厅或匹配界面，会立即开播；仅停留在个人成绩页时不会提前开播。",
    ),
}


class _FocusHelp(QObject):
    """Shows a field's tooltip for keyboard users: on Tab focus and on F1."""
    def eventFilter(self, watched, event):
        kind = event.type()
        keyboard = (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason,
                    Qt.FocusReason.ShortcutFocusReason)
        if ((kind == QEvent.Type.FocusIn and event.reason() in keyboard) or
                (kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_F1
                 and event.modifiers() == Qt.KeyboardModifier.NoModifier)):
            if watched.toolTip():
                QToolTip.showText(watched.mapToGlobal(watched.rect().bottomLeft()), watched.toolTip(), watched)
            return kind == QEvent.Type.KeyPress
        if kind == QEvent.Type.FocusOut:
            QToolTip.hideText()
        return False


def explain(field, paragraphs, label=None):
    """Attach the same explanation to a control and its label (hover, Tab focus, F1, screen readers)."""
    if isinstance(paragraphs, str):
        paragraphs = (paragraphs,)
    rich = "".join(f"<p>{escape(text)}</p>" for text in paragraphs)
    plain = " ".join(paragraphs)
    for widget in (field, label):
        if widget is None:
            continue
        widget.setToolTip(rich)
        widget.setWhatsThis(rich)
    field.setAccessibleDescription(plain)
    if isinstance(label, QLabel):
        label.setBuddy(field)
    if field.findChild(QObject, "focusHelp") is None:
        helper = _FocusHelp(field)
        helper.setObjectName("focusHelp")
        field.installEventFilter(helper)


class Disclosure(QWidget):
    """Progressive disclosure is view state, never a saved configuration switch."""
    def __init__(self, title, content, parent=None):
        super().__init__(parent)
        self.title = title
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(CONTROL_GAP)
        self.button = QPushButton(title)
        self.button.setProperty("role", "disclosure")
        self.button.setCheckable(True)
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.setAccessibleName("展开" + title)
        self.button.setIconSize(QSize(18, 16))
        self.button.setIcon(disclosure_spacer_icon(18, 16))
        self.indicator = DisclosureIndicator(expanded=self.button.isChecked(), size=16, parent=self.button)
        btn_row = QHBoxLayout(self.button)
        btn_row.setContentsMargins(7, 0, 0, 0)
        btn_row.setSpacing(0)
        btn_row.addWidget(self.indicator, 0, Qt.AlignmentFlag.AlignVCenter)
        btn_row.addStretch()
        self.content = content
        content.hide()
        self.button.toggled.connect(self._toggle)
        layout.addWidget(self.button)
        layout.addWidget(content)

    def _toggle(self, opened):
        self.content.setVisible(opened)
        self.button.setAccessibleName(("收起" if opened else "展开") + self.title)
        self.indicator.set_highlighted(opened)
        self.indicator.set_expanded(opened, animate=self.button.isVisible())


class _NavDelegate(QStyledItemDelegate):
    """Restrained sidebar item with a crisp vertical accent bar matching prototype-home."""
    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        return QSize(size.width(), max(38, size.height()))

    def paint(self, painter, option, index):
        c = theme_colors()
        rect = QRectF(option.rect).adjusted(1, 1, -1, -1)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        focused = bool(option.state & QStyle.StateFlag.State_HasFocus) and (
            option.widget is not None and option.widget.hasFocus()
        )
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if selected:
            painter.setBrush(QColor(c["nav_bg"]))
            if hovered or focused:
                painter.setPen(QPen(QColor(c["nav_focus"]), 2 if focused else 1))
            else:
                painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, CONTROL_RADIUS, CONTROL_RADIUS)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(c["nav_mark"]))
            bar_h = max(10.0, rect.height() - 16.0)
            painter.drawRoundedRect(QRectF(rect.left() + 4.0, rect.center().y() - bar_h / 2, 3.0, bar_h), 1.5, 1.5)
        elif hovered:
            painter.setBrush(QColor(c["hover"]))
            painter.setPen(QPen(QColor(c["nav_focus"]), 2) if focused else Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, CONTROL_RADIUS, CONTROL_RADIUS)
        elif focused:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(c["nav_focus"]), 2))
            painter.drawRoundedRect(rect, CONTROL_RADIUS, CONTROL_RADIUS)
        font = QFont(option.font)
        if selected:
            font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        ink = c["text"] if hovered else c["muted"]
        painter.setPen(QColor(c["nav_ink"] if selected else ink))
        text_rect = rect.adjusted(16, 0, -12, 0)
        text = painter.fontMetrics().elidedText(
            str(index.data() or ""), Qt.TextElideMode.ElideRight, max(1, int(text_rect.width()))
        )
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
        painter.restore()


def _form_needs_stack(form_layout):
    from .setting_controls import SliderNumberField
    for row in range(form_layout.rowCount()):
        item = form_layout.itemAt(row, QFormLayout.ItemRole.FieldRole)
        if item is None:
            continue
        widget = item.widget()
        if widget is not None:
            if isinstance(widget, QLabel):
                return True
            if not isinstance(widget, (QAbstractSpinBox, QComboBox, SliderNumberField)):
                if isinstance(widget, QLineEdit) or widget.findChild(QLineEdit) is not None:
                    return True
        elif item.layout() is not None:
            return True
    return False


@dataclass
class _DescriptionEntry:
    widget: QWidget
    when: Callable[[], bool] | None = None
    required: Callable[[], bool] | None = None
    compact_only: bool = False

    def sync(self, detailed: bool) -> None:
        eligible = self.when is None or self.when()
        visible = not detailed if self.compact_only else detailed
        self.widget.setVisible(eligible and (visible or bool(self.required and self.required())))


class SettingsPages(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.page_titles = []
        self.page_headings = []
        self.page_layouts = []
        self.about_index: int | None = None
        self._last_mode = None
        self.descriptions_visible = owner.cfg.show_setting_descriptions
        self._descriptions: list[_DescriptionEntry] = []
        self._appearance_index: int | None = None
        self._appearance_card_layout: QVBoxLayout | None = None
        self._appearance_body_layout: QBoxLayout | None = None
        self._appearance_left: QWidget | None = None
        self._appearance_left_layout: QVBoxLayout | None = None
        self._appearance_notes: QWidget | None = None
        self._appearance_preview = None
        self._watched_window: QWidget | None = None
        self.layout_row = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self.layout_row.setContentsMargins(0, 0, 0, 0)
        self.layout_row.setSpacing(SECTION_GAP)
        self.nav = QListWidget()
        self.nav.setObjectName("settingsNavigation")
        self.nav.setAccessibleName("设置分类")
        self.nav.setFixedWidth(156)
        self.nav.setSpacing(2)
        self.nav.setMouseTracking(True)
        self.nav.viewport().setMouseTracking(True)
        self.nav.setItemDelegate(_NavDelegate(self.nav))
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setElideMode(Qt.TextElideMode.ElideNone)
        self.tabs.tabBar().setUsesScrollButtons(True)
        self.tabs.tabBar().hide()
        self.tabs.setObjectName("settingsPages")
        self.layout_row.addWidget(self.nav)
        self.layout_row.addWidget(self.tabs, 1)
        self.nav.currentRowChanged.connect(self.tabs.setCurrentIndex)
        self.tabs.currentChanged.connect(self.nav.setCurrentRow)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        owner.settings_tabs = self.tabs
        owner.settings_nav = self.nav

    def add_descriptions(self, *widgets: QWidget, when=None, required=None, compact_only=False):
        """Register explanatory text, independently of the active tab or a folded section."""
        for widget in widgets:
            entry = _DescriptionEntry(widget, when, required, compact_only)
            self._descriptions.append(entry)
            entry.sync(self.descriptions_visible)

    def refresh_descriptions(self, *_args):
        for entry in self._descriptions:
            entry.sync(self.descriptions_visible)

    def set_descriptions_visible(self, enabled: bool):
        self.descriptions_visible = bool(enabled)
        self.owner.storage_panel.set_descriptions_visible(self.descriptions_visible)
        self.refresh_descriptions()

    def page(self, title, subtitle, *widgets):
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(4, 0, 12, 16)
        layout.setSpacing(SECTION_GAP)
        self.page_layouts.append(layout)
        header = QVBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(4)
        heading = QLabel(title)
        heading.setProperty("role", "heading")
        self.page_headings.append(heading)
        header.addWidget(heading)
        if subtitle:
            hint = QLabel(subtitle)
            hint.setWordWrap(True)
            hint.setProperty("role", "hint")
            header.addWidget(hint)
            self.add_descriptions(hint)
        layout.addLayout(header)
        for widget in widgets:
            layout.addWidget(widget)
        layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        self.page_titles.append(title)
        self.tabs.addTab(scroll, title)
        self.nav.addItem(title)
        return layout

    def update_layout_mode(self):
        width = self.width() or (self.window().width() if self.window() else 960)
        narrow = width < 660
        very_narrow = width < 520
        preview_stacked = width < 820
        self.nav.setVisible(not narrow)
        self.tabs.tabBar().setVisible(narrow)
        for heading in self.page_headings:
            heading.setVisible(not narrow)
        self.nav.setFixedWidth(156)
        self.layout_row.setSpacing(0 if narrow else SECTION_GAP)
        margins = (2, 4, 8, 12) if narrow else (4, 0, 12, 16)
        for page_layout in self.page_layouts:
            page_layout.setContentsMargins(*margins)
        mode = (narrow, very_narrow, preview_stacked)
        if mode == self._last_mode:
            return
        self._last_mode = mode
        if self._appearance_body_layout is not None and self._appearance_preview is not None:
            self._appearance_body_layout.setDirection(
                QBoxLayout.Direction.TopToBottom if preview_stacked else QBoxLayout.Direction.LeftToRight
            )
            self._appearance_body_layout.setSpacing(12 if preview_stacked else SECTION_GAP)
            self._appearance_body_layout.setStretch(0, 0 if preview_stacked else 1)
            self._appearance_preview.set_stacked(preview_stacked)
            if self._appearance_left is not None:
                self._appearance_body_layout.setAlignment(
                    self._appearance_left,
                    Qt.AlignmentFlag(0) if preview_stacked else Qt.AlignmentFlag.AlignTop,
                )
            self._appearance_body_layout.setAlignment(
                self._appearance_preview,
                Qt.AlignmentFlag(0) if preview_stacked else Qt.AlignmentFlag.AlignTop,
            )
            if (
                self._appearance_notes is not None
                and self._appearance_left_layout is not None
                and self._appearance_card_layout is not None
            ):
                if preview_stacked:
                    self._appearance_left_layout.removeWidget(self._appearance_notes)
                    if self._appearance_card_layout.indexOf(self._appearance_notes) < 0:
                        self._appearance_card_layout.addWidget(self._appearance_notes)
                else:
                    self._appearance_card_layout.removeWidget(self._appearance_notes)
                    if self._appearance_left_layout.indexOf(self._appearance_notes) < 0:
                        self._appearance_left_layout.addWidget(self._appearance_notes)
                self._appearance_notes.setVisible(True)
        label_width = 144 if narrow else 156
        form_labels = set()
        for form_layout in self.tabs.findChildren(QFormLayout):
            stack = very_narrow or (narrow and _form_needs_stack(form_layout))
            if stack:
                form_layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
                form_layout.setVerticalSpacing(6)
                form_layout.setHorizontalSpacing(CONTROL_GAP)
                first_label_seen = False
                for row in range(form_layout.rowCount()):
                    item = form_layout.itemAt(row, QFormLayout.ItemRole.LabelRole)
                    if item and isinstance(item.widget(), QLabel):
                        label = item.widget()
                        form_labels.add(label)
                        label.setMinimumWidth(0)
                        label.setMaximumWidth(16777215)
                        label.setContentsMargins(0, 8 if first_label_seen else 0, 0, 0)
                        label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                        first_label_seen = True
            else:
                form_layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
                form_layout.setHorizontalSpacing(SECTION_GAP)
                form_layout.setVerticalSpacing(ROW_GAP)
                form_layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                for row in range(form_layout.rowCount()):
                    item = form_layout.itemAt(row, QFormLayout.ItemRole.LabelRole)
                    if item and isinstance(item.widget(), QLabel):
                        label = item.widget()
                        form_labels.add(label)
                        label.setFixedWidth(label_width)
                        label.setContentsMargins(0, 0, 0, 0)
        for label in self.tabs.findChildren(QLabel):
            if label.property("settingsRowLabel") and label not in form_labels:
                label.setFixedWidth(120 if very_narrow else label_width)

    def _stop_preview(self):
        if self._appearance_preview is not None:
            self._appearance_preview.stop()

    def _on_tab_changed(self, index: int):
        if self._appearance_index is not None and index != self._appearance_index:
            self._stop_preview()

    def _watch_window(self):
        win = self.window()
        if win is self._watched_window:
            return
        if self._watched_window is not None:
            try:
                self._watched_window.removeEventFilter(self)
            except RuntimeError:
                pass
        self._watched_window = win if (win is not None and win is not self) else None
        if self._watched_window is not None:
            self._watched_window.installEventFilter(self)

    def eventFilter(self, watched, event):
        if watched is self._watched_window:
            kind = event.type()
            if kind == QEvent.Type.Hide:
                self._stop_preview()
            elif kind == QEvent.Type.WindowDeactivate:
                if QApplication.activePopupWidget() is None:
                    self._stop_preview()
            elif kind == QEvent.Type.WindowStateChange and watched.isMinimized():
                self._stop_preview()
        return super().eventFilter(watched, event)

    def changeEvent(self, event):
        super().changeEvent(event)
        kind = event.type()
        if kind == QEvent.Type.ActivationChange and not self.isActiveWindow():
            if QApplication.activePopupWidget() is None:
                self._stop_preview()
        elif kind == QEvent.Type.WindowStateChange and self.isMinimized():
            self._stop_preview()

    def showEvent(self, event):
        super().showEvent(event)
        self._watch_window()
        self._last_mode = None
        self.update_layout_mode()

    def hideEvent(self, event):
        self._stop_preview()
        super().hideEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_layout_mode()


def group(title):
    widget = QGroupBox(title)
    layout = QVBoxLayout(widget)
    layout.setSpacing(ROW_GAP)
    layout.setContentsMargins(*CARD_PADDING)
    return widget, layout


def _release_history_card():
    card, layout = group("更新日志")
    directory = Path(__file__).with_name("assets") / "release_notes"
    installed = Version(__version__)
    files = sorted(directory.glob("*.txt"), key=lambda path: Version(path.stem), reverse=True)
    for path in files:
        version = Version(path.stem)
        if version > installed:
            continue
        entries = path.read_text(encoding="utf-8").splitlines()
        body = QLabel("\n".join("• " + line.removeprefix("- ") for line in entries if line.strip()))
        body.setTextFormat(Qt.TextFormat.PlainText)
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        if version == installed:
            heading = QLabel(f"当前版本 · {version}")
            heading.setProperty("role", "fieldLabel")
            layout.addWidget(heading)
            layout.addWidget(body)
        else:
            layout.addWidget(Disclosure(f"历史版本 · {version}", body))
    return card


def form():
    layout = QFormLayout()
    layout.setHorizontalSpacing(SECTION_GAP)
    layout.setVerticalSpacing(ROW_GAP)
    layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    layout.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    return layout


def move_field(source, target, widget, title):
    row = source.takeRow(widget)
    if row.labelItem and row.labelItem.widget():
        row.labelItem.widget().hide()
        row.labelItem.widget().deleteLater()
    target.addRow(title, widget)


def _adopt(item):
    """Detach a layout taken from the storage panel so it can join a new group."""
    layout = item.layout()
    layout.setParent(None)
    return layout


def build_settings(owner, layout, parts):
    old_groups = parts["groups"]
    for widget in old_groups:
        layout.removeWidget(widget)
        widget.hide()
    pages = SettingsPages(owner)
    owner.settings_pages = pages
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(pages)
    numeric_sources = [parts["number_form"], parts["record_form"], parts["advanced_form"]]

    def numbers(title, keys, folded=False, note=None):
        box, box_layout = group(title if not folded else "")
        if note:
            hint = QLabel(note)
            hint.setWordWrap(True)
            hint.setProperty("role", "hint")
            box_layout.addWidget(hint)
            pages.add_descriptions(hint)
        fields = form()
        box_layout.addLayout(fields)
        for key in keys:
            field = owner.numeric[key]
            source = next(f for f in numeric_sources if f.getWidgetPosition(field)[0] >= 0)
            move_field(source, fields, field, LABELS[key])
            if key in HELP:
                explain(field, HELP[key], fields.labelForField(field))
                if folded:
                    description = QLabel(HELP[key][0])
                    description.setWordWrap(True)
                    description.setProperty("role", "hint")
                    fields.addRow(description)
                    pages.add_descriptions(description)
        return Disclosure(title, box) if folded else box

    def _make_buffer_advice_label():
        label = QLabel()
        label.setWordWrap(True)
        label.setMinimumWidth(0)
        label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        label.setProperty("role", "hint")
        label.hide()
        return label

    highlights_buffer_advice = _make_buffer_advice_label()
    buffer_card_advice = _make_buffer_advice_label()

    highlights = numbers("什么算精彩", ["multikill_min", "multikill_window"])
    highlights.layout().addWidget(highlights_buffer_advice)
    highlights.layout().addWidget(_divider())
    record_death_clips = owner.record_death_clips
    record_death_clips.setText("自动保存普通阵亡片段")
    record_death_clips.setAccessibleName("自动保存普通阵亡片段")
    record_death_clips.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    record_death_clips.setCursor(Qt.CursorShape.PointingHandCursor)
    record_death_clips.show()
    death_save_group = QVBoxLayout()
    death_save_group.setContentsMargins(0, 0, 0, 0)
    death_save_group.setSpacing(4)
    death_save_group.addWidget(record_death_clips)
    death_save_hint = QLabel("未达到连杀门槛时，保存阵亡前后的画面。")
    death_save_hint.setWordWrap(True)
    death_save_hint.setProperty("role", "hint")
    death_save_group.addWidget(death_save_hint)
    explain(
        record_death_clips,
        (
            "普通阵亡指未达到上方连杀门槛的阵亡（可能伴随单杀或未满门槛的击杀）；达到门槛的交战仍按连杀片段保存。",
            "默认开启。关闭后只停止保存新的普通阵亡片段，不影响连杀保存、手动录屏或已有短片。",
        ),
        death_save_hint,
    )
    highlights.layout().addLayout(death_save_group)

    playback = numbers("播放方式", ["max_clips", "max_playback_seconds"])
    selection_budget_label = QLabel()
    selection_budget_label.setWordWrap(True)
    selection_budget_label.setMinimumWidth(0)
    selection_budget_label.setProperty("role", "hint")
    playback.layout().addWidget(selection_budget_label)
    parts["playback"].layout().removeItem(parts["policy_row"])
    playback.layout().addLayout(parts["policy_row"])
    playback.layout().addWidget(_divider())

    play_death_fillers = owner.play_death_fillers
    play_death_fillers.setText("自动回放补播普通阵亡片段")
    play_death_fillers.setAccessibleName("自动回放补播普通阵亡片段")
    play_death_fillers.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    play_death_fillers.setCursor(Qt.CursorShape.PointingHandCursor)
    play_death_fillers.show()
    death_play_group = QVBoxLayout()
    death_play_group.setContentsMargins(0, 0, 0, 0)
    death_play_group.setSpacing(4)
    death_play_group.addWidget(play_death_fillers)
    death_play_hint = QLabel("先播击杀片段，剩余名额和时长用本局阵亡片段补足。")
    death_play_hint.setWordWrap(True)
    death_play_hint.setProperty("role", "hint")
    death_play_group.addWidget(death_play_hint)
    explain(
        play_death_fillers,
        (
            "赛后自动选播始终优先连杀等击杀片段，只在还有剩余段数和总时长时，才用本局的普通阵亡片段补足，不会从上一局借用片段。",
            "默认开启；关闭后自动回放只播击杀类片段，不影响上方保存设置及已保存的片段。",
        ),
        death_play_hint,
    )
    playback.layout().addLayout(death_play_group)

    policy_label = parts["policy_label"]
    parts["playback"].layout().removeWidget(policy_label)
    policy_label.setWordWrap(True)
    policy_label.setMinimumWidth(0)
    policy_label.setProperty("role", "hint")
    policy_divider = _divider()
    playback.layout().addWidget(policy_divider)
    playback.layout().addWidget(policy_label)

    def refresh_selection_budget(*_args):
        selection_budget_label.setText(
            _build_selection_budget_text(
                owner.numeric["max_clips"].value(),
                owner.numeric["max_playback_seconds"].value(),
                owner.numeric["max_clip_seconds"].value(),
            )
        )

    for _budget_key in ("max_clips", "max_playback_seconds", "max_clip_seconds"):
        owner.numeric[_budget_key].valueChanged.connect(refresh_selection_budget)
    refresh_selection_budget()

    def refresh_policy(*_args):
        policy_label.setText(
            _build_policy_text(owner.cfg, owner.numeric["results_skip_delay_seconds"].value())
        )

    owner.numeric["results_skip_delay_seconds"].valueChanged.connect(refresh_policy)
    refresh_policy()

    clip_details = numbers(
        "片段剪辑细节",
        ["highlight_pre_roll", "death_pre_roll", "post_roll", "multikill_max_span", "max_clip_seconds"],
        True,
        "鼠标悬停在名称或数值上、用 Tab 移到数值框，或按 F1，可查看带时间的示例。",
    )
    clip_details_form = clip_details.content.findChild(QFormLayout)
    clip_detail_labels = {
        key: clip_details_form.labelForField(owner.numeric[key])
        for key in ("highlight_pre_roll", "death_pre_roll", "post_roll")
    }
    timing_details = numbers("时机与超时", ["results_skip_delay_seconds", "replay_session_seconds"], True)
    def refresh_buffer_advice(*_args):
        buffer_seconds = owner.numeric["buffer_seconds"].value()
        multikill_window = owner.numeric["multikill_window"].value()
        highlight_pre_roll = owner.numeric["highlight_pre_roll"].value()
        death_pre_roll = owner.numeric["death_pre_roll"].value()
        post_roll = owner.numeric["post_roll"].value()
        multikill_min = owner.numeric["multikill_min"].value()
        text = replay_buffer_advice(
            buffer_seconds,
            multikill_window,
            highlight_pre_roll,
            death_pre_roll,
            post_roll,
            multikill_min,
        ).strip()
        first_window, death_window = replay_buffer_requirements(
            multikill_window,
            highlight_pre_roll,
            death_pre_roll,
            post_roll,
            multikill_min,
        )
        role = "callout" if max(first_window, death_window) > buffer_seconds else "hint"
        for label in (highlights_buffer_advice, buffer_card_advice):
            label.setText(text)
            if label.property("role") != role:
                set_surface_role(label, role)
            else:
                label.updateGeometry()
        pages.refresh_descriptions()
        clip_details.button.setToolTip(f"<p>{escape(text)}</p>" if text else "")
        for key, field_label in clip_detail_labels.items():
            editor = owner.numeric[key]
            paragraphs = (*HELP[key], text) if text else HELP[key]
            explain(editor, paragraphs, field_label)
            wrapper = editor.parentWidget()
            if wrapper is not None and hasattr(wrapper, "slider"):
                wrapper.setToolTip(editor.toolTip())
                wrapper.slider.setToolTip(editor.toolTip())
                wrapper.slider.setWhatsThis(editor.whatsThis())
                wrapper.slider.setAccessibleDescription(editor.accessibleDescription())

    for _advice_key in (
        "buffer_seconds",
        "multikill_window",
        "highlight_pre_roll",
        "death_pre_roll",
        "post_roll",
        "multikill_min",
    ):
        owner.numeric[_advice_key].valueChanged.connect(refresh_buffer_advice)
    for advice in (highlights_buffer_advice, buffer_card_advice):
        pages.add_descriptions(advice, when=lambda label=advice: bool(label.text()),
                               required=lambda label=advice: label.property("role") == "callout")
    refresh_buffer_advice()

    pages.page("精彩回放", "决定哪些片段进入回放，以及回放播放多久。", highlights, playback,
               clip_details, timing_details)

    # StoragePanel remains the owner of its asynchronous actions and configuration.
    # Its items are located by identity, so host-added rows do not shift this layout.
    storage = owner.storage_panel
    storage.setTitle("")
    storage.setProperty("settingsContainer", True)
    storage.setFlat(True)
    storage_layout = storage.layout()
    storage_layout.setContentsMargins(0, 0, 0, 0)
    storage_layout.setSpacing(SECTION_GAP)
    storage_items = [storage_layout.takeAt(0) for _ in range(storage_layout.count())]

    def contains(container, widget):
        if container is None or widget is None:
            return False
        for index in range(container.count()):
            child = container.itemAt(index)
            if child.widget() is not None and (child.widget() is widget or child.widget().isAncestorOf(widget)):
                return True
            if contains(child.layout(), widget):
                return True
        return False

    def detach(container, widget):
        for index in range(container.count() if container is not None else 0):
            child = container.itemAt(index)
            if child.widget() is widget:
                container.takeAt(index)
                return True
            if detach(child.layout(), widget):
                return True
        return False

    manage = getattr(storage, "manage_button", None)
    policy = getattr(storage, "retention_policy", None)
    form_index = next(i for i, item in enumerate(storage_items) if contains(item.layout(), storage.save_path))
    sync_index = next(i for i, item in enumerate(storage_items) if contains(item.layout(), storage.read_button))
    folder_label = next(iter(getattr(storage, "folder_labels", {}).values()), None)
    folders_index = next((i for i, item in enumerate(storage_items) if contains(item.layout(), folder_label)),
                         len(storage_items))
    old_form = storage_items[form_index].layout()
    if manage is not None:
        for item in storage_items:
            if detach(item.layout(), manage):
                break

    locations, locations_layout = group("保存位置")
    locations_form = form()
    locations_layout.addLayout(locations_form)
    move_field(old_form, locations_form, storage.save_path.parentWidget(), "录像文件夹")
    move_field(old_form, locations_form, storage.favorite_path.parentWidget(), "收藏文件夹")
    storage.actual.setProperty("role", "hint")
    locations_layout.addWidget(storage.actual)
    location_note = getattr(storage, "location_note", None)
    if location_note is not None:
        location_note.setProperty("role", "hint")
        locations_layout.addWidget(location_note)
        pages.add_descriptions(location_note)
    storage_layout.addWidget(locations)

    auto_fav_multikill = owner.auto_favorite_multikill
    auto_fav_min_kills = owner.auto_favorite_min_kills
    auto_fav_manual = owner.auto_favorite_manual

    auto_fav_card, auto_fav_layout = group("自动收藏")
    auto_fav_intro = QLabel(
        "新片段完成后，命中以下任一条件即自动保存收藏副本到上方收藏文件夹"
        "（不受自动清理影响；两条规则独立，同一片段仅收藏一次）。"
    )
    auto_fav_intro.setWordWrap(True)
    auto_fav_intro.setProperty("role", "hint")
    auto_fav_layout.addWidget(auto_fav_intro)

    auto_fav_multikill.setText("按击杀数收藏")
    auto_fav_multikill.setAccessibleName("按击杀数收藏")
    auto_fav_multikill.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    auto_fav_multikill.setCursor(Qt.CursorShape.PointingHandCursor)
    auto_fav_multikill.show()
    explain(
        auto_fav_multikill,
        (
            "按保存片段内识别到的击杀总数判断，不要求连续击杀。",
            "包含所设门槛本身：例如设为 3 杀时，片段内识别到 3 杀及以上的片段都会自动保存收藏副本。",
        ),
    )
    auto_fav_layout.addWidget(auto_fav_multikill)

    from .setting_controls import SettingsWheelGuard, SliderNumberField
    auto_fav_wheel_guard = SettingsWheelGuard(auto_fav_card)
    auto_fav_min_kills.setSuffix(" 杀")
    auto_fav_min_kills.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    auto_fav_min_kills.installEventFilter(auto_fav_wheel_guard)
    auto_fav_min_kills.show()

    auto_fav_min_kills_field = SliderNumberField(auto_fav_min_kills, "至少击杀")
    auto_fav_min_kills.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    auto_fav_kills_form = form()
    auto_fav_kills_form.addRow("至少击杀", auto_fav_min_kills_field)
    auto_fav_kills_label = auto_fav_kills_form.labelForField(auto_fav_min_kills_field)
    kills_help = (
        "按保存片段内识别到的击杀总数判断（含本数），不必为连续击杀。",
        "例如设为 3 杀时，3 杀及以上的片段完成后自动保存一份收藏副本；关闭上方开关时仅禁用此门槛。",
    )
    explain(auto_fav_min_kills, kills_help, auto_fav_kills_label)
    auto_fav_min_kills_field.setToolTip(auto_fav_min_kills.toolTip())
    auto_fav_min_kills_field.slider.setToolTip(auto_fav_min_kills.toolTip())
    auto_fav_min_kills_field.slider.setWhatsThis(auto_fav_min_kills.whatsThis())
    auto_fav_min_kills_field.slider.setAccessibleDescription(auto_fav_min_kills.accessibleDescription())
    help_filter = auto_fav_min_kills.findChild(QObject, "focusHelp")
    if help_filter is not None:
        auto_fav_min_kills_field.slider.installEventFilter(help_filter)
    auto_fav_layout.addLayout(auto_fav_kills_form)

    auto_fav_kills_hint = QLabel()
    auto_fav_kills_hint.setWordWrap(True)
    auto_fav_kills_hint.setProperty("role", "hint")
    auto_fav_layout.addWidget(auto_fav_kills_hint)

    auto_fav_divider = QFrame()
    auto_fav_divider.setFrameShape(QFrame.Shape.NoFrame)
    auto_fav_divider.setFixedHeight(1)
    auto_fav_divider.setProperty("role", "divider")
    auto_fav_layout.addWidget(auto_fav_divider)

    auto_fav_manual.setText("收藏 Switch 手动录屏")
    auto_fav_manual.setAccessibleName("收藏 Switch 手动录屏")
    auto_fav_manual.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    auto_fav_manual.setCursor(Qt.CursorShape.PointingHandCursor)
    auto_fav_manual.show()
    explain(
        auto_fav_manual,
        (
            "仅针对长按 Switch 拍摄键录制的手动视频，短按拍摄键生成的是截图，不会触发。",
            "最多回溯过去 30 秒，若前面已有一次长按则会从上次长按处截断；可用缓冲不足 30 秒时按实际时长标注。",
            "与“按击杀数收藏”相互独立；同一片段同时命中时仅保存一份收藏副本。",
        ),
    )
    auto_fav_layout.addWidget(auto_fav_manual)

    auto_fav_manual_hint = QLabel(
        "长按 Switch 拍摄键录制的视频（最多过去 30 秒，遇上次长按截断；短按截图不触发，缓冲不足按实际时长标注）。"
    )
    auto_fav_manual_hint.setWordWrap(True)
    auto_fav_manual_hint.setProperty("role", "hint")
    auto_fav_layout.addWidget(auto_fav_manual_hint)

    def sync_auto_favorites(*_args):
        enabled = auto_fav_multikill.isChecked()
        auto_fav_min_kills.setEnabled(enabled)
        if auto_fav_kills_label is not None:
            auto_fav_kills_label.setEnabled(enabled)
        auto_fav_min_kills_field.sync()
        auto_fav_kills_hint.setText(
            "按片段内识别到的击杀数判断（含本数，如 3 杀即收藏 3 杀及以上片段）。"
            if enabled
            else "已关闭按击杀数收藏；重新开启后按此门槛（含本数）触发。"
        )

    auto_fav_multikill.toggled.connect(sync_auto_favorites)
    sync_auto_favorites()
    storage_layout.addWidget(auto_fav_card)

    limits, limits_layout = group("自动清理规则")
    limits_form = form()
    limits_layout.addLayout(limits_form)
    if policy is not None and old_form.getWidgetPosition(policy)[0] >= 0:
        move_field(old_form, limits_form, policy, "清理顺序")
        if not policy.toolTip():
            explain(policy, ("超出下面任一上限时，决定先清理什么。",
                             "按最早对局：从最早的对局开始清理。",
                             "容量超限时优先旧整局：容量超出上限时，优先清理较早的整局录像。",
                             "收藏副本不会被自动清理。"), limits_form.labelForField(policy))
    for widget, title in ((storage.matches, "保留最近局数"), (storage.gigabytes, "空间上限（0 为不限）"),
                          (storage.days, "保留天数（0 为不限）")):
        move_field(old_form, limits_form, widget, title)
    explain(
        storage.matches,
        ("超过设定局数时从较早的对局开始清理。天数或容量先达到上限时，实际保留的局数可能更少。右侧可输入精确值。",),
        limits_form.labelForField(storage.matches),
    )
    explain(
        storage.gigabytes,
        (
            "设为 0 表示不限容量；拖动滑块可快速选择，也可在右侧直接输入小数（如 12.5 GB）或更大上限。",
            "超出容量上限时按上方清理顺序释放旧缓存，收藏副本始终保留。",
        ),
        limits_form.labelForField(storage.gigabytes),
    )
    explain(
        storage.days,
        (
            "设为 0 表示不限天数；拖动滑块可快速选择常见天数，右侧输入框支持精确输入。",
            "超过保留天数的旧对局缓存会被自动清理，收藏副本始终保留。",
        ),
        limits_form.labelForField(storage.days),
    )
    storage.retention_note.setProperty("role", "hint")
    limits_layout.addWidget(storage.retention_note)
    storage.message.setProperty("role", "hint")
    limits_layout.addWidget(storage.message)
    storage_layout.addWidget(limits)

    if manage is not None:
        manual, manual_layout = group("手动管理")
        manual_hint = QLabel("随时查看各类录像的占用，自行挑选要删除的内容；与上方自动清理规则相互独立。")
        manual_hint.setWordWrap(True)
        manual_hint.setProperty("role", "hint")
        manual_layout.addWidget(manual_hint)
        pages.add_descriptions(manual_hint)
        manual_row = QHBoxLayout()
        manual_row.addWidget(manage)
        manual_row.addStretch()
        manual_layout.addLayout(manual_row)
        storage_layout.addWidget(manual)

    # Remaining host items keep their former grouping: sync notes before the
    # folder list, cache details from the folder list onwards.
    sync, sync_layout = group("")
    cache, cache_layout = group("")
    cache_layout.addWidget(owner.cleanup_merged_cache)
    sync_layout.addLayout(_adopt(storage_items[sync_index]))
    cache_widgets, cache_layouts = [], []
    placed_widgets = tuple(w for w in (storage.actual, location_note, storage.retention_note, storage.message, manage) if w is not None)
    for index, item in enumerate(storage_items):
        if index in (form_index, sync_index) or item.spacerItem() is not None:
            continue
        widget = item.widget()
        if widget is not None and any(widget is placed for placed in placed_widgets):
            continue
        if index >= folders_index:
            (cache_widgets if widget is not None else cache_layouts).append(item)
        elif widget is not None:
            sync_layout.addWidget(widget)
        else:
            sync_layout.addLayout(_adopt(item))
    for item in cache_widgets:
        cache_layout.addWidget(item.widget())
    for item in cache_layouts:
        cache_layout.addLayout(_adopt(item))

    full = parts["full_recording"]
    full.setTitle("整局录制（可选，默认关闭）")
    full.setVisible(True)
    full_limits = numbers("整局安全上限", ["full_record_max_seconds", "full_record_results_timeout_seconds"], True)
    full.layout().addWidget(full_limits)
    full.layout().removeItem(parts["record_form"])
    # The explanation is readable before the box is checked; FULL_RECORDING_HELP is host-owned.
    from .config import FULL_RECORDING_BRIEF, FULL_RECORDING_HELP
    record_detail = parts["record_hint"]
    record_detail.setText(FULL_RECORDING_HELP)
    record_detail.setWordWrap(True)
    record_detail.setProperty("role", "hint")
    full.layout().removeWidget(record_detail)
    full_box = full.layout()
    checkbox_index = full_box.indexOf(owner.record_full_matches)
    if isinstance(full_box, QBoxLayout):
        full_box.insertWidget(checkbox_index + 1 if checkbox_index >= 0 else 0, record_detail)
    else:
        full_box.addWidget(record_detail)
    # This warning also matters before users decide to enable per-match recording.
    record_warning = QLabel(FULL_RECORDING_BRIEF)
    record_warning.setWordWrap(True)
    record_warning.setProperty("role", "hint")
    full_box.insertWidget(full_box.indexOf(record_detail) + 1, record_warning)
    pages.add_descriptions(record_detail)
    pages.add_descriptions(record_warning, compact_only=True)
    explain(owner.record_full_matches, FULL_RECORDING_HELP)
    def record_visibility(enabled):
        enabled = bool(enabled)
        owner.full_record_end.setVisible(enabled)
        owner.full_record_status.setVisible(enabled)
        full_limits.setVisible(enabled)
    owner.record_full_matches.toggled.connect(record_visibility)
    record_visibility(owner.record_full_matches.isChecked())
    storage_layout.addWidget(full)
    storage_layout.addWidget(Disclosure("手动同步 OBS · 立即执行", sync))
    storage_layout.addWidget(Disclosure("各类录像存放位置与原始缓存", cache))
    storage.show()
    pages.page("录像与空间", "选择保存位置与自动收藏规则、设定自动清理或手动管理空间，也可额外保留完整比赛。", storage)

    appearance = parts["appearance"]
    appearance.setTitle("")
    appearance.setProperty("settingsContainer", True)
    appearance.setFlat(True)
    appearance.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    appearance.setMinimumWidth(0)
    appearance.show()
    audio = parts["playback"]
    audio.setTitle("换场时的短音效")
    # Move the animation switch out of the audio group and conditional details out of the primary layer.
    color_form = appearance.layout()
    color_form.setContentsMargins(0, 0, 0, 0)
    color_form.insertRow(1, owner.playback_options["transitions_enabled"])
    color_hint = QLabel("转场动画与等待画面共用这套配色，随机轮换会在每次回放时自动切换。")
    color_hint.setWordWrap(True)
    color_hint.setProperty("role", "hint")

    owner.transition_hint.setWordWrap(True)
    owner.transition_hint.setProperty("role", "hint")

    appearance_notes = QWidget()
    appearance_notes_layout = QVBoxLayout(appearance_notes)
    appearance_notes_layout.setContentsMargins(0, 0, 0, 0)
    appearance_notes_layout.setSpacing(6)
    appearance_notes_layout.addWidget(color_hint)
    appearance_notes_layout.addWidget(owner.transition_hint)

    appearance_left = QWidget()
    appearance_left.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    appearance_left_layout = QVBoxLayout(appearance_left)
    appearance_left_layout.setContentsMargins(0, 0, 0, 0)
    appearance_left_layout.setSpacing(ROW_GAP)
    appearance_left_layout.addWidget(appearance)
    appearance_left_layout.addWidget(appearance_notes)

    from .appearance_preview import AppearancePreview
    appearance_card, appearance_card_layout = group("直播回放画面")
    appearance_body = QBoxLayout(QBoxLayout.Direction.LeftToRight)
    appearance_body.setContentsMargins(0, 0, 0, 0)
    appearance_body.setSpacing(SECTION_GAP)
    appearance_preview = AppearancePreview(
        owner.replay_badge,
        owner.playback_options["transitions_enabled"],
        owner.color_mode,
        owner.color_theme,
    )
    appearance_body.addWidget(appearance_left, 1, Qt.AlignmentFlag.AlignTop)
    appearance_body.addWidget(appearance_preview, 0, Qt.AlignmentFlag.AlignTop)
    appearance_card_layout.addLayout(appearance_body)
    pages._appearance_card_layout = appearance_card_layout
    pages._appearance_body_layout = appearance_body
    pages._appearance_left = appearance_left
    pages._appearance_left_layout = appearance_left_layout
    pages._appearance_notes = appearance_notes
    pages._appearance_preview = appearance_preview
    owner.appearance_preview = appearance_preview
    transitions = owner.playback_options["transitions_enabled"]
    pages.add_descriptions(owner.transition_hint, when=transitions.isChecked)
    transitions.toggled.connect(pages.refresh_descriptions)
    sound_details, sound_layout = group("")
    source_form = form()
    sound_source_row = QHBoxLayout()
    sound_source_row.setSpacing(CONTROL_GAP)
    sound_source_row.addWidget(owner.sound_source)
    sound_source_row.addWidget(owner.sound_preview)
    sound_source_row.addStretch()
    source_form.addRow("转场音效来源", sound_source_row)
    audio.layout().addLayout(source_form)
    audio.layout().addWidget(owner.sound_preview_status)
    sound_layout.addWidget(owner.sound_monitor)
    duck = form()
    move_field(parts["advanced_form"], duck, owner.numeric["duck_multiplier"], LABELS["duck_multiplier"])
    sound_layout.addLayout(duck)
    audio.layout().addWidget(Disclosure("本机监听与游戏音量", sound_details))
    audio.show()
    from .analysis_visual_controls import AnalysisVisualControls
    analysis_card, analysis_layout = group("对战分析室 · 轨迹与动效")
    owner.analysis_visual_controls = AnalysisVisualControls()
    owner.analysis_visual_controls.load(owner.cfg)
    analysis_layout.addWidget(owner.analysis_visual_controls)
    from .settings_interface_colors import ArtworkControls, InterfaceColorControls
    interface_card, interface_layout = group("软件外观")
    owner.interface_color_controls = InterfaceColorControls()
    owner.interface_color_controls.load(owner.cfg)
    interface_layout.addWidget(owner.interface_color_controls)
    pack_card, pack_layout = group("美化包")
    owner.artwork_pack_controls = ArtworkControls()
    owner.artwork_pack_controls.load(owner.cfg)
    pack_layout.addWidget(owner.artwork_pack_controls)
    sidebar_card, sidebar_layout = group("侧栏图片")
    owner.sidebar_artwork_controls = ArtworkControls(sidebar=True)
    owner.sidebar_artwork_controls.load(owner.cfg)
    sidebar_layout.addWidget(owner.sidebar_artwork_controls)
    owner.artwork_pack_controls.path_changed.connect(owner._refresh_sound_sources)
    owner._refresh_sound_sources(owner.cfg)
    pages.page("画面与声音", "调整软件外观、直播回放的画面与声音，以及对战分析室的动效。",
               interface_card, pack_card, sidebar_card, appearance_card, audio, parts["waiting_sound"], analysis_card)
    pages._appearance_index = pages.tabs.count() - 1

    connection, connection_layout = group("连接")
    connection_form = form()
    connection_layout.addLayout(connection_form)
    move_field(parts["connection_form"], connection_form, owner.password_panel, "OBS 密码")
    owner.connection_form = connection_form  # Test-connection button is attached by MainWindow after construction.
    ws_hint = QLabel("在 OBS「工具 → WebSocket 服务器设置」中开启服务器并保留身份验证，复制密码即可连接。")
    ws_hint.setWordWrap(True)
    ws_hint.setProperty("role", "hint")
    connection_layout.addWidget(ws_hint)
    address, address_layout = group("")
    address_form = form()
    address_layout.addLayout(address_form)
    for field, title in ((owner.host, "本机地址"), (owner.port, "WebSocket 端口")):
        move_field(parts["connection_form"], address_form, field, title)
    mapping, mapping_layout = group("")
    mapping_form = form()
    mapping_layout.addLayout(mapping_form)
    for key, title in (("source_name", "游戏画面来源"), ("live_scene", "实时场景"),
                       ("replay_scene", "回放场景"), ("media_input", "回放媒体源"), ("overlay_input", "墨汁转场源")):
        field = owner.mapping[key]
        field.setMinimumWidth(160)
        field.setMinimumContentsLength(10)
        move_field(parts["connection_form"], mapping_form, field, title)
    move_field(parts["connection_form"], mapping_form, parts["audio_row"], "回放时降音的游戏音源")
    pages.page("OBS 连接", "通常由配置向导完成。更换设备或场景后，可重新运行向导。", connection,
               Disclosure("连接地址", address), Disclosure("场景与来源 · 向导维护", mapping))

    diagnostics, diagnostics_layout = group("诊断与日志")
    diagnostics_hint = QLabel(
        "遇到识别异常或连接问题时，可按对局范围打包导出运行日志（默认最近 3 场，也可复选指定场次或附带一般运行事件）；"
        "始终随附脱敏配置与软件版本，绝不含录像或截图。"
    )
    diagnostics_hint.setWordWrap(True)
    diagnostics_hint.setProperty("role", "hint")
    diagnostics_layout.addWidget(diagnostics_hint)
    diagnostics_row = QHBoxLayout()
    diagnostics_row.setContentsMargins(0, 0, 0, 0)
    diagnostics_row.setSpacing(CONTROL_GAP)
    diagnostics_layout.addLayout(diagnostics_row)
    owner.diagnostics_page_layout = diagnostics_row

    buffer_card, buffer_layout = group("OBS 回放缓存")
    buffer_form = form()
    buffer_layout.addLayout(buffer_form)
    move_field(parts["advanced_form"], buffer_form, owner.numeric["buffer_seconds"], LABELS["buffer_seconds"])
    owner.numeric["buffer_seconds"].setToolTip("缓冲长度以自动读回 OBS 实测核验为准；修改后可通过向导或启用自动同步核对。")
    buffer_layout.addWidget(_divider())
    sync_obs_buffer = owner.sync_obs_buffer
    sync_obs_buffer.show()
    sync_buffer_group = QVBoxLayout()
    sync_buffer_group.setContentsMargins(0, 0, 0, 0)
    sync_buffer_group.setSpacing(4)
    sync_buffer_group.addWidget(sync_obs_buffer)
    sync_buffer_hint = QLabel(
        "默认开启。允许配置向导“自动准备”和启用自动模式时把 OBS 回放缓存自动同步为上方秒数；"
        "关闭后不会修改 OBS 缓冲设置，但仍会自动读回核验实际秒数是否一致。"
    )
    sync_buffer_hint.setWordWrap(True)
    sync_buffer_hint.setProperty("role", "hint")
    sync_buffer_group.addWidget(sync_buffer_hint)
    explain(
        sync_obs_buffer,
        (
            "开启后，向导“自动准备”及启用自动模式时会自动把 OBS 回放缓冲设为上方秒数并读回核验。",
            "关闭后不会写入 OBS 缓冲设置，但系统仍会自动读回 OBS 实际缓冲长度进行核验（不依赖人工勾选）。",
        ),
        sync_buffer_hint,
    )
    buffer_layout.addLayout(sync_buffer_group)
    buffer_hint = QLabel(
        "缓冲是否一致以自动读回 OBS 实测结果为准。关闭自动同步时，请在 OBS「设置 → 输出 → 回放缓存」手动改好后重新核验。"
    )
    buffer_hint.setWordWrap(True)
    buffer_hint.setProperty("role", "hint")
    buffer_layout.addWidget(buffer_hint)
    buffer_layout.addWidget(buffer_card_advice)

    safety, safety_layout = group("运行安全")
    safety_group = QVBoxLayout()
    safety_group.setContentsMargins(0, 0, 0, 0)
    safety_group.setSpacing(4)
    safety_group.addWidget(owner.verified["allow_streaming"])
    safety_hint = QLabel(
        "默认关闭。关闭时，OBS 正在直播则不允许启用自动模式；若已在自动运行中开始直播，也会自动退出自动控制以防误切直播画面。"
        "开启后允许直播期间自动接管回放，但助手不会代替你在 OBS 开始或停止直播。"
    )
    safety_hint.setWordWrap(True)
    safety_hint.setProperty("role", "hint")
    safety_group.addWidget(safety_hint)
    safety_warning = QLabel("直播期间会自动切换回放和游戏场景。")
    safety_warning.setWordWrap(True)
    safety_warning.setProperty("role", "hint")
    safety_group.addWidget(safety_warning)
    pages.add_descriptions(safety_hint)
    pages.add_descriptions(safety_warning, when=owner.verified["allow_streaming"].isChecked, compact_only=True)
    owner.verified["allow_streaming"].toggled.connect(pages.refresh_descriptions)
    explain(
        owner.verified["allow_streaming"],
        (
            "默认关闭：直播期间禁止自动接管；若自动模式已开启时你在 OBS 点击开始直播，助手也会自动退出自动模式。",
            "开启后仅允许直播中自动切换回放与返回游戏，不会代替你开播或停播。",
        ),
        safety_hint,
    )
    safety_layout.addLayout(safety_group)

    manual_box, manual_box_layout = group("")
    manual_text = QLabel(
        "如因 OBS 版本限制或忙碌需手动核对与修复，可按以下菜单位置操作：\n"
        "• WebSocket 连接：OBS「工具 → WebSocket 服务器设置」开启服务器并保留认证。\n"
        "• 录像路径与回放缓存：OBS「设置 → 输出 → 录像路径 / 回放缓存」核对目录与秒数（普通录像与缓冲共用初次落盘目录；首次启用缓冲后需重启 OBS）。\n"
        "• 回退守护脚本：OBS「工具 → 脚本 → ＋」添加向导生成的 Lua 文件（替换旧版前先移除旧条目）。"
    )
    manual_text.setWordWrap(True)
    manual_text.setProperty("role", "hint")
    manual_box_layout.addWidget(manual_text)
    manual_guide = Disclosure("手动核对与修复说明", manual_box)
    manual_guide.setProperty("readOnlyInfo", True)

    debug_tools, debug_tool_layout = group("高级排障工具")
    debug_tools_hint = QLabel("用于校准识别模板或重新同步输入时间；日常使用无需操作。")
    debug_tools_hint.setWordWrap(True)
    debug_tools_hint.setProperty("role", "hint")
    debug_tool_layout.addWidget(debug_tools_hint)
    owner.advanced_page_layout = debug_tool_layout

    from .sampling_controls import SamplingControls
    from .battle_profile import recommendation_text
    sampling_card, sampling_layout = group("战况采样")
    owner.sampling_controls = SamplingControls()
    owner.sampling_controls.set_mode(owner.cfg.effective_sampling_mode)
    owner.sampling_controls.set_recommendation(recommendation_text())
    sampling_layout.addWidget(owner.sampling_controls)
    battle_samples_card, battle_samples_layout = group("识别排障")
    collect_battle_samples = owner.collect_battle_samples
    collect_battle_samples.show()
    battle_samples_group = QVBoxLayout()
    battle_samples_group.setContentsMargins(0, 0, 0, 0)
    battle_samples_group.setSpacing(4)
    battle_samples_group.addWidget(collect_battle_samples)
    battle_samples_hint = QLabel("保存少量游戏画面，供排查识别问题。")
    battle_samples_hint.setWordWrap(True)
    battle_samples_hint.setProperty("role", "hint")
    battle_samples_group.addWidget(battle_samples_hint)
    explain(collect_battle_samples, "保存设置后，下次连接时进入调试模式，样本仅保存在本机。", battle_samples_hint)
    battle_samples_layout.addLayout(battle_samples_group)
    owner.sample_debug_note = QLabel()
    owner.sample_debug_note.setWordWrap(True)
    owner.sample_debug_note.setProperty("role", "hint")
    battle_samples_layout.addWidget(owner.sample_debug_note)
    collect_battle_samples.toggled.connect(owner._refresh_sample_debug_note)
    owner._refresh_sample_debug_note()
    battle_samples_actions = QHBoxLayout()
    battle_samples_actions.setContentsMargins(0, 0, 0, 0)
    battle_samples_actions.setSpacing(CONTROL_GAP)
    open_battle_samples = owner.open_battle_samples_button
    open_battle_samples.show()
    explain(
        open_battle_samples,
        "查看已保存的本机调试样本。",
    )
    battle_samples_actions.addWidget(open_battle_samples)
    battle_samples_actions.addStretch(1)
    battle_samples_layout.addLayout(battle_samples_actions)
    battle_samples_status = QLabel()
    battle_samples_status.setWordWrap(True)
    battle_samples_status.setProperty("role", "statusBar")
    battle_samples_status.hide()
    battle_samples_layout.addWidget(battle_samples_status)
    owner.battle_samples_status = battle_samples_status
    owner.data_dir.textChanged.connect(lambda _text: (battle_samples_status.clear(), battle_samples_status.hide()))

    checks = parts["checks"]
    checks.setTitle("")
    checks.show()
    parts["guard_hint"].setProperty("role", "hint")
    checks_disclosure = Disclosure("向导检查项 · 手动确认", checks)

    technical = parts["advanced"]
    technical.setTitle("")
    technical.show()
    for key in ("capture_width", "sample_fps"):
        label = parts["advanced_form"].labelForField(owner.numeric[key])
        if label is not None:
            label.setText(LABELS[key])
    for field, title in ((owner.data_dir, "内部索引文件夹"), (owner.calibration_path, "校准文件位置")):
        label = parts["advanced_form"].labelForField(field)
        if label is not None:
            label.setText(title)
    technical_disclosure = Disclosure("识别采样与内部路径", technical)

    pages.page(
        "维护与排障",
        "调整识别频率、核对 OBS 缓冲，或使用诊断工具排查问题。",
        sampling_card,
        battle_samples_card,
        diagnostics,
        buffer_card,
        safety,
        manual_guide,
        debug_tools,
        checks_disclosure,
        technical_disclosure,
    )

    about_brand_card, about_brand_layout = group("")
    from .branding import BrandLockup
    lockup_row = QHBoxLayout()
    lockup_row.addWidget(BrandLockup())
    lockup_row.addStretch(1)
    byline = QLabel("by 九霄不乐")
    byline.setProperty("role", "hint")
    lockup_row.addWidget(byline)
    pages.github_project = QPushButton()
    pages.github_project.setProperty("role", "quiet")
    pages.github_project.setIcon(QIcon(str(Path(__file__).parent / "assets" / "ui" / "github.svg")))
    pages.github_project.setIconSize(QSize(16, 16))
    pages.github_project.setAccessibleName("在 GitHub 打开 SplaReplay 项目")
    pages.github_project.setToolTip("GitHub · Kyusho9/SplaReplay")
    pages.github_project.setCursor(Qt.CursorShape.PointingHandCursor)
    lockup_row.addWidget(pages.github_project)
    about_brand_layout.addLayout(lockup_row)
    about_summary = QLabel("为《斯普拉遁 3》保存精彩回放，复盘每一次交手。")
    about_summary.setProperty("role", "hint")
    about_summary.setWordWrap(True)
    about_brand_layout.addWidget(about_summary)

    about_update_card, about_update_layout = group("")
    version_row = QHBoxLayout()
    version_title = QLabel(f"版本 {__version__}")
    version_title.setProperty("role", "subtitle")
    version_row.addWidget(version_title)
    version_row.addStretch(1)
    pages.update_action = QPushButton("检查更新")
    pages.update_action.setCursor(Qt.CursorShape.PointingHandCursor)
    version_row.addWidget(pages.update_action)
    about_update_layout.addLayout(version_row)

    update_detail = QLabel()
    update_detail.setWordWrap(True)
    update_detail.setProperty("role", "hint")
    about_update_layout.addWidget(update_detail)
    pages.update_detail = update_detail
    pages.previous_update = QLabel()
    pages.previous_update.setTextFormat(Qt.TextFormat.PlainText)
    pages.previous_update.setWordWrap(True)
    pages.previous_update.setProperty("role", "hint")
    pages.previous_update.hide()
    about_update_layout.addWidget(pages.previous_update)
    pages.update_progress = QProgressBar()
    pages.update_progress.setAccessibleName("更新进度")
    pages.update_progress.hide()
    about_update_layout.addWidget(pages.update_progress)
    pages.page("关于", "", about_brand_card, about_update_card, _release_history_card())
    pages.about_index = pages.tabs.count() - 1

    # Reveal only controls relevant to the selected option; values are never reset.
    owner.color_mode.currentIndexChanged.connect(lambda: color_form.setRowVisible(owner.color_theme, owner.color_mode.currentData() == "fixed"))
    color_form.setRowVisible(owner.color_theme, owner.color_mode.currentData() == "fixed")
    def audio_visibility(*_args):
        for i in range(parts["music_row"].count()):
            item = parts["music_row"].itemAt(i)
            if item.widget():
                item.widget().setVisible(owner.waiting_audio.currentData() == "file")
    owner.waiting_audio.currentIndexChanged.connect(audio_visibility)
    audio_visibility()
    def sample_rate_visibility(mode):
        parts["advanced_form"].setRowVisible(owner.numeric["sample_fps"], mode == "custom")
    owner.sampling_controls.modeChanged.connect(sample_rate_visibility)
    sample_rate_visibility(owner.sampling_controls.mode())
    def refresh_draft():
        owner.interface_color_controls.sync_from_controls()
        owner.sidebar_artwork_controls.sync_visibility()
        owner.analysis_visual_controls.sync_visibility()
        owner.sampling_controls.set_mode(owner.sampling_controls.mode())
        sample_rate_visibility(owner.sampling_controls.mode())
        record_visibility(owner.record_full_matches.isChecked())
        sync_auto_favorites()
        owner._refresh_sample_debug_note()
        color_form.setRowVisible(owner.color_theme, owner.color_mode.currentData() == "fixed")
        audio_visibility()
        refresh_selection_budget()
        refresh_policy()
        refresh_buffer_advice()
        storage._refresh_folders()
        appearance_preview.sync_from_controls(animate=False)
    owner._refresh_settings_visibility = refresh_draft
    pages.add_descriptions(
        death_save_hint, selection_budget_label, death_play_hint, policy_divider, policy_label,
        auto_fav_intro, auto_fav_kills_hint, auto_fav_manual_hint, appearance_notes, parts["waiting_hint"],
        owner.analysis_visual_controls.preset_description, ws_hint, diagnostics_hint, sync_buffer_hint,
        buffer_hint, debug_tools_hint, owner.sampling_controls.description, battle_samples_hint,
        parts["guard_hint"], about_summary,
    )
    pages.set_descriptions_visible(owner.cfg.show_setting_descriptions)
    pages.nav.setCurrentRow(0)
    return pages
