"""Small Chinese Qt interface. OBS and image work stays off the GUI thread."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import sys
import threading
import time

import numpy as np
from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QThread, QTimer, QUrl, Signal, QSignalBlocker
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFileDialog,
    QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPushButton, QScrollArea, QSizePolicy, QStyle, QStyleOption, QTabWidget, QToolButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)


from .image_files import read_image
from .learned_vision import LearnedAdapter
from .platform_labels import CREDENTIAL_STORE
from .audio_sources import parse_live_audio_inputs
from .choice_controls import ChoiceComboBox as QComboBox
from .config import AUTO_FAVORITE_MAX_KILLS, FULL_RECORD_END_LABELS, PREFERRED_SETTING_MAX
from .visual_themes import THEMES
from .monitor_presenter import score_rows, clip_status_label, calibration_coverage
from .match_history import MediaTarget, OverviewView, event_only_title, match_report, merge_events, recent_ids, record_breakdown
from .overview_widgets import OverviewTable
from .password_panel import PasswordPanel
from .input_widgets import ClickSpinBox as QSpinBox, ClickDoubleSpinBox as QDoubleSpinBox


MODE_NAMES = {
    "observe": "只识别画面", "observation": "只识别画面", "auto": "自动运行",
    "automatic": "自动运行", "replaying": "正在回放", "replay": "正在回放",
    "paused": "人工接管／暂停", "pause": "人工接管／暂停",
    "fault": "故障回退", "degraded": "故障回退", "stopped": "已停止",
}
PHASE_NAMES = {
    "unknown": "未知", "lobby": "局前／大厅", "active": "对局中",
    "in_match": "对局中", "ended": "本局已结束", "starting": "下一局开场",
    "match_start": "下一局开场", "match_active": "对局中", "match_end": "本局已结束",
}
EVENT_NAMES = {"death": "本人死亡", "kill": "本人新增击倒", "multikill": "连续击倒",
               "match_end": "比赛结束", "match_start": "匹配成功提示",
               "match_active": "对局进行", "lobby": "大厅", "player_alive": "本人存活画面",
               "results_personal": "个人成绩已展示", "results_team": "团队战绩已展示",
               "results_exit": "结算后回到大厅／匹配", "results_skip": "挑战结算（跳过团队战绩）",
               "match_intro": "地图／队伍登场"}


def safe_error(error: object, password: str | None = None) -> str:
    text = str(error)
    for secret in (password, os.environ.get("OBS_WEBSOCKET_PASSWORD")):
        if secret:
            text = text.replace(secret, "[密码已隐藏]")
    return text[:1500]


class FrameCanvas(QWidget):
    """Image-space selection without mixing the display's letterbox into the ROI."""

    selected = Signal(tuple)

    def __init__(self, selectable: bool = False, parent: QWidget | None = None):
        super().__init__(parent)
        self.setMinimumSize(320, 180)
        self.frame: np.ndarray | None = None
        self.image: QImage | None = None
        self.selectable = selectable
        self.selection: tuple[float, float, float, float] | None = None
        self._anchor: QPointF | None = None

    def set_frame(self, frame: np.ndarray | None) -> None:
        if frame is None:
            self.frame = None
            self.image = None
        else:
            self.frame = np.ascontiguousarray(frame).copy()
            h, w = self.frame.shape[:2]
            self.image = QImage(self.frame.data, w, h, int(self.frame.strides[0]),
                                QImage.Format.Format_BGR888).copy()
        self.update()

    def image_rect(self) -> QRectF:
        if self.image is None:
            return QRectF()
        ratio = min(self.width() / self.image.width(), self.height() / self.image.height())
        width, height = self.image.width() * ratio, self.image.height() * ratio
        return QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height)

    def normalized(self, point: QPointF) -> QPointF:
        rect = self.image_rect()
        if rect.isEmpty():
            return QPointF()
        return QPointF(max(0.0, min(1.0, (point.x() - rect.x()) / rect.width())),
                       max(0.0, min(1.0, (point.y() - rect.y()) / rect.height())))

    def mousePressEvent(self, event):
        if (self.selectable and event.button() == Qt.MouseButton.LeftButton
                and self.image_rect().contains(event.position())):
            self._anchor = self.normalized(event.position())
            self.selection = None
            self.update()

    def mouseMoveEvent(self, event):
        if self._anchor is not None:
            point = self.normalized(event.position())
            self.selection = (min(point.x(), self._anchor.x()), min(point.y(), self._anchor.y()),
                              abs(point.x() - self._anchor.x()), abs(point.y() - self._anchor.y()))
            self.update()

    def mouseReleaseEvent(self, event):
        if self._anchor is not None and event.button() == Qt.MouseButton.LeftButton:
            self.mouseMoveEvent(event)
            self._anchor = None
            if self.selection and min(self.selection[2:]) > 0.002:
                self.selected.emit(self.selection)
            else:
                self.selection = None
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#141820"))
        rect = self.image_rect()
        if self.image is None:
            painter.setPen(QColor("#bcc7d5"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "尚未取得原始游戏源画面")
            return
        painter.drawImage(rect, self.image)
        if self.selection:
            x, y, w, h = self.selection
            selected = QRectF(rect.x() + x * rect.width(), rect.y() + y * rect.height(),
                              w * rect.width(), h * rect.height())
            painter.setPen(QPen(QColor("#ffd54a"), 2))
            painter.fillRect(selected, QColor(255, 213, 74, 25))
            painter.drawRect(selected)


def relative_roi(rect, container):
    """Convert a whole-frame ROI to its enclosing game/notification row ROI."""
    x, y, w, h = rect
    cx, cy, cw, ch = container
    if min(w, h, cw, ch) <= 0 or x < cx - 1e-6 or y < cy - 1e-6 or x + w > cx + cw + 1e-6 or y + h > cy + ch + 1e-6:
        raise ValueError("选框必须完整位于游戏画面范围（或指定通知行）内。")
    return ((x - cx) / cw, (y - cy) / ch, w / cw, h / ch)


class CalibrationDialog(QDialog):
    """Capture templates from user-provided images, with no invented coordinates."""

    class _ElidedPathLabel(QLabel):
        """Show full path via text()/tooltip while middle-eliding so long paths never widen the dialog."""

        def __init__(self, text: str, parent: QWidget | None = None):
            super().__init__(text, parent)
            self.setObjectName("calibrationPath")
            self.setToolTip(text)
            self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            self.setContentsMargins(10, 4, 10, 4)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            self.setMinimumWidth(0)

        def minimumSizeHint(self) -> QSize:
            hint = super().minimumSizeHint()
            return QSize(0, max(34, hint.height()))

        def sizeHint(self) -> QSize:
            hint = super().sizeHint()
            return QSize(min(hint.width(), 260), max(34, hint.height()))

        def paintEvent(self, event):
            from .ui_theme import theme_colors
            painter = QPainter(self)
            opt = QStyleOption()
            opt.initFrom(self)
            self.style().drawPrimitive(QStyle.PrimitiveElement.PE_Widget, opt, painter, self)
            rect = self.contentsRect()
            elided = self.fontMetrics().elidedText(
                self.text(), Qt.TextElideMode.ElideMiddle, max(0, rect.width())
            )
            painter.setPen(QColor(theme_colors()["text"]))
            painter.drawText(rect, int(self.alignment()), elided)

    class _FocusScrollFilter(QObject):
        """Keep keyboard-focused controls scrolled cleanly into view inside tab scroll areas."""

        def __init__(self, scroll: QScrollArea):
            super().__init__(scroll)
            self.scroll = scroll

        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.FocusIn and isinstance(watched, QWidget):
                self.scroll.ensureWidgetVisible(watched, 0, 16)
            return False

    def __init__(self, calibration_path: str | Path, frame: np.ndarray | None = None, parent=None):
        super().__init__(parent)
        from .ui_surfaces import install_dialog_style
        from .ui_theme import CARD_INSET, CONTROL_GAP, SECTION_GAP, watch_theme
        self.path = Path(calibration_path)
        self.game_roi = (0.0, 0.0, 1.0, 1.0)
        self.notification_rois: dict[str, tuple] = {}
        self.setWindowTitle("识别区域与模板校准")
        self.setMinimumWidth(460)
        self.resize(980, 760)
        layout = QVBoxLayout(self)

        header = QVBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(CONTROL_GAP)
        help_text = QLabel("使用简体中文实机截图。先框出完整游戏区域（排除黑边和叠层），再保存事件证据。\n"
                           "相同规则名 + 不同证据组要求同时命中；同组多个模板是可替换的画面变体。")
        help_text.setWordWrap(True)
        help_text.setMinimumWidth(0)
        help_text.setProperty("role", "hint")
        header.addWidget(help_text)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(CONTROL_GAP)
        load = QPushButton("打开截图")
        load.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        load.clicked.connect(self.open_image)
        top.addWidget(load)
        self.file_label = self._ElidedPathLabel(str(self.path))
        self.file_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        top.addWidget(self.file_label, 1)
        header.addLayout(top)
        layout.addLayout(header)

        canvas_card = QWidget()
        canvas_card.setProperty("role", "card")
        canvas_card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        canvas_layout = QVBoxLayout(canvas_card)
        canvas_layout.setContentsMargins(12, 12, 12, 8)
        canvas_layout.setSpacing(6)
        self.canvas = FrameCanvas(selectable=True)
        self.canvas.setMinimumSize(320, 180)
        self.canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.canvas.set_frame(frame)
        canvas_layout.addWidget(self.canvas, 1)
        self.roi_label = QLabel("在图像上拖动以选择区域")
        self.roi_label.setProperty("role", "hint")
        self.roi_label.setMinimumWidth(0)
        self.canvas.selected.connect(lambda roi: self.roi_label.setText("选区 x,y,w,h：" + ", ".join(f"{n:.4f}" for n in roi)))
        canvas_layout.addWidget(self.roi_label)
        layout.addWidget(canvas_card, 1)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("calibrationTabs")
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setUsesScrollButtons(False)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.setMinimumHeight(180)
        self.tabs.addTab(self._wrap_scroll(self._template_panel()), "游戏范围与事件证据")
        self.tabs.addTab(self._wrap_scroll(self._notification_panel()), "本人击倒通知")
        layout.addWidget(self.tabs, 1)

        footer = QVBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(12)
        divider = QFrame()
        divider.setProperty("role", "divider")
        divider.setFixedHeight(1)
        footer.addWidget(divider)
        footer_row = QHBoxLayout()
        footer_row.setContentsMargins(0, 0, 0, 0)
        footer_row.setSpacing(SECTION_GAP)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.message.setMinimumWidth(0)
        self.message.setProperty("role", "statusBar")
        self.message.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        footer_row.addWidget(self.message, 1)
        done = QPushButton("完成校准并关闭")
        done.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        done.clicked.connect(self.accept)
        footer_row.addWidget(done)
        footer.addLayout(footer_row)
        layout.addLayout(footer)

        self._read_bounds()
        install_dialog_style(self, primary=(done,))
        layout.setContentsMargins(CARD_INSET, CARD_INSET, CARD_INSET, CARD_INSET)
        layout.setSpacing(SECTION_GAP)
        self._calibration_theme = watch_theme(self.tabs, self._apply_calibration_theme)

    def _wrap_scroll(self, panel: QWidget) -> QScrollArea:
        panel.setObjectName("calibrationTabBody")
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.viewport().setAutoFillBackground(False)
        scroll.setWidget(panel)
        guard = self._FocusScrollFilter(scroll)
        scroll._focus_guard = guard
        for child in panel.findChildren(QWidget):
            if child.focusPolicy() != Qt.FocusPolicy.NoFocus:
                child.installEventFilter(guard)
        return scroll

    def _apply_calibration_theme(self):
        from .ui_surfaces import surface_tokens
        from .ui_theme import CARD_RADIUS, CONTROL_GAP, CONTROL_RADIUS, theme_colors
        c = theme_colors()
        t = surface_tokens(c)
        self.file_label.setStyleSheet(
            f"QLabel#calibrationPath {{ background: {c['surface']}; color: {c['text']};"
            f" border: 1px solid {t['card_border']}; border-radius: {CONTROL_RADIUS}px;"
            f" padding: 0; font-size: 13px; }}"
        )
        self.tabs.setStyleSheet(
            f"QTabWidget#calibrationTabs::pane {{ background: {c['surface']};"
            f" border: 1px solid {t['card_border']}; border-radius: {CARD_RADIUS}px; top: 0px; }}"
            f"QTabWidget#calibrationTabs::tab-bar {{ alignment: left; }}"
            f"QTabWidget#calibrationTabs QTabBar {{ qproperty-drawBase: 0; }}"
            f"QTabWidget#calibrationTabs QTabBar::tab {{ background: transparent; color: {c['muted']};"
            f" border: 1px solid transparent; border-radius: {CONTROL_RADIUS}px;"
            f" padding: 6px 14px; margin-right: {CONTROL_GAP}px; margin-bottom: {CONTROL_GAP}px;"
            f" font-size: 13px; font-weight: 500; }}"
            f"QTabWidget#calibrationTabs QTabBar::tab:hover {{ background: {c['hover']}; color: {c['text']}; }}"
            f"QTabWidget#calibrationTabs QTabBar::tab:selected {{ background: {c['surface']}; color: {c['text']};"
            f" border: 1px solid {t['card_border']}; font-weight: 600; }}"
            f"QTabWidget#calibrationTabs QTabBar::tab:focus {{ border: 2px solid {c['accent']}; padding: 5px 13px; }}"
            f"QTabWidget#calibrationTabs QScrollArea, QTabWidget#calibrationTabs QScrollArea > QWidget,"
            f" QTabWidget#calibrationTabs QWidget#calibrationTabBody {{ background: transparent; border: none; }}"
            f"QTabWidget#calibrationTabs QScrollBar:vertical {{ margin: 8px 3px 8px 0; }}"
            f"QTabWidget#calibrationTabs QPushButton[compactStep='true'] {{ padding: 7px 10px; }}"
            f"QTabWidget#calibrationTabs QPushButton[compactStep='true']:focus {{ padding: 6px 9px; }}"
        )
        self.file_label.update()

    def _read_bounds(self):
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self.game_roi = tuple(data.get("game_roi", self.game_roi))
                self.message.setText("已读取已有校准，可继续添加模板。若要改变游戏范围，请回主窗口选择新的校准文件路径。")
            except (ValueError, OSError) as error:
                self.message.setText(f"已有校准无法读取：{error}")

    def _template_panel(self):
        from .ui_theme import CARD_INSET, CONTROL_GAP
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(CARD_INSET, CARD_INSET, CARD_INSET, CARD_INSET)
        layout.setSpacing(12)
        game = QPushButton("将当前选框设为完整游戏范围（仅用于新校准）")
        game.clicked.connect(self.set_game_bounds)
        layout.addWidget(game)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.kind = QComboBox()
        for kind in ("death", "player_alive", "match_end", "results_personal", "results_team",
                     "results_exit", "results_skip", "match_start", "match_intro", "match_active", "lobby"):
            self.kind.addItem(EVENT_NAMES[kind], kind)
        self.rule_name = QLineEdit("death_ordinary")
        self.rule_name.setMinimumWidth(0)
        self.rule_name.setMaximumWidth(440)
        self.kind.currentIndexChanged.connect(lambda: self.rule_name.setText(str(self.kind.currentData())))
        self.evidence = QLineEdit("primary")
        self.evidence.setMinimumWidth(0)
        self.evidence.setMaximumWidth(440)
        self.threshold = QDoubleSpinBox()
        self.threshold.setRange(0.50, 0.999)
        self.threshold.setDecimals(3)
        self.threshold.setSingleStep(0.01)
        self.threshold.setValue(0.93)
        self.confirm_frames = QSpinBox()
        self.confirm_frames.setRange(1, 20)
        self.confirm_frames.setValue(2)
        self.kind.currentIndexChanged.connect(lambda: self.confirm_frames.setValue(1 if self.kind.currentData() == "match_start" else 2))
        form.addRow("事件", self.kind)
        form.addRow("规则名（不同死法／结束方式可分别命名）", self.rule_name)
        form.addRow("证据组（如状态标志、复活提示）", self.evidence)
        form.addRow("匹配阈值", self.threshold)
        form.addRow("连续确认帧数（开场建议 1～2）", self.confirm_frames)
        for row_index in range(form.rowCount()):
            label_item = form.itemAt(row_index, QFormLayout.ItemRole.LabelRole)
            if label_item and isinstance(label_item.widget(), QLabel):
                label_item.widget().setWordWrap(True)
                label_item.widget().setMinimumWidth(0)
        layout.addLayout(form)
        actions = QVBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(CONTROL_GAP)
        reuse = QPushButton("套用已有证据组的选框（添加画面变体时使用）")
        reuse.clicked.connect(self.reuse_evidence_roi)
        actions.addWidget(reuse)
        add = QPushButton("从当前选框保存证据模板")
        add.clicked.connect(self.add_event_template)
        actions.addWidget(add)
        layout.addLayout(actions)
        layout.addStretch(1)
        return panel

    def _notification_panel(self):
        from .ui_theme import CARD_INSET, CONTROL_GAP
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(CARD_INSET, CARD_INSET, CARD_INSET, CARD_INSET)
        layout.setSpacing(12)
        text = QLabel("在同一截图上依次框选四个区域。锚点必须是本人击倒通知专用的稳定图案／前缀；\n"
                      "内容框应包含能区分各条通知的昵称／内容。模板不等于已验证准确率。")
        text.setWordWrap(True)
        text.setMinimumWidth(0)
        text.setProperty("role", "hint")
        layout.addWidget(text)
        self._notification_grid = QGridLayout()
        self._notification_grid.setContentsMargins(0, 0, 0, 0)
        self._notification_grid.setSpacing(CONTROL_GAP)
        self._notification_buttons = []
        self._notification_columns = None
        for key, label in (("notification", "① 通知总区域"), ("anchor", "② 稳定锚点"),
                           ("row", "③ 完整示例行"), ("fingerprint", "④ 行内区别内容")):
            button = QPushButton(label)
            button.setProperty("compactStep", True)
            button.clicked.connect(lambda checked=False, k=key: self.assign_notification_roi(k))
            self._notification_buttons.append(button)
        self._reflow_notification_buttons()
        layout.addLayout(self._notification_grid)
        self.notification_status = QLabel("尚未选择通知区域")
        self.notification_status.setWordWrap(True)
        self.notification_status.setMinimumWidth(0)
        self.notification_status.setProperty("role", "statusBar")
        layout.addWidget(self.notification_status)
        save = QPushButton("保存本人通知校准")
        save.clicked.connect(self.save_notifications)
        layout.addWidget(save)
        layout.addStretch(1)
        return panel

    def _reflow_notification_buttons(self):
        if not hasattr(self, "_notification_grid"):
            return
        columns = 2 if self.width() < 660 else 4
        if columns == self._notification_columns:
            return
        self._notification_columns = columns
        for button in self._notification_buttons:
            self._notification_grid.removeWidget(button)
        for index, button in enumerate(self._notification_buttons):
            self._notification_grid.addWidget(button, index // columns, index % columns)

    def showEvent(self, event):
        super().showEvent(event)
        self._reflow_notification_buttons()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reflow_notification_buttons()

    def open_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "打开简体中文游戏截图", "", "图像 (*.png *.jpg *.jpeg *.bmp)")
        if not path:
            return
        frame = read_image(path)
        if frame is None:
            self.message.setText("图像无法读取。")
            return
        self.canvas.set_frame(frame)
        self.canvas.selection = None
        self.notification_rois.clear()
        self.notification_status.setText("已换截图，请重新选择通知区域")
        self.message.setText(f"已打开 {Path(path).name}；请确认游戏裁切和分辨率与校准一致。")

    def _selection(self):
        if self.canvas.frame is None or self.canvas.selection is None:
            raise ValueError("请先打开截图或使用实时预览画面，并拖动选择区域。")
        return self.canvas.selection

    def set_game_bounds(self):
        try:
            roi = self._selection()
            if self.path.exists():
                raise ValueError("已有校准范围已固定。请回主窗口选择新校准文件路径，原有模板会保留。")
            from .calibration import create_calibration
            create_calibration(self.path, self.canvas.frame, game_roi=roi)
            self.game_roi = roi
            self.notification_rois.clear()
            self.message.setText("游戏范围已保存。请加入死亡、比赛结束和下一局准备／开场的真实画面模板。")
        except Exception as error:
            self.message.setText(safe_error(error))

    def reuse_evidence_roi(self):
        try:
            from .calibration import load_calibration
            profile = load_calibration(self.path)
            name, group = self.rule_name.text().strip(), self.evidence.text().strip()
            for rule in profile.get("rules", []):
                if rule["name"] == name:
                    for evidence in rule["evidence"]:
                        if evidence["name"] == group:
                            x, y, w, h = evidence["roi"]
                            gx, gy, gw, gh = self.game_roi
                            self.canvas.selection = (gx + x * gw, gy + y * gh, w * gw, h * gh)
                            self.canvas.update()
                            self.message.setText("已套用原选框。当前截图可保存为此证据组的另一画面变体。")
                            return
            raise ValueError("未找到此规则名和证据组，请检查名称。")
        except Exception as error:
            self.message.setText(safe_error(error))

    def add_event_template(self):
        try:
            roi = relative_roi(self._selection(), self.game_roi)
            if not self.path.exists():
                raise ValueError("请先设置完整游戏范围。")
            from .calibration import add_template
            add_template(self.path, self.canvas.frame, str(self.kind.currentData()), roi,
                         name=self.rule_name.text().strip() or None,
                         evidence_group=self.evidence.text().strip() or "primary",
                         threshold=self.threshold.value(), confirm_frames=self.confirm_frames.value())
            self.message.setText("模板已保存。请用“只识别画面”检查误报、漏报，再启用自动。")
        except Exception as error:
            self.message.setText(safe_error(error))

    def assign_notification_roi(self, key):
        try:
            self.notification_rois[key] = self._selection()
            self.notification_status.setText("已框选：" + "、".join(k for k in self.notification_rois))
        except Exception as error:
            self.message.setText(safe_error(error))

    def save_notifications(self):
        try:
            if set(self.notification_rois) != {"notification", "anchor", "row", "fingerprint"}:
                raise ValueError("请在同一张截图上完成四个通知选框。")
            if not self.path.exists():
                raise ValueError("请先设置完整游戏范围。")
            r = self.notification_rois
            from .calibration import configure_notifications
            configure_notifications(self.path, self.canvas.frame,
                                    relative_roi(r["notification"], self.game_roi),
                                    relative_roi(r["anchor"], self.game_roi),
                                    relative_roi(r["row"], self.game_roi),
                                    relative_roi(r["fingerprint"], r["row"]))
            self.message.setText("本人通知校准已保存。请验证持续、滚动、同时新增、同名再次出现等短片。")
        except Exception as error:
            self.message.setText(safe_error(error))


class RuntimeWorker(QThread):
    updated = Signal(dict)
    inventory = Signal(dict)
    failed = Signal(str)

    def __init__(self, cfg, password: str | None, inspect_only: bool = False, start_mode: str = "observe"):
        super().__init__()
        self.cfg = copy.deepcopy(cfg)
        self.password = password
        self.inspect_only = inspect_only
        self.start_mode = start_mode
        self.runtime = None
        self.preview_clip_id = ""
        self.private_preview_clip_id = ""
        self.monitor_enabled = False
        self.export_clip_ids = set()
        self.trash_clip_ids = set()
        self.trash_paths = set()
        self._protection_lock = threading.Lock()
        self._full_record_preference = None
        self._stop_requested = False

    def run(self):
        try:
            from .runtime import Runtime
            runtime = Runtime(self.cfg, password=self.password, on_update=self.updated.emit,
                              storage_ui_ack=True)
            with self._protection_lock:
                self.runtime = runtime
                if self._full_record_preference is not None:
                    runtime.set_full_recording_enabled(self._full_record_preference)
                if hasattr(runtime, "set_preview_clip"):
                    runtime.set_preview_clip(self.preview_clip_id)
                if hasattr(runtime, "set_export_clips"):
                    runtime.set_export_clips(self.export_clip_ids)
                if hasattr(runtime, "set_private_preview_clip"):
                    runtime.set_private_preview_clip(self.private_preview_clip_id)
                if hasattr(runtime, "set_monitor_enabled"):
                    runtime.set_monitor_enabled(self.monitor_enabled)
                if self.trash_clip_ids:
                    if not runtime.reserve_trash(self.trash_clip_ids, self.trash_paths):
                        raise ValueError("文件移除仍在进行，暂不能启动连接；请完成后重试")
            result = self.runtime.connect(inspect_only=self.inspect_only)
            self.inventory.emit(result)
            if not self.inspect_only and not self._stop_requested:
                self.runtime.run(mode=self.start_mode)
        except Exception as error:
            self.failed.emit(safe_error(error, self.password))
        finally:
            if self.runtime is not None:
                try:
                    self.runtime.close()
                except Exception as error:
                    self.failed.emit("关闭连接时：" + safe_error(error, self.password))
            self.password = None


    def command(self, name: str, payload: dict | None = None):
        if name == "stop":
            self._stop_requested = True
        if self.runtime is not None:
            if payload is None:
                self.runtime.command(name)
            else:
                self.runtime.command(name, payload)

    def protect_preview(self, clip_id):
        with self._protection_lock:
            if self.runtime is not None and self.runtime.set_preview_clip(clip_id) is False:
                return False
            self.preview_clip_id = clip_id
            return True

    def protect_exports(self, clip_ids):
        with self._protection_lock:
            if self.runtime is not None and not self.runtime.set_export_clips(clip_ids):
                return False
            self.export_clip_ids = set(clip_ids)
            return True

    def protect_private_preview(self, clip_id):
        with self._protection_lock:
            if self.runtime is not None and not self.runtime.set_private_preview_clip(clip_id):
                return False
            self.private_preview_clip_id = clip_id
            return True

    def set_monitor_enabled(self, enabled):
        with self._protection_lock:
            self.monitor_enabled = bool(enabled)
            if self.runtime is not None:
                self.runtime.set_monitor_enabled(enabled)

    def set_full_recording_enabled(self, enabled):
        with self._protection_lock:
            self._full_record_preference = bool(enabled)
            if self.runtime is not None:
                self.runtime.set_full_recording_enabled(enabled)

    def reserve_trash(self, clip_ids, paths):
        with self._protection_lock:
            if self.runtime is not None and not self.runtime.reserve_trash(clip_ids, paths):
                return False
            self.trash_clip_ids.update(clip_ids)
            self.trash_paths.update(paths)
        return True

    def release_trash(self, clip_ids, paths):
        with self._protection_lock:
            if self.runtime is not None:
                self.runtime.release_trash(clip_ids, paths)
            self.trash_clip_ids.difference_update(clip_ids)
            self.trash_paths.difference_update(paths)


class MainWindow(QMainWindow):
    advanced_debug_changed = Signal(bool)
    settings_descriptions_changed = Signal(bool)

    def __init__(self, config_path: str | Path, *, password_store=None):
        super().__init__()
        from .ui_theme import install_system_theme
        from .config import Config
        self.config_path = Path(config_path).expanduser().resolve()
        self.cfg = Config.load(self.config_path) if self.config_path.exists() else Config.for_new_file(self.config_path)
        self.interface_theme = install_system_theme()
        self.interface_theme.set_interface_colors(self.cfg.ui_color_preset, self.cfg.ui_custom_color, scheme=self.cfg.ui_scheme)
        self.worker: RuntimeWorker | None = None
        self._password_store = password_store
        self.available_update = None
        self._monitor_state = {}
        self._overview_selected = ""
        self._overview_ids = ()
        self._overview_order_source = None
        self._overview_key = None
        self._overview_clip_rows = ()
        self._overview = None
        self._preview_source = None
        self.last_frame: np.ndarray | None = None
        self._close_pending = False
        self._ready = False
        self._adapter = None
        self._last_table_update = 0.0
        self._run_failed = False
        self._disconnect_requested = False
        self.setWindowTitle("SplaReplay · OBS 自动赛后回放助手")
        self.resize(1440, 960)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        heading = QLabel("SplaReplay")
        heading.setStyleSheet("font-size: 24px; font-weight: 650;")
        header = QHBoxLayout()
        header.addWidget(heading)
        header.addStretch()
        self.settings_button = QPushButton("设置")
        self.settings_button.clicked.connect(self.open_settings)
        header.addWidget(self.settings_button)
        layout.addLayout(header)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self._status_tone = ""
        from .ui_theme import watch_theme
        self._status_theme = watch_theme(self.status, self._refresh_status_theme)
        layout.addWidget(self.status)
        self.reason = QLabel("连接测试会读取 OBS 的连接状态。选择「只识别画面」可先检查游戏事件。")
        self.reason.setWordWrap(True)
        layout.addWidget(self.reason)
        actions = QHBoxLayout()
        self.connect_button = self._button("测试 OBS 连接", lambda: self.start_worker(True), actions)
        self.run_button = self._button("一键运行", self.start_automatic, actions)
        self.observe_button = self._button("只识别画面", self.observe, actions)
        self.observe_button.setToolTip("识别游戏事件，自动保存和场景切换已关闭。")
        self.auto_button = self._button("启用自动模式", lambda: self.send_command("auto"), actions)
        self.pause_button = self._button("暂停自动控制", lambda: self.send_command("pause"), actions)
        self.emergency_button = self._button("立即恢复实时游戏", lambda: self.send_command("emergency"), actions)
        self.emergency_button.setStyleSheet("background: #b13434; color: white; font-weight: bold;")
        self.stop_button = self._button("停止并断开", lambda: self.send_command("stop"), actions)
        layout.addLayout(actions)
        self.workspace_tabs = QTabWidget()
        layout.addWidget(self.workspace_tabs, 1)
        self.settings = self._settings_panel()
        actions.removeWidget(self.connect_button)
        self.connection_form.addRow(self.connect_button)
        from .settings_dialog import SettingsDialog
        self.settings_dialog = SettingsDialog(self, self.settings)
        self.settings_dialog.setModal(True)
        self.settings_dialog.wizard_requested.connect(self.open_setup_wizard)
        self.setup_wizard = None
        self._first_setup_pending = not self.config_path.exists()
        right = QWidget()
        self.workspace_tabs.addTab(right, "实时监控")
        right_layout = QVBoxLayout(right)
        self.preview = FrameCanvas()
        right_layout.addWidget(self.preview, 1)
        self.details_button = QToolButton()
        self.details_button.setText("实时识别诊断")
        self.details_button.setCheckable(True)
        self.details_button.setArrowType(Qt.ArrowType.RightArrow)
        self.details_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        right_layout.addWidget(self.details_button)
        self.details = QWidget()
        details_layout = QVBoxLayout(self.details)
        details_layout.setContentsMargins(0, 0, 0, 0)
        self.scores = QLabel()
        self.scores.setWordWrap(True)
        details_layout.addWidget(self.scores)
        self.mode_coverage = QLabel()
        self.mode_coverage.setWordWrap(True)
        details_layout.addWidget(self.mode_coverage)
        self.score_table = self._table(["识别信号", "本帧得分", "阈值", "判定说明"])
        self.score_table.setMaximumHeight(220)
        self.score_table.setColumnWidth(0, 190)
        self.score_table.setColumnWidth(1, 85)
        self.score_table.setColumnWidth(2, 65)
        details_layout.addWidget(self.score_table)
        self.metrics = QLabel()
        self.metrics.setWordWrap(True)
        details_layout.addWidget(self.metrics)
        self.details.hide()
        self.details_button.toggled.connect(self.set_advanced_debug)
        right_layout.addWidget(self.details)
        tabs = QTabWidget()
        self.events = OverviewTable(["时间", "事件", "说明"])
        self.events.setToolTip("时间相对本局开场记录；缺少开场记录时，相对当前保留的第一条记录。")
        self.clips = OverviewTable(["类型", "保存状态", "已播出", "文件"])
        tabs.addTab(self.events, "本局事件")
        tabs.addTab(self.clips, "本局片段")
        right_layout.addWidget(tabs)
        from .replay_panel import ReplayPanel
        self.replay_panel = ReplayPanel(self.cfg.path(self.cfg.data_dir), self)
        self._set_library_options()
        self.replay_panel.command_requested.connect(self.send_command)
        self.replay_panel.set_preview_gate(self._protect_preview)
        self.replay_panel.set_private_preview_gate(self._protect_private_preview)
        self.replay_panel.set_trash_gate(self._reserve_trash, self._release_trash)
        self.replay_panel.trash_busy_changed.connect(self._trash_busy_changed)
        self.replay_panel.set_export_gate(self._protect_exports)
        self.replay_panel.exports_changed.connect(self._exports_changed)
        self.replay_panel.selection_changed.connect(self._protect_preview)
        self.replay_panel.private_preview_changed.connect(self._protect_private_preview)
        from .workspace_heading import PAGE_TITLES
        self.workspace_tabs.addTab(self.replay_panel, PAGE_TITLES[1])
        from .analysis_room import AnalysisRoom
        self.analysis_room = AnalysisRoom(self.replay_panel, self)
        self.workspace_tabs.addTab(self.analysis_room, PAGE_TITLES[2])
        self._corner_needs_frames = False
        self.replay_panel.monitor_request_changed.connect(self._monitor_visibility_changed)
        self.workspace_tabs.currentChanged.connect(self._monitor_visibility_changed)
        footer = QHBoxLayout()
        self._button("打开保存目录", self.open_data_dir, footer)
        self.tools_toggle = QToolButton()
        self.tools_toggle.setText("高级工具（展开）")
        self.tools_toggle.setCheckable(True)
        self.tools_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.tools_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.advanced_page_layout.addWidget(self.tools_toggle)
        footer.addStretch()
        layout.addLayout(footer)
        self.advanced_tools = QWidget()
        tools_layout = QHBoxLayout(self.advanced_tools)
        tools_layout.setContentsMargins(0, 0, 0, 0)
        self.diagnostics_button = self._button("导出诊断日志…", self.export_diagnostics, self.diagnostics_page_layout)
        self.diagnostics_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.diagnostics_page_layout.addStretch(1)
        self.diagnostics_button.setToolTip("遇到漏识别或回放失败时，将版本信息、已脱敏的设置和近期事件记录保存为 ZIP，供排查使用。")
        self.calibrate_button = self._button("校准识别区域…", self.calibrate, tools_layout)
        self.calibrate_button.setToolTip("持续漏识别时，断开连接后用游戏截图调整识别区域和模板。")
        self.reset_timing_button = self._button("重新同步输入时间", lambda: self.send_command("reset"), tools_layout)
        self.reset_timing_button.setToolTip("更换输入或跳播后，若事件与画面错位，可在连接时重新同步。进行中的回放会结束，自动回放需重新启用。")
        self.advanced_debug_changed.connect(self._show_debug_tools)
        self.settings_descriptions_changed.connect(self.settings_pages.set_descriptions_visible)
        self.advanced_tools.hide()
        self.tools_toggle.toggled.connect(self._toggle_tools)
        self.advanced_page_layout.addWidget(self.advanced_tools)
        self.tools_toggle.hide()
        self.advanced_tools.show()
        self.advanced_page_layout.addStretch()
        self.setup_hint = QLabel("第一次使用：配置向导会检测 OBS、准备回放场景并生成已填好的回退脚本。")
        self.setup_hint.setWordWrap(True)
        self.setup_hint.setVisible(not all((self.cfg.source_name, self.cfg.live_scene, self.cfg.replay_scene, self.cfg.media_input)))
        footer.insertWidget(1, self.setup_hint, 1)
        self.setup_button = QPushButton("配置向导…")
        self.setup_button.clicked.connect(self.open_setup_wizard)
        footer.addWidget(self.setup_button)
        self.refresh_calibration()
        self.status.setText(f"OBS 未连接 · {self.recognition_status}")
        self._set_running(False)
        self.password_panel.busy_changed.connect(self._password_busy_changed)
        self.storage_panel.busy_changed.connect(self._storage_busy_changed)
        self.storage_panel.manage_requested.connect(self.open_storage_manager)
        self._storage_manager = None
        from .desktop_shell import DesktopShell
        self.desktop_shell = DesktopShell(self, root, right, tabs)
        from .update_panel import UpdatePanel
        self.updates = UpdatePanel(self)
        self._show_debug_tools(self.cfg.advanced_debug)
        if self.cfg.remember_password:
            QTimer.singleShot(0, self._restore_saved_password)

    @staticmethod
    def _button(text, callback, layout):
        button = QPushButton(text)
        button.clicked.connect(callback)
        layout.addWidget(button)
        return button

    @staticmethod
    def _table(headers):
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setStretchLastSection(True)
        table.setMinimumHeight(160)
        return table

    def _settings_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        connection = QGroupBox("OBS 连接与场景")
        form = QFormLayout(connection)
        self.connection_form = form
        # macOS otherwise keeps empty-first-shown combo boxes at their tiny size hint.
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.host = QLineEdit(self.cfg.obs_host)
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(self.cfg.obs_port)
        self.password_panel = PasswordPanel(remember=self.cfg.remember_password, store=self._password_store)
        self.password = self.password_panel.password
        self.remember_password = self.password_panel.remember
        form.addRow("本机地址", self.host)
        form.addRow("WebSocket 端口", self.port)
        form.addRow("连接密码", self.password_panel)
        self.mapping = {}
        for key, label in (("source_name", "原始游戏源"), ("live_scene", "实时游戏场景"),
                           ("replay_scene", "回放场景"), ("media_input", "回放媒体源"),
                           ("overlay_input", "墨汁转场源")):
            combo = QComboBox()
            combo.setEditable(True)
            combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            combo.setMinimumContentsLength(16)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumWidth(230)
            combo.currentTextChanged.connect(combo.setToolTip)
            combo.currentTextChanged.connect(lambda text, widget=combo: widget.lineEdit().setToolTip(text))
            combo.addItem(str(getattr(self.cfg, key)))
            self.mapping[key] = combo
            form.addRow(label, combo)
        self.calibration_path = QLineEdit(str(self.cfg.calibration_path))
        self.data_dir = QLineEdit(str(self.cfg.data_dir))
        for field in (self.calibration_path, self.data_dir):
            field.setToolTip(field.text())
            field.textChanged.connect(field.setToolTip)
            field.setCursorPosition(0)
        advanced = QGroupBox("采样与内部路径")
        advanced_form = QFormLayout(advanced)
        advanced_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        advanced_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        advanced_form.addRow("校准文件", self.calibration_path)
        advanced_form.addRow("本项目记录目录", self.data_dir)
        layout.addWidget(connection)
        from .storage_panel import StoragePanel
        self.storage_panel = StoragePanel(
            self.cfg, lambda: (self.host.text().strip(), self.port.value(), self.password.text() or None))
        self.auto_favorite_multikill = QCheckBox("按击杀数自动收藏")
        self.auto_favorite_multikill.setChecked(self.cfg.auto_favorite_multikill)
        self.auto_favorite_manual = QCheckBox("自动收藏手动记录的视频")
        self.auto_favorite_manual.setChecked(self.cfg.auto_favorite_manual)
        self.auto_favorite_min_kills = QSpinBox()
        self.auto_favorite_min_kills.setRange(1, AUTO_FAVORITE_MAX_KILLS)
        self.auto_favorite_min_kills.setValue(self.cfg.auto_favorite_min_kills)
        self.record_death_clips = QCheckBox(panel)
        self.record_death_clips.setChecked(self.cfg.record_death_clips)
        self.play_death_fillers = QCheckBox(panel)
        self.play_death_fillers.setChecked(self.cfg.play_death_fillers)
        self.cleanup_merged_cache = QCheckBox("合成完整并校验后，自动清理已覆盖的原始缓存")
        self.cleanup_merged_cache.setChecked(getattr(self.cfg, "cleanup_merged_cache", True))
        self.cleanup_merged_cache.setToolTip("成片或整局完整覆盖且校验通过后永久清理原缓存；整局与收藏保留。仍有画面缺口或文件正在使用时保留。")
        self.storage_panel.layout().addWidget(self.cleanup_merged_cache)
        cleanup_hint = QLabel("只清理回放助手登记且已被完整覆盖的原始回放缓存，校验通过后永久删除；整局录像与收藏保留。")
        cleanup_hint.setWordWrap(True)
        self.storage_panel.layout().addWidget(cleanup_hint)
        layout.addWidget(self.storage_panel)
        numbers = QGroupBox("片段和选播")
        number_form = QFormLayout(numbers)
        number_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        number_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        record_form = QFormLayout()
        record_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.numeric = {}
        specs = [("capture_width", "截图宽度", 320, 1920, True),
                 ("sample_fps", "每秒截图次数", 1, 15, False),
                 ("buffer_seconds", "OBS 缓冲长度（秒）", 5, 60, False),
                 ("post_roll", "事件后等待（秒）", 0, 10, False),
                 ("multikill_window", "连杀相邻击倒间隔（秒）", 1, 30, False),
                 ("multikill_min", "连续击倒最低次数", 2, 8, True),
                 ("highlight_pre_roll", "连杀前保留画面（秒）", 0, 10, False),
                 ("death_pre_roll", "阵亡前保留画面（秒）", 0, 10, False),
                 ("multikill_max_span", "连杀片段最长（含前后，秒）", 8, 120, False),
                 ("max_clips", "本局精选最多片段", 1, 10, True),
                 ("max_clip_seconds", "精选单段时长上限（秒）", 1, 120, False),
                 ("max_playback_seconds", "本局精选总时长（秒）", 5, 120, False),
                 ("replay_session_seconds", "自动循环／手动讲解最长（秒）", 45, 1800, False),
                 ("results_skip_delay_seconds", "跳过团队战绩后等待（秒）", 0, 30, False),
                 ("full_record_max_seconds", "单局完整录制上限（秒）", 300, 7200, False),
                 ("full_record_results_timeout_seconds", "等待个人成绩最长（秒）", 10, 180, False),
                 ("duck_multiplier", "回放期间实时游戏音量倍率", 0, 1, False)]
        for key, label, low, high, integer in specs:
            widget = QSpinBox() if integer else QDoubleSpinBox()
            widget.setRange(low, max(PREFERRED_SETTING_MAX.get(key, high), getattr(self.cfg, key)))
            if not integer:
                widget.setDecimals(2)
                widget.setSingleStep(0.1 if high <= 1 else 0.5)
            widget.setValue(getattr(self.cfg, key))
            self.numeric[key] = widget
            target_form = (record_form if key.startswith("full_record_") else advanced_form
                           if key in {"capture_width", "sample_fps", "buffer_seconds", "duck_multiplier"}
                           else number_form)
            target_form.addRow(label, widget)
        self.live_audio = QLineEdit("、".join(self.cfg.live_audio_inputs))
        self.live_audio.setPlaceholderText("需降低音量的游戏音源，多个以、分隔")
        audio_row = QWidget()
        audio_layout = QHBoxLayout(audio_row)
        audio_layout.setContentsMargins(0, 0, 0, 0)
        audio_layout.addWidget(self.live_audio, 1)
        self._audio_inventory = None
        self.choose_live_audio = QPushButton("从 OBS 选择…")
        self.choose_live_audio.setEnabled(False)
        self.choose_live_audio.setToolTip("先点“测试 OBS 连接”读取当前的声音源；不会自动更改已有选择。")
        self.choose_live_audio.clicked.connect(self._choose_live_audio)
        audio_layout.addWidget(self.choose_live_audio)
        form.addRow("实时游戏音源", audio_row)
        layout.addWidget(numbers)
        full_recording = QGroupBox("整局录制（可选）")
        full_layout = QVBoxLayout(full_recording)
        self.record_full_matches = QCheckBox("自动模式下，同时录制每局完整比赛")
        self.record_full_matches.setChecked(self.cfg.record_full_matches)
        full_layout.addWidget(self.record_full_matches)
        self.full_record_end = QComboBox()
        for key, label in FULL_RECORD_END_LABELS.items():
            self.full_record_end.addItem(label, key)
        self.full_record_end.setCurrentIndex(max(0, self.full_record_end.findData(self.cfg.full_record_end)))
        self.full_record_end.setMinimumContentsLength(20)
        self.full_record_end.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        full_layout.addWidget(self.full_record_end)
        full_layout.addLayout(record_form)
        record_hint = QLabel("从地图／队伍登场开始，按上方选择的时机结束；使用软件的录像目录，沿用 OBS 的录制格式与画质。个人页未出现时有限等待后收尾，新局优先。已在手动录制时跳过，不接管现有录像。")
        record_hint.setWordWrap(True)
        full_layout.addWidget(record_hint)
        self.full_record_status = QLabel("整局录制已开启；连接并启用自动后，从下一局开始。" if self.cfg.record_full_matches
                                        else "整局录制默认关闭；开启后仍需启用自动模式。")
        self.full_record_status.setWordWrap(True)
        full_layout.addWidget(self.full_record_status)
        layout.addWidget(full_recording)
        playback = QGroupBox("赛后播放方式")
        playback_layout = QVBoxLayout(playback)
        self.playback_options = {}
        self.loop_policy = QComboBox()
        self.loop_policy.addItem("返回实时画面", False)
        self.loop_policy.addItem("循环本局精选", True)
        self.loop_policy.setCurrentIndex(1 if self.cfg.loop_replays else 0)
        policy_row = QHBoxLayout()
        policy_row.addWidget(QLabel("精选播完"))
        policy_row.addWidget(self.loop_policy, 1)
        playback_layout.addLayout(policy_row)
        for key, label in (("loop_replays", "循环本局精选"), ("transitions_enabled", "使用墨汁转场动画"),
                           ("transition_sound_enabled", "转场音效")):
            checkbox = QCheckBox(label)
            checkbox.setChecked(getattr(self.cfg, key, True))
            playback_layout.addWidget(checkbox)
            self.playback_options[key] = checkbox
            if key == "loop_replays":
                checkbox.hide()
        self.loop_policy.currentIndexChanged.connect(
            lambda _index: self.playback_options["loop_replays"].setChecked(bool(self.loop_policy.currentData())))
        self.playback_options["loop_replays"].toggled.connect(
            lambda enabled: self.loop_policy.setCurrentIndex(1 if enabled else 0))
        self.playback_options["loop_replays"].setToolTip("只循环本局精选；达到等待上限或确认下一局登场时结束。")
        self.playback_options["transitions_enabled"].setToolTip(
            "进入回放与返回游戏使用 OBS 原生墨汁转场；下一局登场使用短版，换片与选片等待使用现有动画。"
            "配色、声音和转场素材由回放助手自动准备；异常或紧急停止立即切回。")
        self.transition_hint = QLabel(
            "回放助手自动调用 OBS 原生转场。OBS 转场栏仍显示“直接切换”也正常，无需手动更改。")
        self.playback_options["transition_sound_enabled"].toggled.connect(self._update_audio_settings)
        sound_row = QHBoxLayout()
        sound_row.addWidget(QLabel("转场音效音量"))
        self.sound_volume = QSpinBox()
        self.sound_volume.setRange(0, 100)
        self.sound_volume.setSuffix(" %")
        self.sound_volume.setValue(round(getattr(self.cfg, "transition_sound_volume", .35) * 100))
        self.sound_volume.setEnabled(self.playback_options["transition_sound_enabled"].isChecked())
        self.playback_options["transition_sound_enabled"].toggled.connect(self.sound_volume.setEnabled)
        self.sound_source = QComboBox()
        self.sound_source.addItem("内置墨滴声", "builtin")
        self.sound_source.addItem("已配置的本地语音", "voices")
        self.sound_source.setAccessibleName("转场音效来源")
        from .transition_sound_preview import TransitionSoundPreview
        self.sound_preview = TransitionSoundPreview()
        self.sound_preview.clicked.connect(self._play_transition_preview)
        self.sound_preview_status = QLabel()
        self.sound_preview_status.setProperty("role", "hint")
        self.sound_preview_status.setWordWrap(True)
        self.sound_preview_status.hide()
        self.sound_preview.failed.connect(self._show_sound_preview_error)
        self.sound_source.currentIndexChanged.connect(self._reset_sound_preview)
        sound_row.addWidget(self.sound_volume, 1)
        playback_layout.addLayout(sound_row)
        self.sound_monitor = QCheckBox("本机监听转场音效和自选选片音频")
        self.sound_monitor.setChecked(self.cfg.transition_sound_monitor)
        self.sound_monitor.setToolTip("通过 OBS 监听设备收听转场音效和自选音频。实时游戏声音沿用音源的监听设置。")
        playback_layout.addWidget(self.sound_monitor)
        waiting_sound = QGroupBox("选片画面声音")
        waiting_layout = QVBoxLayout(waiting_sound)
        waiting_row = QHBoxLayout()
        waiting_row.addWidget(QLabel("等待选片时"))
        self.waiting_audio = QComboBox()
        self.waiting_audio.setAccessibleName("选片画面声音")
        self.waiting_audio.addItem("实时游戏声音（默认）", "live")
        self.waiting_audio.addItem("自选音频文件", "file")
        self.waiting_audio.addItem("静音", "silent")
        for idx, tip in enumerate((
            "手动选片等待期间继续播放实时游戏声。",
            "手动选片等待期间循环播放下方选定的本地音频文件。",
            "手动选片等待期间静音所配置的实时游戏声和回放媒体声；独立话筒不受影响，入场转场音效由上方开关单设。",
        )):
            self.waiting_audio.setItemData(idx, tip, Qt.ItemDataRole.ToolTipRole)
        self.waiting_audio.setMinimumContentsLength(12)
        self.waiting_audio.setMinimumWidth(190)
        mode = self.cfg.waiting_audio_mode
        self.waiting_audio.setCurrentIndex(self.waiting_audio.findData(mode))
        waiting_row.addWidget(self.waiting_audio, 1)
        waiting_layout.addLayout(waiting_row)
        self.waiting_file_row = QWidget()
        file_layout = QHBoxLayout(self.waiting_file_row)
        file_layout.setContentsMargins(0, 0, 0, 0)
        self.waiting_file = QLineEdit(self.cfg.waiting_audio_file)
        self.waiting_file.setAccessibleName("选片音频文件")
        self.waiting_file.setPlaceholderText("选择本地音频文件")
        file_layout.addWidget(self.waiting_file, 1)
        browse_music = QPushButton("选择文件…")
        browse_music.clicked.connect(self._choose_waiting_file)
        file_layout.addWidget(browse_music)
        waiting_layout.addWidget(self.waiting_file_row)
        waiting_hint = QLabel(
            "默认沿用 OBS 实时游戏声音。选择静音仍保留独立话筒，开始投放片段后自动切到回放声音。"
        )
        waiting_hint.setWordWrap(True)
        music_row = QHBoxLayout()
        music_row.addWidget(QLabel("自选音频音量"))
        self.waiting_music_volume = QSpinBox()
        self.waiting_music_volume.setRange(0, 100)
        self.waiting_music_volume.setSuffix(" %")
        self.waiting_music_volume.setValue(round(self.cfg.waiting_music_volume * 100))
        self.waiting_audio.currentIndexChanged.connect(self._update_audio_settings)
        music_row.addWidget(self.waiting_music_volume, 1)
        waiting_layout.addLayout(music_row)
        waiting_layout.addWidget(waiting_hint)
        self._update_audio_settings()
        policy = QLabel()
        policy.setWordWrap(True)
        playback_layout.addWidget(policy)
        layout.addWidget(playback)
        appearance = QGroupBox("回放外观")
        appearance_form = QFormLayout(appearance)
        appearance_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        appearance_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.replay_badge = QCheckBox("回放画面左上角显示 SPLA REPLAY")
        self.replay_badge.setChecked(self.cfg.replay_badge_enabled)
        self.replay_badge.setToolTip("只显示在回放场景，切回实时游戏后自动隐藏。")
        appearance_form.addRow(self.replay_badge)
        self.color_mode = QComboBox()
        self.color_mode.addItem("随机轮换", "random")
        self.color_mode.addItem("固定配色", "fixed")
        self.color_mode.setCurrentIndex(self.color_mode.findData(self.cfg.transition_color_mode))
        appearance_form.addRow("配色方式", self.color_mode)
        self.color_theme = QComboBox()
        self.color_theme.setIconSize(QSize(48, 18))
        for key, theme in THEMES.items():
            swatch = QPixmap(48, 18)
            painter = QPainter(swatch)
            painter.fillRect(0, 0, 24, 18, QColor(theme["ink"]))
            painter.fillRect(24, 0, 24, 18, QColor(theme["accent"]))
            painter.end()
            self.color_theme.addItem(QIcon(swatch), theme["name"], key)
        self.color_theme.setCurrentIndex(self.color_theme.findData(self.cfg.transition_color_theme))
        self.color_theme.setEnabled(self.color_mode.currentData() == "fixed")
        self.color_mode.currentIndexChanged.connect(
            lambda _index: self.color_theme.setEnabled(self.color_mode.currentData() == "fixed"))
        appearance_form.addRow("指定配色", self.color_theme)
        layout.addWidget(appearance)
        from .setting_controls import SwitchCheckBox
        self.sync_obs_buffer = SwitchCheckBox("自动同步 OBS 回放缓冲秒数", panel)
        self.sync_obs_buffer.setChecked(bool(getattr(self.cfg, "sync_obs_buffer", True)))
        self.sync_obs_buffer.setAccessibleName("自动同步 OBS 回放缓冲秒数")
        self.collect_battle_samples = SwitchCheckBox("调试模式", panel)
        self.collect_battle_samples.setChecked(self.cfg.battle_sample_debug)
        self.collect_battle_samples.setAccessibleName("调试模式")
        self.open_battle_samples_button = QPushButton("打开调试样本文件夹…", panel)
        self.open_battle_samples_button.setAccessibleName("打开调试样本文件夹")
        self.open_battle_samples_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.open_battle_samples_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.open_battle_samples_button.clicked.connect(self.open_battle_samples_dir)
        checks = QGroupBox("自动运行前的实机确认")
        check_layout = QVBoxLayout(checks)
        self.verified = {}
        for key, label in (("source_activity_verified", "已确认切到回放时原始源持续更新"),
                           ("buffer_duration_verified", "OBS 回放缓冲长度已核验一致（只读，由向导／自动读回写入）"),
                           ("buffer_exclusive_verified", "自动运行时，仅本工具保存原生回放缓冲"),
                           ("audio_verified", "已实听确认游戏／当前麦克风音轨安排"),
                           ("allow_streaming", "允许在已开始直播时启用自动模式")):
            checkbox = QCheckBox(label)
            checkbox.setChecked(getattr(self.cfg, key))
            if key == "buffer_duration_verified":
                checkbox.setEnabled(False)
                checkbox.setToolTip(
                    "此项为只读状态，由自动读回 OBS 缓冲配置或旧版 OBS 向导兼容确认写入；不支持在此手动勾选覆盖。"
                )
            check_layout.addWidget(checkbox)
            self.verified[key] = checkbox
        guard = QLabel(
            "配置向导会自动准备回放场景、转场组件与已预填场景、音源及超时参数的新版回退脚本，并自动读回核验 OBS 回放缓冲与路径。\n"
            "仍需亲自试听确认：游戏声清晰且无双重声或回声、回放与麦克风音轨安排正常；自动运行期间仅由本工具保存回放缓冲，请勿手动保存或叠加其他缓冲保存插件。\n"
            "现代 OBS 支持读回缓冲秒数时，缓冲核验以自动实测结果为准、不可人工覆盖；不确定时请重新运行配置向导。"
        )
        guard.setWordWrap(True)
        check_layout.addWidget(guard)
        layout.addWidget(checks)
        self.advanced_settings = advanced
        layout.addWidget(advanced)
        # Verification belongs to the actual mapping/settings that were tested.
        def clear_checks(*keys):
            for key in keys:
                self.verified[key].setChecked(False)
        for combo in self.mapping.values():
            combo.currentTextChanged.connect(lambda _text: clear_checks("source_activity_verified", "audio_verified"))
        self.live_audio.textChanged.connect(lambda _text: clear_checks("audio_verified"))
        self.numeric["buffer_seconds"].valueChanged.connect(lambda _value: clear_checks("buffer_duration_verified"))
        self.host.textChanged.connect(lambda _text: clear_checks("source_activity_verified", "buffer_duration_verified", "buffer_exclusive_verified", "audio_verified"))
        self.port.valueChanged.connect(lambda _value: clear_checks("source_activity_verified", "buffer_duration_verified", "buffer_exclusive_verified", "audio_verified"))
        self.host.textChanged.connect(lambda _text: self.password_panel.endpoint_changed(self.host.text(), self.port.value()))
        self.port.valueChanged.connect(lambda _value: self.password_panel.endpoint_changed(self.host.text(), self.port.value()))
        from .settings_design import build_settings
        build_settings(self, layout, {
            "groups": (connection, self.storage_panel, numbers, full_recording, playback, appearance, checks, advanced),
            "connection_form": form, "number_form": number_form, "record_form": record_form,
            "advanced_form": advanced_form, "advanced": advanced, "full_recording": full_recording,
            "record_hint": record_hint, "appearance": appearance, "playback": playback,
            "policy_row": policy_row, "policy_label": policy,
            "waiting_sound": waiting_sound, "music_row": music_row, "waiting_hint": waiting_hint,
            "audio_row": audio_row, "checks": checks, "guard_hint": guard,
        })
        from .setting_controls import modernize_settings
        modernize_settings(panel, self)
        return panel

    def _choose_waiting_file(self):
        from .review import WAITING_AUDIO_SUFFIXES
        start = self.waiting_file.text().strip()
        patterns = " ".join("*" + suffix for suffix in WAITING_AUDIO_SUFFIXES)
        path, _ = QFileDialog.getOpenFileName(self, "选择选片音频", str(self.cfg.path(start)) if start else "",
                                              f"音频文件 ({patterns})")
        if path:
            self.waiting_file.setText(path)

    def showEvent(self, event):
        super().showEvent(event)
        if self._first_setup_pending:
            self._first_setup_pending = False
            QTimer.singleShot(0, self._show_initial_setup)

    def _show_initial_setup(self):
        if not self._close_pending and self.isVisible() and not all((self.cfg.source_name, self.cfg.live_scene,
                                                                    self.cfg.replay_scene, self.cfg.media_input)):
            self.open_setup_wizard()

    def open_settings(self, _checked=False):
        if self._close_pending or self.setup_wizard is not None and self.setup_wizard.isVisible():
            return
        if self.settings_dialog.isVisible():
            self.settings_dialog.raise_()
            return
        self.settings_dialog.begin()

    def open_about(self, _checked=False):
        self.open_settings()
        if self.settings_dialog.isVisible():
            self.settings_tabs.setCurrentIndex(self.settings_pages.about_index)

    def set_available_update(self, version: str | None):
        """Keep the sidebar and settings on the same release."""
        from packaging.version import InvalidVersion, Version
        from . import __version__
        release = (version or "").strip()
        try:
            self.available_update = release if release and Version(release) > Version(__version__) else None
        except InvalidVersion:
            self.available_update = None
        self.desktop_shell.set_available_update(self.available_update)

    def set_advanced_debug(self, enabled):
        return self._set_display_preference("advanced_debug", self.advanced_debug_changed, enabled)

    def set_setting_descriptions(self, enabled):
        return self._set_display_preference("show_setting_descriptions", self.settings_descriptions_changed, enabled)

    def _set_display_preference(self, key, changed, enabled):
        enabled = bool(enabled)
        if getattr(self.cfg, key) == enabled:
            return True
        config = copy.deepcopy(self.cfg)
        setattr(config, key, enabled)
        try:
            config.save(self.config_path)
        except (OSError, ValueError) as exc:
            changed.emit(getattr(self.cfg, key))
            QMessageBox.warning(self, "无法保存显示偏好", safe_error(exc))
            return False
        setattr(self.cfg, key, enabled)
        changed.emit(enabled)
        return True

    def _show_debug_tools(self, enabled):
        with QSignalBlocker(self.details_button):
            self.details_button.setChecked(enabled)
        self.details.setVisible(enabled)
        if enabled:
            self._update_score_table()

    def open_buffer_settings(self):
        from .settings_design import Disclosure
        from PySide6.QtWidgets import QScrollArea
        self.open_settings()
        if not self.settings_dialog.isVisible():
            return
        field = self.numeric["buffer_seconds"]
        scroll = None
        for index in range(self.settings_tabs.count()):
            page = self.settings_tabs.widget(index)
            if page.isAncestorOf(field):
                self.settings_tabs.setCurrentIndex(index)
                scroll = page
                break
        parent = field.parentWidget()
        while parent is not None and parent is not scroll:
            if isinstance(parent, Disclosure):
                parent.button.setChecked(True)
            parent = parent.parentWidget()
        if isinstance(scroll, QScrollArea):
            QTimer.singleShot(0, lambda: scroll.ensureWidgetVisible(field))
        field.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def open_storage_manager(self):
        if self._close_pending:
            return
        if self._storage_manager is None:
            from .storage_management import StorageManagement
            self._storage_manager = StorageManagement(self)
        self._storage_manager.open()

    def toggle_full_match_recording(self):
        from .config import FULL_RECORDING_HELP
        if self._close_pending:
            return
        enabled = not self.cfg.record_full_matches
        if enabled and QMessageBox.question(
                self, "从下一局开始整局录制？", FULL_RECORDING_HELP,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
            return
        cfg = copy.deepcopy(self.cfg)
        cfg.record_full_matches = enabled
        try:
            cfg.save(self.config_path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "无法保存整局录制设置", safe_error(exc))
            return
        self.cfg.record_full_matches = enabled
        self.record_full_matches.setChecked(enabled)
        if self.worker is not None and self.worker.isRunning():
            self.worker.set_full_recording_enabled(enabled)
        self.full_record_status.setText("从下一局开场开始整局录制" if enabled else
                                       "整局录制已关闭。已开始的整局录像会录到设定的结束点。")
        self.desktop_shell.refresh()

    def open_setup_wizard(self, _checked=False):
        if self.updates.installing:
            self.reason.setText("更新正在安装，请稍候。")
            return
        if self._close_pending or self.worker is not None and self.worker.isRunning():
            self.reason.setText("先停止并断开当前连接，再运行配置向导。")
            return
        if self.password_panel.busy or self.storage_panel.busy or self.replay_panel.trash_busy:
            return
        if self.setup_wizard is not None and self.setup_wizard.isVisible():
            self.setup_wizard.raise_()
            return
        from .onboarding_dialog import OnboardingDialog
        settings = self.settings_dialog if self.settings_dialog.isVisible() else None
        draft = self.read_settings() if settings is not None and settings.has_unsaved_changes() else self.cfg
        wizard = OnboardingDialog(draft, self.password.text(), settings or self, from_settings=settings is not None)
        self.setup_wizard = wizard
        wizard.save_requested.connect(self._save_setup)
        wizard.busy_changed.connect(self._setup_busy_changed)
        self.settings_descriptions_changed.connect(wizard.set_descriptions_visible)

        def finished(result):
            self.setup_wizard = None
            self._setup_busy_changed(False)
            if settings is not None and settings.isVisible() and not self._close_pending:
                if result == QDialog.DialogCode.Accepted:
                    settings.begin()
                else:
                    settings.wizard.setFocus()
            wizard.deleteLater()

        wizard.finished.connect(finished)
        wizard.show()

    def _setup_busy_changed(self, busy):
        running = self.worker is not None and self.worker.isRunning()
        self._set_running(running, bool(running and self.worker.inspect_only))
        if self._close_pending and not busy:
            QTimer.singleShot(0, self.close)

    def _fill_settings(self, cfg, password):
        # Apply the wizard's one resulting configuration to the existing form.
        # Block mapping signals while filling; the backend already invalidated
        # checks that no longer belong to this mapping.
        widgets = self.settings.findChildren(QWidget)
        blockers = [QSignalBlocker(widget) for widget in widgets]
        try:
            self.host.setText(cfg.obs_host)
            self.port.setValue(cfg.obs_port)
            self.password.setText(password)
            self.remember_password.setChecked(cfg.remember_password)
            for key, combo in self.mapping.items():
                combo.setCurrentText(str(getattr(cfg, key)))
                combo.setToolTip(combo.currentText())
                combo.lineEdit().setToolTip(combo.currentText())
            for field, path in ((self.calibration_path, cfg.calibration_path), (self.data_dir, cfg.data_dir)):
                field.setText(str(path))
                field.setToolTip(field.text())
                field.setCursorPosition(0)
            self.storage_panel.save_path.setText(cfg.replay_save_dir)
            self.storage_panel.favorite_path.setText(cfg.favorites_dir)
            self.auto_favorite_multikill.setChecked(cfg.auto_favorite_multikill)
            self.auto_favorite_manual.setChecked(cfg.auto_favorite_manual)
            self.auto_favorite_min_kills.setValue(cfg.auto_favorite_min_kills)
            self.record_death_clips.setChecked(cfg.record_death_clips)
            self.play_death_fillers.setChecked(cfg.play_death_fillers)
            if cfg.retention_matches > self.storage_panel.matches.maximum():
                self.storage_panel.matches.setMaximum(cfg.retention_matches)
            if cfg.retention_gb > self.storage_panel.gigabytes.maximum():
                self.storage_panel.gigabytes.setMaximum(cfg.retention_gb)
            if cfg.retention_days > self.storage_panel.days.maximum():
                self.storage_panel.days.setMaximum(cfg.retention_days)
            self.storage_panel.matches.setValue(cfg.retention_matches)
            self.storage_panel.gigabytes.setValue(cfg.retention_gb)
            self.storage_panel.days.setValue(cfg.retention_days)
            self.storage_panel.retention_policy.setCurrentIndex(self.storage_panel.retention_policy.findData(cfg.retention_policy))
            self.cleanup_merged_cache.setChecked(cfg.cleanup_merged_cache)
            self.sync_obs_buffer.setChecked(bool(getattr(cfg, "sync_obs_buffer", True)))
            self.collect_battle_samples.setChecked(cfg.battle_sample_debug)
            self.sampling_controls.set_mode(cfg.effective_sampling_mode)
            for key, control in self.numeric.items():
                control.setValue(getattr(cfg, key))
            self.live_audio.setText("、".join(cfg.live_audio_inputs))
            for key, control in {**self.verified, **self.playback_options}.items():
                control.setChecked(getattr(cfg, key))
            self.loop_policy.setCurrentIndex(1 if cfg.loop_replays else 0)
            self.sound_volume.setValue(round(cfg.transition_sound_volume*100))
            self.sound_monitor.setChecked(cfg.transition_sound_monitor)
            self.record_full_matches.setChecked(cfg.record_full_matches)
            self.full_record_end.setCurrentIndex(self.full_record_end.findData(cfg.full_record_end))
            self.waiting_file.setText(cfg.waiting_audio_file)
            self.waiting_audio.setCurrentIndex(self.waiting_audio.findData(cfg.waiting_audio_mode))
            self.waiting_music_volume.setValue(round(cfg.waiting_music_volume*100))
            self.color_mode.setCurrentIndex(self.color_mode.findData(cfg.transition_color_mode))
            self.color_theme.setCurrentIndex(self.color_theme.findData(cfg.transition_color_theme))
            self.replay_badge.setChecked(cfg.replay_badge_enabled)
            self.analysis_visual_controls.load(cfg)
            self.interface_color_controls.load(cfg)
            self.artwork_pack_controls.load(cfg)
            self.sidebar_artwork_controls.load(cfg)
            self._refresh_sound_sources(cfg)
        finally:
            del blockers
        self._update_audio_settings()
        self.color_theme.setEnabled(self.color_mode.currentData() == "fixed")
        self._refresh_settings_visibility()

    def _save_setup(self, cfg, password):
        wizard = self.setup_wizard

        def failed(message):
            wizard.save_finished(False, message)

        def completed():
            run_after = (wizard.run_after.isChecked() and self.cfg.setup_completed
                         and not self._close_pending and not wizard._close_requested)
            inventory = (wizard.discovery or {}).get("inventory")
            if inventory and wizard._inventory_online:
                self._update_obs_choices(inventory)
            if run_after:
                if wizard.from_settings:
                    wizard.accepted.connect(self.settings_dialog.accept)
                wizard.accepted.connect(lambda: QTimer.singleShot(0, self.start_automatic))
            wizard.save_finished(True)
            self.setup_hint.hide()

        if not self.save_config(continuation=completed, failure=failed, candidate=cfg, password=password) and wizard.busy:
            failed(self.reason.text())

    def start_automatic(self, _checked=False):
        if self._close_pending:
            return
        if not all((self.cfg.source_name, self.cfg.live_scene, self.cfg.replay_scene, self.cfg.media_input)):
            self.open_setup_wizard()
        elif self.worker is not None and self.worker.isRunning():
            if not self.worker.inspect_only:
                self.send_command("auto")
        else:
            self.start_worker(False, "auto")

    def _update_audio_settings(self, *_args):
        enabled = self.playback_options["transition_sound_enabled"].isChecked()
        self.sound_volume.setEnabled(enabled)
        self.sound_source.setEnabled(enabled)
        if hasattr(self, "waiting_music_volume"):
            waiting_track = self.waiting_audio.currentData() == "file"
            self.sound_monitor.setEnabled(enabled or waiting_track)
            self.waiting_music_volume.setEnabled(waiting_track)
            self.waiting_file_row.setVisible(self.waiting_audio.currentData() == "file")

    def _refresh_sound_sources(self, cfg=None):
        from .voice_bank import pack_sound_bank
        settings = self.cfg if cfg is None else cfg
        selected = self.sound_source.currentData() if cfg is None else cfg.transition_sound_mode
        pack = self.artwork_pack_controls.path
        self._pack_sound_clips = pack_sound_bank(Path(pack) / "sounds") if pack else []
        pack_index = self.sound_source.findData("pack")
        if self._pack_sound_clips and pack_index < 0:
            self.sound_source.addItem("美化包音效", "pack")
        elif not self._pack_sound_clips and pack_index >= 0:
            self.sound_source.removeItem(pack_index)
        voices_index = self.sound_source.findData("voices")
        self.sound_source.model().item(voices_index).setEnabled(bool(settings.transition_voice_dir))
        index = self.sound_source.findData(selected)
        if index < 0 or not self.sound_source.model().item(index).isEnabled():
            index = self.sound_source.findData("builtin")
        self.sound_source.setCurrentIndex(index)
        self._reset_sound_preview()

    def _reset_sound_preview(self, *_args):
        self.sound_preview.stop()
        self.sound_preview_status.hide()

    def _show_sound_preview_error(self, message):
        self.sound_preview_status.setText(message)
        self.sound_preview_status.show()

    def _play_transition_preview(self):
        self.sound_preview_status.hide()
        if not self.sound_volume.value():
            self._show_sound_preview_error("转场音效音量为 0%，调高音量后即可试听。")
            return
        voices = self.cfg.transition_voice_dir
        self.sound_preview.play(
            self.sound_source.currentData(), self.sound_volume.value() / 100,
            self.appearance_preview.current_theme_key(),
            pack_clips=self._pack_sound_clips, voice_folder=self.cfg.path(voices) if voices else None,
        )

    def read_settings(self):
        cfg = copy.deepcopy(self.cfg)
        cfg.obs_host = self.host.text().strip()
        cfg.obs_port = self.port.value()
        cfg.remember_password = self.remember_password.isChecked()
        for key, combo in self.mapping.items():
            setattr(cfg, key, combo.currentText().strip())
        cfg.calibration_path = self.calibration_path.text().strip()
        cfg.data_dir = self.data_dir.text().strip()
        self.storage_panel.read_settings(cfg)
        cfg.cleanup_merged_cache = self.cleanup_merged_cache.isChecked()
        cfg.sync_obs_buffer = self.sync_obs_buffer.isChecked()
        cfg.battle_sample_debug = self.collect_battle_samples.isChecked()
        cfg.battle_sampling_mode = self.sampling_controls.mode()
        cfg.auto_favorite_multikill = self.auto_favorite_multikill.isChecked()
        cfg.auto_favorite_min_kills = self.auto_favorite_min_kills.value()
        cfg.auto_favorite_manual = self.auto_favorite_manual.isChecked()
        cfg.record_death_clips = self.record_death_clips.isChecked()
        cfg.play_death_fillers = self.play_death_fillers.isChecked()
        for key, widget in self.numeric.items():
            setattr(cfg, key, widget.value())
        if cfg.battle_sampling_mode == "auto":
            cfg.sample_fps = 5.
        cfg.live_audio_inputs = parse_live_audio_inputs(self.live_audio.text())
        for key, checkbox in self.verified.items():
            setattr(cfg, key, checkbox.isChecked())
        for key, checkbox in self.playback_options.items():
            setattr(cfg, key, checkbox.isChecked())
        cfg.transition_sound_volume = self.sound_volume.value() / 100
        cfg.transition_sound_mode = self.sound_source.currentData()
        cfg.transition_sound_monitor = self.sound_monitor.isChecked()
        cfg.record_full_matches = self.record_full_matches.isChecked()
        cfg.full_record_end = self.full_record_end.currentData()
        cfg.waiting_audio_file = self.waiting_file.text().strip()
        cfg.waiting_audio_mode = self.waiting_audio.currentData()
        cfg.waiting_music_volume = self.waiting_music_volume.value() / 100
        cfg.transition_color_mode = self.color_mode.currentData()
        cfg.transition_color_theme = self.color_theme.currentData()
        cfg.replay_badge_enabled = self.replay_badge.isChecked()
        self.analysis_visual_controls.write_to(cfg)
        self.interface_color_controls.write_to(cfg)
        self.artwork_pack_controls.write_to(cfg)
        self.sidebar_artwork_controls.write_to(cfg)
        return cfg

    def save_config(self, _checked=False, *, continuation=None, failure=None, candidate=None, password=None):
        if self.password_panel.busy or self.storage_panel.busy:
            return False
        if password is None:
            password = self.password.text()
        try:
            cfg = copy.deepcopy(candidate) if candidate is not None else self.read_settings()
            cfg.validate()
            if cfg.waiting_audio_mode == "file":
                from .review import waiting_file_path
                waiting_file_path(cfg)
        except Exception as error:
            self.reason.setText("配置未保存：" + safe_error(error, password))
            if failure:
                failure(self.reason.text())
            return False
        result = [True]

        def failed(message):
            result[0] = False
            self.reason.setText("设置未保存：" + safe_error(message, password))
            if failure:
                failure(self.reason.text())

        def commit():
            try:
                # A settings or wizard draft can predate the live debug switch.
                cfg.advanced_debug = self.cfg.advanced_debug
                cfg.show_setting_descriptions = self.cfg.show_setting_descriptions
                endpoint_changed = (cfg.obs_host, cfg.obs_port) != (self.cfg.obs_host, self.cfg.obs_port)
                cfg.save(self.config_path)
            except Exception as error:
                failed(error)
                return
            self.cfg = cfg
            try:
                if candidate is not None:
                    self._fill_settings(cfg, password)
                self.interface_theme.set_interface_colors(cfg.ui_color_preset, cfg.ui_custom_color, scheme=cfg.ui_scheme)
                self.desktop_shell.refresh_sidebar_art()
                self.analysis_room.refresh_visuals()
                self.replay_panel.set_data_dir(cfg.path(cfg.data_dir))
                self.analysis_room.refresh()
                self.storage_panel.cfg = cfg
                if endpoint_changed:
                    cfg._observed_replay_dir = None
                    self._update_obs_choices({})
                else:
                    self._set_library_options()
                self.refresh_calibration()
                self.reason.setText(f"设置已保存，密码已存入{CREDENTIAL_STORE}。" if cfg.remember_password
                                    else "设置已保存；密码仅用于当前窗口。")
            except Exception as error:
                self.reason.setText("设置已保存，界面刷新遇到问题：" + safe_error(error, password))
            # The wizard must finish its outstanding save even during shutdown.
            if continuation and (candidate is not None or not self._close_pending):
                continuation()

        started = self.password_panel.persist(
            cfg.obs_host, cfg.obs_port,
            previously_remembered=self.cfg.remember_password and self.cfg.obs_port == cfg.obs_port,
            remember=cfg.remember_password, password=password,
            on_success=commit, on_failure=failed)
        return started and result[0]

    def _restore_saved_password(self):
        if not self._close_pending and not self.password.text() and self.remember_password.isChecked():
            self.password_panel.load_saved(self.host.text().strip(), self.port.value())

    def _set_library_options(self):
        cfg = self.cfg
        self.replay_panel.set_library_options(
            cfg.favorite_directory,
            multikill_window=cfg.multikill_window, max_clips=cfg.max_clips,
            max_seconds=cfg.max_playback_seconds, max_clip_seconds=cfg.max_clip_seconds,
            play_death_fillers=cfg.play_death_fillers)

    def _protect_preview(self, clip_id):
        if self.worker is not None and self.worker.isRunning():
            return self.worker.protect_preview(clip_id)
        return True

    def _protect_exports(self, clip_ids):
        if self.worker is not None and self.worker.isRunning():
            return self.worker.protect_exports(clip_ids)
        return True

    def _protect_private_preview(self, clip_id):
        if self.worker is not None and self.worker.isRunning():
            return self.worker.protect_private_preview(clip_id)
        return True

    def _monitor_visibility_changed(self, _index=None):
        if self.worker is not None:
            self.worker.set_monitor_enabled(self._wants_monitor_frames())

    def _wants_monitor_frames(self):
        if self.workspace_tabs.currentWidget() is self.replay_panel:
            return self.replay_panel.needs_obs_frames or self._corner_needs_frames
        return self._corner_needs_frames

    def _reserve_trash(self, clip_ids, paths):
        panel = self.replay_panel
        if set(clip_ids) & (panel.export_clip_ids | {panel.preview_clip_id, panel.private_preview_clip_id}):
            return False
        if self.worker is not None and self.worker.isRunning():
            return self.worker.reserve_trash(clip_ids, paths)
        # A disconnected runtime may still be finishing one cancelled cleanup.
        # Once that future is done, its stale UI token must not block explicit
        # deletion forever; a newly started worker inherits the panel's lease.
        runtime = getattr(self.worker, "runtime", None)
        pending = getattr(runtime, "_archive_future", None)
        if pending is not None and not pending.done():
            return False
        return True

    def _release_trash(self, clip_ids, paths):
        if self.worker is not None:
            self.worker.release_trash(clip_ids, paths)
        if self._close_pending:
            QTimer.singleShot(0, self.close)

    def _trash_busy_changed(self, busy):
        running = self.worker is not None and self.worker.isRunning()
        self._set_running(running, self.worker.inspect_only if running else False)
        if not busy and self._close_pending:
            QTimer.singleShot(0, self.close)

    def _exports_changed(self, _clip_ids):
        if self._close_pending and not self.replay_panel.export_clip_ids:
            QTimer.singleShot(0, self.close)

    def _storage_busy_changed(self, busy):
        running = self.worker is not None and self.worker.isRunning()
        self._set_running(running, self.worker.inspect_only if running else False)
        if not busy and self._close_pending:
            QTimer.singleShot(0, self.close)

    def _password_busy_changed(self, busy):
        running = self.worker is not None and self.worker.isRunning()
        self._set_running(running, self.worker.inspect_only if running else False)
        if not busy and self._close_pending:
            QTimer.singleShot(0, self.close)

    def _toggle_tools(self, expanded):
        self.advanced_tools.setVisible(expanded)
        self.tools_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.tools_toggle.setText("高级工具（收起）" if expanded else "高级工具（展开）")

    def _update_score_table(self):
        adapter = self._adapter
        live = self._monitor_state.get("connected")
        rows = score_rows(self._monitor_state.get("scores", {}), adapter.rules, adapter.notification_config,
                          learned=isinstance(adapter, LearnedAdapter)) if adapter and live else []
        self.score_table.setVisible(bool(rows))
        self._fill_table(self.score_table, rows)
        if rows:
            self.score_table.resizeRowsToContents()
        if not live:
            self.metrics.setText("连接 OBS 后可查看当前画面的识别得分和采样耗时。")

    def refresh_calibration(self):
        try:
            from .vision import open_adapter
            self._adapter = open_adapter(self.cfg.path(self.cfg.calibration_path))
            self._ready = bool(self._adapter.ready)
        except Exception:
            self._adapter = None
            self._ready = False
        learned = isinstance(self._adapter, LearnedAdapter)
        engine = "离线模型" if learned else "校准模板" if self._adapter is not None else "识别引擎"
        self.recognition_status = engine + ("已就绪" if self._ready else "未就绪")
        self.scores.setText(self.recognition_status + "。各项画面证据达到阈值后，按规则连续确认事件。")
        self.score_table.horizontalHeaderItem(1).setText("模型得分" if learned else "匹配得分")
        self.mode_coverage.setText(calibration_coverage(getattr(self._adapter, "rules", [])))
        self._update_score_table()
        self.auto_button.setEnabled(self._ready and self.worker is not None and self.worker.isRunning() and not self.worker.inspect_only)

    def start_worker(self, inspect_only=False, start_mode="observe"):
        if self.updates.installing:
            self.reason.setText("更新正在安装，请稍候。")
            return
        if self.worker is not None and self.worker.isRunning():
            return
        self.save_config(continuation=lambda: self._launch_worker(inspect_only, start_mode))

    def _launch_worker(self, inspect_only, start_mode="observe"):
        if self._close_pending or self.updates.installing or (self.worker is not None and self.worker.isRunning()):
            return
        self.worker = RuntimeWorker(self.cfg, self.password.text() or None, inspect_only, start_mode)
        self.worker.preview_clip_id = self.replay_panel.preview_clip_id
        self.worker.private_preview_clip_id = self.replay_panel.private_preview_clip_id
        self.worker.monitor_enabled = self._wants_monitor_frames()
        self.worker.export_clip_ids = self.replay_panel.export_clip_ids
        self.worker.trash_clip_ids = set(self.replay_panel.trash_clip_ids)
        self.worker.trash_paths = set(self.replay_panel.trash_paths)
        self._run_failed = False
        self._disconnect_requested = False
        self._monitor_state = {}
        self.last_frame = None
        self.worker.inventory.connect(self.on_inventory)
        self.worker.updated.connect(self.on_update)
        self.worker.failed.connect(self.on_failure)
        self.worker.finished.connect(self.on_finished)
        self._set_running(True, inspect_only)
        self.reason.setText("正在以调试模式连接本机 OBS…" if self.cfg.battle_sample_debug and not inspect_only
                            else "正在连接本机 OBS…")
        self.worker.start()

    def observe(self):
        if self.worker is not None and self.worker.isRunning():
            self.send_command("observe")
        else:
            self.start_worker(False)

    def send_command(self, name, payload=None):
        if self.worker is not None and self.worker.isRunning() and not self.worker.inspect_only:
            self.worker.command(name, payload)
            if name == "stop":
                self._disconnect_requested = True
                self._refresh_timing_action()
                self.reason.setText("正在恢复状态并关闭连接…")
        elif name == "emergency":
            self.reason.setText("当前未连接。可在 OBS 中使用回退脚本的“立即恢复实时游戏”按钮或快捷键。")

    def _set_running(self, running: bool, inspect_only=False):
        busy = self.password_panel.busy or self.storage_panel.busy or self.replay_panel.trash_busy
        setup_busy = self.setup_wizard is not None and self.setup_wizard.busy
        busy = busy or setup_busy
        # Keep category navigation available while the fields are read-only.
        self.settings.setEnabled(True)
        for index in range(self.settings_tabs.count()):
            page = self.settings_tabs.widget(index)
            if page.isAncestorOf(self.advanced_tools):
                # The timing reset is a connected-session command. Lock preference
                # sections independently so the diagnostic actions remain reachable.
                page.setEnabled(True)
                content = page.widget().layout()
                for position in range(content.count()):
                    section = content.itemAt(position).widget()
                    if (section is not None and not section.isAncestorOf(self.advanced_tools)
                            and not section.isAncestorOf(self.diagnostics_button)
                            and not section.isAncestorOf(self.open_battle_samples_button)
                            and not section.property("readOnlyInfo")):
                        section.setEnabled(not running and not busy)
            else:
                page.setEnabled(index == self.settings_pages.about_index or (not running and not busy))
        self.run_button.setEnabled(not busy and not inspect_only)
        self.setup_button.setEnabled(not running and not busy)
        if hasattr(self, "settings_dialog"):
            self.settings_dialog.refresh_state()
        self.calibrate_button.setEnabled(not running and not busy)
        self.diagnostics_button.setEnabled(not busy)
        self.collect_battle_samples.setEnabled(not running and not busy)
        self.sampling_controls.setEnabled(not running and not busy)
        self.open_battle_samples_button.setEnabled(not busy)
        if running and not inspect_only:
            self._refresh_timing_action()
        else:
            self.reset_timing_button.setEnabled(False)
        self.connect_button.setEnabled(not running and not busy)
        self.observe_button.setEnabled(not inspect_only and not busy)
        self.auto_button.setEnabled(running and not inspect_only and self._ready)
        self.pause_button.setEnabled(running and not inspect_only)
        self.stop_button.setEnabled(running and not inspect_only)
        if not running or inspect_only:
            self.replay_panel.set_connected(False)

    def _refresh_timing_action(self):
        connected = self._monitor_state.get("connected") and not self._disconnect_requested
        self.reset_timing_button.setEnabled(bool(connected and self.worker and self.worker.isRunning()
                                                and not getattr(self.worker, "inspect_only", False)
                                                and not self._close_pending))

    def _choose_live_audio(self):
        if self._audio_inventory is None:
            return
        from .audio_source_dialog import AudioSourceDialog
        selected = parse_live_audio_inputs(self.live_audio.text())
        dialog = AudioSourceDialog(selected, self._audio_inventory, self.mapping["media_input"].currentText(),
                                   self.mapping["overlay_input"].currentText(), self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.live_audio.setText("、".join(dialog.selected_names()))

    def _update_obs_choices(self, inventory):
        self._audio_inventory = inventory.get("inputs")
        self.choose_live_audio.setEnabled(self._audio_inventory is not None)
        self.storage_panel.set_actual(inventory.get("record_directory"), inventory.get("record_directory_error", ""))
        self._set_library_options()
        scenes = inventory.get("scenes", [])
        sources = [item.get("inputName", "") for item in inventory.get("inputs", [])]
        media = [item.get("inputName", "") for item in inventory.get("inputs", []) if item.get("inputKind") == "ffmpeg_source"]
        overlays = [item.get("inputName", "") for item in inventory.get("inputs", [])
                    if item.get("unversionedInputKind", item.get("inputKind")) == "browser_source"
                    or (item.get("unversionedInputKind", item.get("inputKind")) == "ffmpeg_source"
                        and item.get("inputName") == self.mapping["overlay_input"].currentText())]
        missing = []
        labels = {"source_name": "原始游戏源", "live_scene": "实时游戏场景", "replay_scene": "回放场景",
                  "media_input": "回放媒体源", "overlay_input": "墨汁转场源"}
        for key, names in (("source_name", sources), ("live_scene", scenes),
                           ("replay_scene", scenes), ("media_input", media), ("overlay_input", overlays)):
            combo = self.mapping[key]
            previous = combo.currentText()
            if previous and previous not in names and (key != "overlay_input" or self.playback_options["transitions_enabled"].isChecked()):
                if key == "overlay_input" and previous not in sources:
                    missing.append(f"墨汁转场源「{previous}」将在启用自动时准备")
                else:
                    missing.append(f"{labels[key]}「{previous}」已不在当前列表中，请重新选择")
            blocked = combo.blockSignals(True)
            combo.clear()
            combo.addItems(list(dict.fromkeys([previous] + names)))
            for index in range(combo.count()):
                combo.setItemData(index, combo.itemText(index), Qt.ItemDataRole.ToolTipRole)
            combo.setCurrentText(previous)
            combo.setToolTip(previous)
            combo.lineEdit().setToolTip(previous)
            combo.blockSignals(blocked)
        return missing

    def on_inventory(self, inventory):
        missing = self._update_obs_choices(inventory)
        scene_count = len(inventory.get("scenes", []))
        source_count = len(inventory.get("inputs", []))
        stream = "正在直播" if inventory.get("stream_active") else "未在直播"
        buffer = "缓冲已开启" if inventory.get("replay_active") else "缓冲未开启"
        self.status.setText(f"OBS 已连接 · {self.recognition_status} · 只识别画面")
        self.reason.setText(f"{stream} · {buffer} · 已读取 {scene_count} 个场景、{source_count} 个输入。"
                            + ("\n" + "；".join(missing) if missing else ""))
        input_kinds = inventory.get("input_kinds")
        if (isinstance(input_kinds, list) and "browser_source" not in input_kinds
                and self.playback_options["transitions_enabled"].isChecked()):
            self.reason.setText(self.reason.text() + "\n当前 OBS 未提供网页源，换片与选片等待将使用本地媒体兼容方式；进出回放仍使用 OBS 原生转场。")

    def _set_status_tone(self, tone):
        self._status_tone = tone
        self._refresh_status_theme()

    def _refresh_status_theme(self):
        from .ui_theme import theme_colors
        tone = self._status_tone
        self.status.setStyleSheet(f"color: {theme_colors()[tone]}; font-weight: bold;" if tone else "")

    def on_update(self, state):
        phase_changed = any(state.get(key) != self._monitor_state.get(key) for key in ("match_id", "phase", "connected"))
        debug_changed = state.get("battle_sample_debug") != self._monitor_state.get("battle_sample_debug")
        self._monitor_state = state
        if phase_changed or debug_changed:
            self._refresh_sample_debug_note()
        self._refresh_timing_action()
        recording = state.get("full_recording") or {}
        if recording.get("message"):
            self.full_record_status.setText(recording["message"])
        self.replay_panel.set_state(state)
        self.desktop_shell.sync_broadcast_corner(state)
        token = state.get("storage_cleanup_token")
        if state.get("storage_busy") and token and self.worker is not None and self.worker.runtime is not None:
            self.worker.runtime.ack_storage_cleanup(token, self.replay_panel.preview_clip_id)
        if state.get("storage_status"):
            self.storage_panel.show_message(state["storage_status"])
        connected = "OBS 已连接" if state.get("connected") else "OBS 未连接"
        calibration = self.recognition_status
        mode = MODE_NAMES.get(str(state.get("mode", "observe")), str(state.get("mode", "只识别画面")))
        phase = PHASE_NAMES.get(str(state.get("phase", "unknown")), str(state.get("phase", "未知")))
        start_error = state.get("auto_start_error", "")
        if state.get("mode") in {"fault", "degraded"}:
            self.status.setText(f"{connected} · 自动已停止 · 当前仅识别，不会保存或回放")
            self._set_status_tone("danger")
            self.reason.setText("停止原因：" + safe_error(str(state.get("reason") or "运行故障"), self.password.text())
                                + "\n请先在 OBS 检查上述问题，再在大厅重新启用自动；后续对局不会自行恢复自动保存。")
        elif (state.get("review") or {}).get("active"):
            review = state["review"]
            label = "选片等待" if review.get("waiting") else "暂停讲解" if review.get("paused") else "手动回放"
            return_hint = "下一局登场用短转场返回游戏" if self.cfg.transitions_enabled else "下一局登场返回游戏"
            self.status.setText(f"OBS 已连接 · {label} · {return_hint}")
            self._set_status_tone("success")
            self.reason.setText(safe_error(review.get("message", "手动复盘中"), self.password.text()))
        elif state.get("review_preparing"):
            direct = state.get("review_direct_preparing")
            self.status.setText(f"{connected} · " + ("正在准备投放所选片段" if direct else "正在准备手动选片"))
            self._set_status_tone("warning")
            self.reason.setText(("正在准备墨汁转场" if direct else "正在准备等待页") +
                                "并确认 OBS 回退脚本；可取消准备。")
        elif start_error:
            self.status.setText(f"{connected} · 自动未启用 · 当前仅识别，不会保存或回放")
            self._set_status_tone("danger")
            self.reason.setText("启用失败：" + safe_error(start_error, self.password.text())
                                + "\n请按上方提示完成检查并再次启用，看到“自动运行”后再开始下一局测试。")
        elif state.get("auto_buffer_preparing"):
            self.status.setText(f"{connected} · 正在启动回放缓冲 · 尚未开始保存")
            self._set_status_tone("warning")
            self.reason.setText("正在等待 OBS 确认回放缓冲已启动；看到“自动运行”后再开始下一局测试。")
        elif state.get("auto_start_pending"):
            self.status.setText(f"{connected} · 正在准备自动运行 · 尚未开始保存")
            self._set_status_tone("warning")
            self.reason.setText("正在准备动画并等待 OBS 回退脚本确认；看到“自动运行”后再开始下一局测试。")
        elif state.get("mode") == "auto" and state.get("phase") == "ended" and state.get("highlights_processing"):
            self.status.setText(f"{connected} · 自动运行 · 正在整理本局精彩片段")
            self._set_status_tone("warning")
            self.reason.setText(state.get("highlight_status") or "正在合并连续交战并安排播放时长，请稍候。")
        else:
            self._set_status_tone("")
            self.status.setText(f"{connected} · {calibration} · {mode} · {phase}")
            reasons = [str(state[key]) for key in ("reason", "input_reason") if state.get(key)]
            self.reason.setText(" · ".join("已识别到新的游戏事件，详见本局事件" if "模板证据：" in text
                                           else safe_error(text, self.password.text()) for text in reasons))
        frame = state.get("raw_frame")
        if frame is None:
            frame = state.get("frame")
        if frame is not None and frame is not self._preview_source:
            self.preview.set_frame(frame)
            self._preview_source = frame
        # Templates must never include debug rectangles drawn onto the preview.
        raw_frame = state.get("raw_frame")
        if raw_frame is not None and raw_frame is frame and self.last_frame is not raw_frame:
            self.last_frame = raw_frame
        stats = state.get("stats", {})
        from .battle_profile import LABELS
        tier = LABELS.get(state.get("sampling_tier"), "自定义")
        cadence = f"{tier} · 目标 {state['target_fps']:g} 帧/秒 · " if state.get("target_fps") else ""
        self.metrics.setText(cadence + f"截图 {state.get('capture_ms', 0):.0f} ms · 待保存 {state.get('pending_saves', 0)} · "
                             f"OBS 渲染丢帧 {stats.get('renderSkippedFrames', '—')} · 编码丢帧 {stats.get('outputSkippedFrames', '—')}")
        if phase_changed or self._overview is None or time.monotonic() - self._last_table_update >= 0.4:
            if phase_changed:
                self.desktop_shell.refresh()
            else:
                self.overview_view()
            if self.details_button.isChecked():
                self._update_score_table()
            self._last_table_update = time.monotonic()

    def overview_view(self):
        panel, state = self.replay_panel, self._monitor_state
        scan = panel.overview_history
        history = scan.events if scan else {}
        connected = state.get("connected", True)
        locked = bool(connected and state.get("phase") in {"starting", "in_match", "active", "match_active", "match_start"})
        live_id = state.get("match_id") if connected else None
        if scan and live_id in scan.cleared and not locked:
            live_id = None
        order_source = (scan, id(panel.groups), live_id)
        if order_source != self._overview_order_source:
            self._overview_ids = recent_ids(panel.groups, history, live_id)
            self._overview_order_source = order_source
        ids = self._overview_ids
        if locked or self._overview_selected not in ids:
            self._overview_selected = ""
        key = (live_id if locked else self._overview_selected or next(iter(ids), "")) or ""
        group = next((g for g in panel.groups if g.match_id == key), None)
        live_events = tuple(e for e in state.get("events", ()) if e.get("match_id") == key) if live_id == key else ()
        live_clips = tuple(c for c in state.get("clips", ()) if c.get("match_id") == key) if live_id == key else ()
        offset = ids.index(key) if key in ids else 0
        cache_key = (scan, id(group), key, locked, offset, len(ids), live_events, live_clips)
        if cache_key == self._overview_key:
            return self._overview
        records = merge_events(history.get(key, ()), live_events)
        analysis = getattr(scan, "analyses", {}).get(key) if scan and not locked else None
        rows, summary = match_report(key, records, group, analysis)
        title = group.overview_title or group.label if group else event_only_title(key, records) if key else ""
        previous = self._overview
        self._overview = OverviewView(key, group, title, offset, len(ids), locked, rows, summary,
                                      record_breakdown(ids, panel.groups, live_id if locked else None))
        self._overview_key = cache_key
        if not previous or previous.match_id != key or previous.rows != rows:
            self._fill_table(self.events, [(r.time, r.title, r.detail) for r in rows])
            for number, row in enumerate(rows):
                self.events.item(number, 0).setData(Qt.ItemDataRole.UserRole, row.target)
                for column in range(self.events.columnCount()):
                    item = self.events.item(number, column)
                    tip = item.text()
                    if row.target:
                        tip += "\n打开本局截图" if row.target.photo else "\n在回放资料库定位到这段画面"
                    item.setToolTip(tip)
            self.events.resizeRowsToContents()
        clip_rows, stored = [], set()
        media_types = {**EVENT_NAMES, "full_match": "整局录像", "screenshot": "手柄截图"}
        for entry in group.clips if group else ():
            clip = entry.clip
            if clip.superseded_by and not entry.favorite:
                continue
            stored.add(clip.id)
            target = MediaTarget(key, clip.id) if entry.available else None
            status = "暂不可回放" if not entry.available and clip.status == "saved" else clip_status_label(clip.status)
            clip_rows.append((media_types.get(clip.kind, entry.title), status,
                              "是" if clip.played else "否", clip.path, target))
        for photo in group.photos if group else ():
            stored.add(photo.id)
            clip_rows.append(("手柄截图", "已保存", "—", photo.path, MediaTarget(key, photo.id, photo=True)))
        for clip in live_clips:
            if (clip.get("id") in stored or clip.get("superseded_by")
                    or (scan and clip.get("id") in scan.registered_ids)):
                continue
            clip_rows.append((media_types.get(clip.get("kind"), "其他片段"), clip_status_label(clip.get("status")),
                              "是" if clip.get("played") else "否", clip.get("path") or "", None))
        if self._overview_clip_rows != tuple(clip_rows):
            self._overview_clip_rows = tuple(clip_rows)
            short_status = {"已保存，可回放": "已保存", "已保存，暂不可回放": "暂不可回放"}
            self._fill_table(self.clips, [(kind, short_status.get(status, status), played, Path(path).name)
                                          for kind, status, played, path, _ in clip_rows])
            for number, (_, status, _, path, target) in enumerate(clip_rows):
                self.clips.item(number, 0).setData(Qt.ItemDataRole.UserRole, target)
                for column in range(self.clips.columnCount()):
                    item = self.clips.item(number, column)
                    tip = path if column == 3 else status if column == 1 else item.text()
                    if target:
                        tip += "\n双击或按回车在回放资料库打开"
                    item.setToolTip(tip)
        return self._overview

    def move_overview_match(self, delta):
        view = self.overview_view()
        index = view.offset + delta
        if view.locked or not 0 <= index < view.total:
            return
        self._overview_selected = self._overview_ids[index] if index else ""
        self.desktop_shell.refresh()

    def open_overview_match(self):
        previous = self._overview
        view = self.overview_view()
        if previous and previous.match_id == view.match_id and view.group and self.replay_panel.select_match(view.match_id):
            self.desktop_shell.show_located_media()

    def open_overview_event(self, row):
        item = self.events.item(row, 0) if 0 <= row < self.events.rowCount() else None
        target = item.data(Qt.ItemDataRole.UserRole) if item else None
        view = self.overview_view()
        if (not target or target.match_id != view.match_id or not 0 <= row < len(view.rows)
                or target != view.rows[row].target):
            return
        if self.replay_panel.locate_overview_media(target):
            self.desktop_shell.show_located_media()

    def open_overview_clip(self, row):
        item = self.clips.item(row, 0) if 0 <= row < self.clips.rowCount() else None
        target = item.data(Qt.ItemDataRole.UserRole) if item else None
        view = self.overview_view()
        if (target and target.match_id == view.match_id and 0 <= row < len(self._overview_clip_rows)
                and self._overview_clip_rows[row][-1] == target and self.replay_panel.locate_overview_media(target)):
            self.desktop_shell.show_located_media()

    @staticmethod
    def _fill_table(table, rows):
        table.setRowCount(len(rows))
        for row, values in enumerate(rows):
            for column, value in enumerate(values):
                table.setItem(row, column, QTableWidgetItem(str(value)))

    def on_failure(self, text):
        self._run_failed = True
        self.reason.setText(text)
        self.status.setText("OBS 连接／运行异常 · 故障回退")

    def on_finished(self):
        self._monitor_state = {**self._monitor_state, "connected": False, "battle_sample_debug": False}
        self._update_score_table()
        self.desktop_shell.sync_broadcast_corner(self._monitor_state)
        self._set_running(False)
        self.full_record_status.setText("连接已关闭，整局录制不再自动控制。" if self.cfg.record_full_matches
                                       else "整局录制未启用。")
        if self._run_failed:
            self.status.setText("OBS 已断开 · 故障回退，请查看原因")
        elif self.worker is not None and self.worker.inspect_only:
            self.status.setText("连接测试成功 · 已断开 · 自动控制未启用")
        else:
            self.status.setText("已停止并断开 · 自动控制未启用")
            report = getattr(getattr(self.worker, "runtime", None), "close_report", {})
            self.reason.setText(report.get("message") or "连接已关闭，可以修改设置或重新开始识别。")
            if report.get("recovery_confirmed") is False:
                self.status.setText("已断开 · 恢复状态仍需确认")
            else:
                self._set_status_tone("")
        self._disconnect_requested = False
        if self.settings_dialog.isVisible():
            self.settings_dialog.status.setText(self.status.text() + "\n" + self.reason.text())
        if self._close_pending:
            QTimer.singleShot(0, self.close)

    def calibrate(self):
        if self.worker is not None and self.worker.isRunning():
            return
        dialog = CalibrationDialog(self.cfg.path(self.calibration_path.text().strip()), self.last_frame, self)
        dialog.exec()
        self.cfg.calibration_path = self.calibration_path.text().strip()
        self.refresh_calibration()
        self.status.setText(self.recognition_status)

    def open_data_dir(self):
        self.storage_panel.open_directory()

    def _refresh_sample_debug_note(self):
        selected = self.collect_battle_samples.isChecked()
        active = self._monitor_state.get("connected") and self._monitor_state.get("battle_sample_debug")
        if active:
            note = "当前连接已启用调试模式，样本仅保存在本机。"
        elif self.cfg.battle_sample_debug:
            note = "下次连接时启用调试模式。"
        else:
            note = "保存并连接后启用调试模式，样本仅保存在本机。"
        self.sample_debug_note.setText(note)
        self.sample_debug_note.setVisible(bool(active or selected))

    def _battle_samples_dir(self) -> Path:
        raw = self.data_dir.text().strip() or self.cfg.data_dir
        return (self.cfg.path(raw) / "battle-samples").resolve()

    def open_battle_samples_dir(self):
        if self._close_pending:
            return
        from .ui_surfaces import repolish
        try:
            target = self._battle_samples_dir()
            exists = target.is_dir()
        except (OSError, ValueError):
            target = None
            exists = False
        if not exists or target is None:
            message = "暂无调试样本。开启调试模式并重新连接后可采集样本。"
            self.reason.setText(message)
            if hasattr(self, "battle_samples_status"):
                self.battle_samples_status.setText(message)
                self.battle_samples_status.setProperty("statusState", "warning")
                repolish(self.battle_samples_status)
                self.battle_samples_status.show()
            if hasattr(self, "settings_dialog") and self.settings_dialog.isVisible():
                self.settings_dialog._set_status(message, "warning")
            return
        if hasattr(self, "battle_samples_status"):
            self.battle_samples_status.clear()
            self.battle_samples_status.hide()
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(target))):
            message = f"无法打开样本文件夹：{target}"
            self.reason.setText(message)
            if hasattr(self, "battle_samples_status"):
                self.battle_samples_status.setText(message)
                self.battle_samples_status.setProperty("statusState", "error")
                repolish(self.battle_samples_status)
                self.battle_samples_status.show()
            if hasattr(self, "settings_dialog") and self.settings_dialog.isVisible():
                self.settings_dialog._set_status(message, "error")

    def export_diagnostics(self):
        if self._close_pending:
            return
        from .diagnostics_dialog import DiagnosticsDialog
        parent = self.settings_dialog if self.settings_dialog.isVisible() else self
        dialog = DiagnosticsDialog(self.cfg, password=self.password.text(), parent=parent)

        def on_exported(saved_path: str):
            message = f"诊断日志已导出：{saved_path}"
            self.reason.setText(message)
            if self.settings_dialog.isVisible():
                self.settings_dialog._set_status(message, "ok")

        dialog.exported.connect(on_exported)
        dialog.exec()

    def closeEvent(self, event):
        if self.updates.request_close():
            self._close_pending = True
            self.reason.setText("正在结束更新操作，完成后退出。")
            event.ignore()
        elif self.setup_wizard is not None and (self.setup_wizard.busy or self.setup_wizard.background_active):
            self._close_pending = True
            self.setup_wizard.reject()
            self.reason.setText("正在完成初始化操作并关闭连接，完成后退出。")
            event.ignore()
        elif self.replay_panel.trash_busy:
            self._close_pending = True
            self.reason.setText("正在结束文件移除操作，未开始的项目会取消。")
            self.replay_panel.close_trash()
            event.ignore()
        elif self.replay_panel.export_clip_ids:
            self._close_pending = True
            self.reason.setText("正在取消导出并关闭文件，完成后退出。")
            self.replay_panel.close_exports()
            event.ignore()
            if not self.replay_panel.export_clip_ids:
                QTimer.singleShot(0, self.close)
        elif self.storage_panel.busy:
            self._close_pending = True
            self.reason.setText("正在完成保存位置操作，连接关闭后退出。")
            event.ignore()
        elif self.password_panel.busy:
            self._close_pending = True
            self.reason.setText("正在完成密码操作；如有凭据访问提示，请先处理该提示。完成后窗口会关闭。")
            event.ignore()
        elif self.worker is not None and self.worker.isRunning():
            self._close_pending = True
            self.worker.command("stop")
            self.reason.setText("正在退出并恢复实时画面；请等待连接关闭。OBS 端回退脚本仍独立运行。")
            event.ignore()
        else:
            self._close_pending = True
            if self.setup_wizard is not None:
                self.setup_wizard.reject()
            self.desktop_shell.shutdown()
            self.analysis_room.shutdown()
            self.replay_panel.shutdown()
            self.password_panel.clear_secret()
            event.accept()


def launch(config_path: str | Path = "config.json") -> int:
    if sys.platform == "darwin":
        # Keep the original Cocoa surface when the analysis room's first
        # WebEngine widget starts GPU composition.
        os.environ.setdefault("QT_WIDGETS_RHI", "1")
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("SplaReplay")
    window = MainWindow(config_path)
    window.show()
    window.updates.enable_repository_stars()
    QTimer.singleShot(0, window.updates.check)
    return app.exec()
