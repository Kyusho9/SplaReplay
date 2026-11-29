"""Scoped diagnostic export dialog with background match listing and ZIP export."""
from __future__ import annotations

import copy
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, QThread, Signal, Qt
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QProgressBar, QPushButton, QRadioButton,
    QSizePolicy, QVBoxLayout, QWidget,
)

from .setting_controls import SwitchCheckBox
from .ui_surfaces import CARD_PADDING, install_dialog_style, repolish
from .ui_theme import CONTROL_GAP


# Retain background threads until finished if the dialog closes early while listing.
_DETACHED_WORKERS: set[QThread] = set()


def _release_worker(worker: QThread) -> None:
    _DETACHED_WORKERS.discard(worker)
    worker.deleteLater()


class DiagnosticMatchesWorker(QThread):
    loaded = Signal(list)
    failed = Signal(str)

    def __init__(self, cfg, password: str | None = None, parent=None):
        super().__init__(parent)
        self.cfg = copy.deepcopy(cfg)
        self.password = password

    def run(self):
        try:
            from . import diagnostics
            self.loaded.emit(diagnostics.list_diagnostic_matches(self.cfg))
        except Exception as error:
            from .gui import safe_error
            self.failed.emit(safe_error(error, self.password))
        finally:
            self.password = None


class DiagnosticsExportWorker(QThread):
    succeeded = Signal(str)
    failed = Signal(str)

    def __init__(
        self,
        cfg,
        target: str | Path,
        *,
        match_ids: list[str] | None,
        include_general: bool,
        password: str | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.cfg = copy.deepcopy(cfg)
        self.target = Path(target)
        self.match_ids = list(match_ids) if match_ids is not None else None
        self.include_general = bool(include_general)
        self.password = password

    def run(self):
        try:
            from . import diagnostics
            saved = diagnostics.export(self.cfg, self.target, match_ids=self.match_ids,
                                       include_general=self.include_general, known_secret=self.password)
            self.succeeded.emit(str(saved))
        except Exception as error:
            from .gui import safe_error
            self.failed.emit(safe_error(error, self.password))
        finally:
            self.password = None


class DiagnosticsDialog(QDialog):
    """Choose match scope and export a sanitized diagnostic ZIP off the UI thread."""

    exported = Signal(str)

    def __init__(self, cfg, *, password: str = "", parent=None):
        super().__init__(parent)
        self.cfg = copy.deepcopy(cfg)
        self._password = password or ""
        self._loading = True
        self._load_error = ""
        self._exporting = False
        self._closing = False
        self._matches: list[tuple[str, str]] = []
        self._list_worker: DiagnosticMatchesWorker | None = None
        self._export_worker: DiagnosticsExportWorker | None = None
        self.saved_path: str = ""

        self.setWindowTitle("导出诊断日志 · SplaReplay")
        self.setModal(True)
        self.setMinimumWidth(420)
        self.resize(540, 560)

        root = QVBoxLayout(self)

        header = QVBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(4)
        heading = QLabel("导出诊断日志")
        heading.setProperty("role", "heading")
        header.addWidget(heading)
        subtitle = QLabel("选择要打包的对局范围。始终附带脱敏后的配置与软件版本，绝不含录像、截图或密码。")
        subtitle.setWordWrap(True)
        subtitle.setProperty("role", "hint")
        header.addWidget(subtitle)
        root.addLayout(header)

        scope_card = QWidget()
        scope_card.setProperty("role", "card")
        scope_layout = QVBoxLayout(scope_card)
        scope_layout.setContentsMargins(*CARD_PADDING)
        scope_layout.setSpacing(10)

        scope_title = QLabel("对局记录范围")
        scope_title.setProperty("role", "cardTitle")
        scope_layout.addWidget(scope_title)

        self.scope_group = QButtonGroup(self)
        self.recent_radio = QRadioButton("最近 3 场对局（默认）")
        self.recent_radio.setChecked(True)
        self.recent_radio.setAccessibleName("导出最近 3 场对局（默认）")
        self.custom_radio = QRadioButton("指定具体场次")
        self.custom_radio.setAccessibleName("复选指定具体场次")
        self.scope_group.addButton(self.recent_radio)
        self.scope_group.addButton(self.custom_radio)

        scope_layout.addWidget(self.recent_radio)
        recent_hint = QLabel("自动附带最近 3 场对局的事件与片段登记，适合大多数连接与识别排障。")
        recent_hint.setWordWrap(True)
        recent_hint.setContentsMargins(28, 0, 0, 0)
        recent_hint.setProperty("role", "hint")
        scope_layout.addWidget(recent_hint)

        scope_layout.addWidget(self.custom_radio)

        self.custom_container = QWidget()
        custom_layout = QVBoxLayout(self.custom_container)
        custom_layout.setContentsMargins(28, 0, 0, 0)
        custom_layout.setSpacing(CONTROL_GAP)

        list_toolbar = QHBoxLayout()
        list_toolbar.setContentsMargins(0, 0, 0, 0)
        list_toolbar.setSpacing(CONTROL_GAP)
        self.selection_summary = QLabel("正在读取可导出的对局列表…")
        self.selection_summary.setWordWrap(True)
        self.selection_summary.setProperty("role", "hint")
        list_toolbar.addWidget(self.selection_summary, 1)

        self.select_all_button = QPushButton("全选")
        self.select_all_button.setProperty("role", "quiet")
        self.select_all_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.select_all_button.clicked.connect(lambda: self._set_all_checked(True))
        list_toolbar.addWidget(self.select_all_button)

        self.clear_all_button = QPushButton("清空")
        self.clear_all_button.setProperty("role", "quiet")
        self.clear_all_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.clear_all_button.clicked.connect(lambda: self._set_all_checked(False))
        list_toolbar.addWidget(self.clear_all_button)
        custom_layout.addLayout(list_toolbar)

        self.match_list = QListWidget()
        self.match_list.setAccessibleName("可导出的对局场次列表")
        self.match_list.setMinimumHeight(130)
        self.match_list.setMaximumHeight(220)
        self.match_list.itemChanged.connect(self._refresh_state)
        custom_layout.addWidget(self.match_list)

        scope_layout.addWidget(self.custom_container)
        root.addWidget(scope_card, 1)

        options_card = QWidget()
        options_card.setProperty("role", "card")
        options_layout = QVBoxLayout(options_card)
        options_layout.setContentsMargins(*CARD_PADDING)
        options_layout.setSpacing(10)

        options_title = QLabel("附带内容")
        options_title.setProperty("role", "cardTitle")
        options_layout.addWidget(options_title)

        self.include_general = SwitchCheckBox("附带最近一般运行事件")
        self.include_general.setChecked(True)
        self.include_general.setAccessibleName("附带最近一般运行事件")
        options_layout.addWidget(self.include_general)

        general_hint = QLabel("默认开启。包含启动、OBS 连接、缓冲核验与非对局阶段的全局状态事件。")
        general_hint.setWordWrap(True)
        general_hint.setProperty("role", "hint")
        options_layout.addWidget(general_hint)

        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.NoFrame)
        divider.setFixedHeight(1)
        divider.setProperty("role", "divider")
        options_layout.addWidget(divider)

        fixed_note = QLabel(
            "始终随附：脱敏后的配置摘要（自动隐藏密码）、应用与依赖版本。\n"
            "绝不包含：录像文件、截图、识别模板、OBS 推流码或密码。"
        )
        fixed_note.setWordWrap(True)
        fixed_note.setProperty("role", "hint")
        options_layout.addWidget(fixed_note)
        root.addWidget(options_card)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedHeight(6)
        self.progress.setTextVisible(False)
        self.progress.hide()
        root.addWidget(self.progress)

        self.status = QLabel("准备就绪。")
        self.status.setWordWrap(True)
        self.status.setProperty("role", "statusBar")
        root.addWidget(self.status)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(CONTROL_GAP)
        footer.addStretch(1)
        self.cancel_button = QPushButton("取消")
        self.cancel_button.setProperty("role", "quiet")
        self.cancel_button.clicked.connect(self.reject)
        self.export_button = QPushButton("导出 ZIP…")
        self.export_button.setDefault(True)
        self.export_button.clicked.connect(self._choose_and_export)
        footer.addWidget(self.cancel_button)
        footer.addWidget(self.export_button)
        root.addLayout(footer)

        self.recent_radio.toggled.connect(self._refresh_state)
        self.custom_radio.toggled.connect(self._refresh_state)
        self.include_general.toggled.connect(self._refresh_state)

        install_dialog_style(self, primary=(self.export_button,), toggles=(self.include_general,))
        self.cancel_button.setProperty("role", "quiet")
        repolish(self.cancel_button)

        self._refresh_state()
        self._start_list_matches()

    def selected_match_ids(self) -> list[str] | None:
        """Return None for the default recent-3 scope, or the checked match IDs."""
        if self.recent_radio.isChecked():
            return None
        chosen = []
        for index in range(self.match_list.count()):
            item = self.match_list.item(index)
            if item.checkState() == Qt.CheckState.Checked:
                match_id = item.data(Qt.ItemDataRole.UserRole)
                if match_id:
                    chosen.append(str(match_id))
        return chosen

    def _set_status(self, text: str, state: str = ""):
        self.status.setText(text)
        if self.status.property("statusState") != state:
            self.status.setProperty("statusState", state)
            repolish(self.status)

    def _set_all_checked(self, checked: bool):
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        with QSignalBlocker(self.match_list):
            for index in range(self.match_list.count()):
                item = self.match_list.item(index)
                if item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                    item.setCheckState(state)
        self._refresh_state()

    def _start_list_matches(self):
        worker = DiagnosticMatchesWorker(self.cfg, password=self._password)
        self._list_worker = worker
        worker.loaded.connect(self._on_matches_loaded)
        worker.failed.connect(self._on_matches_failed)
        worker.finished.connect(lambda w=worker: self._on_list_finished(w))
        worker.start()

    def _on_matches_loaded(self, items: list):
        if self._closing:
            return
        self._loading = False
        self._load_error = ""
        self._matches = list(items)
        with QSignalBlocker(self.match_list):
            self.match_list.clear()
            for match_id, label in self._matches:
                row = QListWidgetItem(label)
                row.setData(Qt.ItemDataRole.UserRole, match_id)
                row.setToolTip(f"{label}（ID：{match_id}）")
                row.setFlags(
                    Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsUserCheckable
                )
                row.setCheckState(Qt.CheckState.Unchecked)
                self.match_list.addItem(row)
        self._refresh_state()

    def _on_matches_failed(self, message: str):
        if self._closing:
            return
        self._loading = False
        self._load_error = message
        self._refresh_state()

    def _on_list_finished(self, worker: DiagnosticMatchesWorker):
        if self._list_worker is worker:
            self._list_worker = None
        _release_worker(worker)

    def _refresh_state(self, *_args):
        custom = self.custom_radio.isChecked()
        self.custom_container.setVisible(custom)
        controls_enabled = not self._exporting
        self.recent_radio.setEnabled(controls_enabled)
        self.custom_radio.setEnabled(controls_enabled)
        self.include_general.setEnabled(controls_enabled)
        self.cancel_button.setEnabled(controls_enabled)
        self.progress.setVisible(self._exporting or (custom and self._loading))

        total = len(self._matches)
        checked_ids = self.selected_match_ids() if custom else None
        checked_count = len(checked_ids) if checked_ids is not None else 0

        self.match_list.setEnabled(controls_enabled and not self._loading and total > 0)
        self.select_all_button.setEnabled(controls_enabled and not self._loading and total > 0 and checked_count < total)
        self.clear_all_button.setEnabled(controls_enabled and not self._loading and checked_count > 0)

        if self._loading:
            self.selection_summary.setText("正在读取可导出的对局列表…")
        elif self._load_error:
            self.selection_summary.setText(f"读取对局列表失败：{self._load_error}")
        elif total == 0:
            self.selection_summary.setText("暂无可勾选的历史对局；可切换回“最近 3 场对局（默认）”仅导出配置与一般运行事件。")
        else:
            self.selection_summary.setText(f"共 {total} 场（新到旧），已选 {checked_count} 场。")

        can_export = controls_enabled and (not custom or (not self._loading and checked_count > 0))
        self.export_button.setEnabled(can_export)

        if self._exporting:
            self._set_status("正在后台打包诊断日志，请稍候…")
        elif custom and self._loading:
            self._set_status("正在读取可导出的对局列表…")
        elif custom and self._load_error:
            self._set_status("无法加载对局列表；请改用“最近 3 场对局（默认）”导出。", "warning")
        elif custom and total == 0:
            self._set_status("暂无可指定的对局，已禁用保存；可选择默认范围导出配置与运行事件。", "warning")
        elif custom and checked_count == 0:
            self._set_status("请至少勾选 1 场对局后再保存。", "warning")
        else:
            scope_desc = "最近 3 场对局" if not custom else f"已选的 {checked_count} 场对局"
            general_desc = " + 一般运行事件" if self.include_general.isChecked() else ""
            self._set_status(f"将导出：{scope_desc}{general_desc}、脱敏配置与版本信息。")

    def _choose_and_export(self):
        if not self.export_button.isEnabled() or self._exporting:
            return
        match_ids = self.selected_match_ids()
        if match_ids is not None and not match_ids:
            self._refresh_state()
            return
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        default_name = f"splatreplay-diagnostics-{stamp}.zip"
        path, _ = QFileDialog.getSaveFileName(self, "导出诊断日志", default_name, "ZIP (*.zip)")
        if not path:
            return
        self._exporting = True
        self._refresh_state()
        worker = DiagnosticsExportWorker(
            self.cfg,
            Path(path),
            match_ids=match_ids,
            include_general=self.include_general.isChecked(),
            password=self._password,
        )
        self._export_worker = worker
        worker.succeeded.connect(self._on_export_succeeded)
        worker.failed.connect(self._on_export_failed)
        worker.finished.connect(lambda w=worker: self._on_export_finished(w))
        worker.start()

    def _on_export_succeeded(self, saved_path: str):
        self._exporting = False
        self.saved_path = saved_path
        self.exported.emit(saved_path)
        self._set_status(f"诊断日志已导出：{saved_path}", "ok")
        self.accept()

    def _on_export_failed(self, message: str):
        self._exporting = False
        self._refresh_state()
        self._set_status("导出失败：" + message, "error")

    def _on_export_finished(self, worker: DiagnosticsExportWorker):
        if self._export_worker is worker:
            self._export_worker = None
        _release_worker(worker)

    def _detach_list_worker(self):
        self._closing = True
        worker = self._list_worker
        if worker is not None and worker.isRunning():
            _DETACHED_WORKERS.add(worker)
            try:
                worker.loaded.disconnect(self._on_matches_loaded)
                worker.failed.disconnect(self._on_matches_failed)
            except (RuntimeError, TypeError):
                pass
            self._list_worker = None

    def reject(self):
        if self._exporting:
            self._set_status("正在打包诊断日志，请等待完成…")
            return
        self._detach_list_worker()
        self._password = ""
        super().reject()

    def accept(self):
        self._detach_list_worker()
        self._password = ""
        super().accept()

    def closeEvent(self, event):
        if self._exporting:
            self._set_status("正在打包诊断日志，请等待完成…")
            event.ignore()
            return
        self._detach_list_worker()
        self._password = ""
        super().closeEvent(event)
