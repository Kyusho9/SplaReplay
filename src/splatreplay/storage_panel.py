"""Storage preferences and explicit OBS directory operations off the UI thread."""
import copy
from pathlib import Path

from PySide6.QtCore import QEvent, QThread, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)
from .input_widgets import ClickSpinBox as QSpinBox, ClickDoubleSpinBox as QDoubleSpinBox
from .choice_controls import ChoiceComboBox
from .config import DEFAULT_RECORDING_DIR, PREFERRED_SETTING_MAX, managed_media_root, recording_directory_help
from .ui_theme import CONTROL_GAP


class _FolderLabel(QLabel):
    def __init__(self):
        super().__init__()
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def _fit_text(self):
        # The collapsed card's form can retain its single-line row height.
        required = self.heightForWidth(self.width())
        if required >= 0 and self.minimumHeight() != required:
            self.setMinimumHeight(required)

    def setText(self, text):
        super().setText(text)
        self._fit_text()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_text()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._fit_text()


class DirectoryWorker(QThread):
    result = Signal(str)
    failed = Signal(str)

    def __init__(self, host, port, password, target=None, parent=None):
        super().__init__(parent)
        self.host, self.port, self.password, self.target = host, port, password, target

    def run(self):
        from .obs import OBSClient
        from .storage import read_record_directory, set_record_directory
        client = OBSClient(self.host, self.port, self.password)
        try:
            client.connect()
            directory = (read_record_directory(client) if self.target is None else
                         set_record_directory(client, self.target, restart_buffer=True))
            self.result.emit(str(directory))
        except Exception as error:
            from .gui import safe_error
            self.failed.emit(safe_error(error, self.password))
        finally:
            try:
                client.close()
            finally:
                self.password = None




_RETENTION_SUMMARY = "自动清理会直接删除过期原片，收藏副本始终保留。"
_RETENTION_DETAIL = "超过局数或天数上限时，从最早的对局开始。单独超过容量上限时，按所选顺序处理。" + _RETENTION_SUMMARY


class StoragePanel(QGroupBox):
    busy_changed = Signal(bool)
    manage_requested = Signal()

    def __init__(self, cfg, credentials_provider, parent=None):
        super().__init__("录像保存与收藏", parent)
        self.cfg = cfg
        self._descriptions_visible = cfg.show_setting_descriptions
        self.credentials_provider = credentials_provider
        self.worker = None
        self._working = False
        self.directory = None
        self._last_actual_error = ""
        self._open_after = False
        self._applied = False
        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.save_path = QLineEdit(cfg.replay_save_dir)
        self.save_path.setMinimumWidth(0)
        self.save_path.setPlaceholderText(f"默认：{DEFAULT_RECORDING_DIR}")
        self.favorite_path = QLineEdit(cfg.favorites_dir)
        self.favorite_path.setMinimumWidth(0)
        self.favorite_path.setPlaceholderText("收藏（随录像文件夹）")
        form.addRow("录像保存位置", self._path_row(self.save_path))
        form.addRow("收藏副本位置", self._path_row(self.favorite_path))
        self.matches = QSpinBox()
        self.matches.setRange(1, max(PREFERRED_SETTING_MAX["retention_matches"], cfg.retention_matches))
        self.matches.setValue(cfg.retention_matches)
        self.matches.setSuffix(" 局")
        self.gigabytes = QDoubleSpinBox()
        self.gigabytes.setRange(0, max(PREFERRED_SETTING_MAX["retention_gb"], cfg.retention_gb))
        self.gigabytes.setDecimals(2)
        self.gigabytes.setSingleStep(0.5)
        self.gigabytes.setSpecialValueText("不限容量")
        self.gigabytes.setSuffix(" GB")
        self.gigabytes.setValue(cfg.retention_gb)
        self.days = QSpinBox()
        self.days.setRange(0, max(PREFERRED_SETTING_MAX["retention_days"], cfg.retention_days))
        self.days.setSpecialValueText("不限天数")
        self.days.setSuffix(" 天")
        self.days.setValue(cfg.retention_days)
        form.addRow("自动回放保留最近", self.matches)
        form.addRow("自动缓存容量上限", self.gigabytes)
        form.addRow("自动缓存保存天数", self.days)
        self.retention_policy = ChoiceComboBox()
        self.retention_policy.addItem("按最早对局清理", "oldest")
        self.retention_policy.addItem("优先清理旧整局录像", "full_first")
        self.retention_policy.setCurrentIndex(self.retention_policy.findData(cfg.retention_policy))
        self.retention_policy.setToolTip("容量超限时使用此顺序。超过保留天数或局数时，按对局日期清理。")
        form.addRow("容量不足时", self.retention_policy)
        layout.addLayout(form)
        actions = QHBoxLayout()
        actions.setSpacing(CONTROL_GAP)
        self.read_button = QPushButton("读取 OBS 位置")
        self.read_button.setToolTip("只读取并核对 OBS 当前录像路径，不会覆盖上方的录像文件夹设置。")
        self.apply_button = QPushButton("立即同步到 OBS…")
        self.apply_button.setToolTip("将上方目标目录写入 OBS 的录像路径并读回确认；已有录像不会移动。")
        self.manage_button = QPushButton("管理存储空间…")
        self.manage_button.clicked.connect(self.manage_requested.emit)
        self.read_button.clicked.connect(self.read_directory)
        self.apply_button.clicked.connect(self.apply_directory)
        actions.addWidget(self.read_button)
        actions.addWidget(self.apply_button)
        actions.addWidget(self.manage_button)
        layout.addLayout(actions)
        self.actual = QLabel("尚未读取 OBS 的实际保存位置。")
        self.actual.setWordWrap(True)
        layout.addWidget(self.actual)
        self.location_note = QLabel()
        self.location_note.setWordWrap(True)
        layout.addWidget(self.location_note)
        self.retention_note = QLabel(_RETENTION_DETAIL if self._descriptions_visible else _RETENTION_SUMMARY)
        self.retention_note.setWordWrap(True)
        layout.addWidget(self.retention_note)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.hide()
        layout.addWidget(self.message)
        folders = QFormLayout()
        folders.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.folder_labels = {}
        self.folder_purposes = {
            "full_matches": "从开场到设定结束点的完整对局", "highlights": "从击杀、阵亡等事件剪出的回放短片",
            "favorites": "点爱心后持久保存的副本", "raw_cache": "OBS 回放缓冲保存的原片，用于合成连杀等短片",
        }
        for key, title in (("full_matches", "整局录像"), ("highlights", "回放短片"),
                           ("favorites", "收藏"), ("raw_cache", "合成用原片")):
            label = _FolderLabel()
            folders.addRow(title, label)
            self.folder_labels[key] = label
        layout.addLayout(folders)
        self.save_path.textChanged.connect(self._refresh_folders)
        self.favorite_path.textChanged.connect(self._refresh_folders)
        self._refresh_folders()

    def effective_directory(self) -> Path:
        value = self.save_path.text().strip()
        if value:
            return self.cfg.path(value).resolve()
        return DEFAULT_RECORDING_DIR.expanduser().resolve()

    def show_message(self, text):
        self.message.setText(text)
        self.message.setVisible(bool(text))

    def set_descriptions_visible(self, enabled: bool):
        self._descriptions_visible = enabled
        self.retention_note.setText(_RETENTION_DETAIL if enabled else _RETENTION_SUMMARY)
        self._refresh_folders()

    def _refresh_folders(self):
        from .storage import storage_layout
        cfg = copy.deepcopy(self.cfg)
        raw_save = self.save_path.text().strip()
        default_dir = DEFAULT_RECORDING_DIR
        cfg.replay_save_dir = raw_save or str(default_dir)
        cfg.favorites_dir = self.favorite_path.text().strip()
        paths = storage_layout(cfg)
        root = paths.get("root") or self.effective_directory()
        managed = managed_media_root(root)
        is_dedicated = root == managed
        default_favorite = managed / "收藏"
        self.save_path.setPlaceholderText(f"默认：{default_dir}")
        self.save_path.setToolTip(raw_save or f"默认专用目录：{root}")
        self.favorite_path.setPlaceholderText(
            "收藏（随录像文件夹）" if is_dedicated else "SplaReplay / 收藏（随录像文件夹）"
        )
        self.favorite_path.setToolTip(
            self.favorite_path.text().strip() or f"自动跟随录像文件夹：{default_favorite}"
        )
        self.location_note.setText(recording_directory_help(root, cfg.favorite_directory if cfg.favorites_dir else None))
        sub_names = {
            "full_matches": "整局", "highlights": "片段", "favorites": "收藏",
            "raw_cache": "原始缓存",
        }
        for key, label in self.folder_labels.items():
            path = paths.get(key)
            if path is None:
                path = (self.cfg.path(cfg.favorites_dir).resolve()
                        if key == "favorites" and cfg.favorites_dir
                        else managed / sub_names[key])
            elif (is_dedicated and (key != "favorites" or not cfg.favorites_dir)
                  and path == root / "SplaReplay" / sub_names[key]):
                path = managed / sub_names[key]
            if path.is_relative_to(root):
                text = str(path.relative_to(root))
            else:
                text = str(path)
            label.setText(f"{text}  ·  {self.folder_purposes[key]}" if self._descriptions_visible else text)
            label.setToolTip(str(path))
        self._refresh_actual()

    def _path_row(self, field):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(CONTROL_GAP)
        field.setToolTip(field.text() or field.placeholderText())
        field.textChanged.connect(lambda text, edit=field: edit.setToolTip(text or edit.placeholderText()))
        button = QPushButton("选择…")
        button.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        button.clicked.connect(lambda: self._choose(field))
        layout.addWidget(field, 1)
        layout.addWidget(button)
        return row

    def _choose(self, field):
        current = field.text().strip()
        if current:
            start = Path(current).expanduser()
        elif field is self.favorite_path:
            start = managed_media_root(self.effective_directory()) / "收藏"
        else:
            start = self.effective_directory()
        while not start.exists() and start != start.parent:
            start = start.parent
        chosen = QFileDialog.getExistingDirectory(self, "选择文件夹", str(start if start.exists() else Path.home()))
        if chosen:
            field.setText(chosen)

    @property
    def busy(self):
        return self._working

    def read_settings(self, cfg):
        cfg.replay_save_dir = self.save_path.text().strip() or str(DEFAULT_RECORDING_DIR)
        cfg.favorites_dir = self.favorite_path.text().strip()
        cfg.retention_matches = self.matches.value()
        cfg.retention_gb = self.gigabytes.value()
        cfg.retention_days = self.days.value()
        cfg.retention_policy = self.retention_policy.currentData()

    def _refresh_actual(self):
        if not self.directory:
            self.actual.setText(self._last_actual_error or "尚未读取 OBS 的实际保存位置。")
            return
        expected = self.effective_directory()
        mismatch = expected != self.directory.resolve()
        if mismatch:
            self.actual.setText(
                f"OBS 实际位置：{self.directory}\n"
                f"与回放助手目标位置（{expected}）不同；可点击“立即同步到 OBS…”，"
                "或下次启用自动时由助手安全同步（不会中断活动录制与缓冲）。"
            )
        else:
            self.actual.setText(f"OBS 实际位置：{self.directory}\n与软件设置一致。")

    def set_actual(self, directory, error=""):
        self.directory = Path(directory).expanduser().resolve() if directory else None
        self._last_actual_error = error or ""
        if self.directory:
            self.cfg._observed_replay_dir = self.directory
        self._refresh_actual()

    def read_directory(self, _checked=False, *, open_after=False):
        self._start(None, open_after)

    def apply_directory(self):
        target = self.effective_directory()
        answer = QMessageBox.question(
            self, "同步录像保存位置",
            f"OBS 普通录像与回放缓冲共用初次落盘位置。\n将把 OBS 录像路径同步为：\n{target}\n\n"
            "回放助手只归档自身内容，你在 OBS 手动录制的文件仍留在根目录原位。\n"
            "若回放缓冲已开启，将短暂停止再重启，当前未保存的缓冲会清空；已有录像不会移动。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            self._start(target, False)

    def _start(self, target, open_after):
        if self.busy:
            return
        host, port, password = self.credentials_provider()
        self._open_after, self._applied = open_after, target is not None
        self.worker = DirectoryWorker(host, port, password, target, self)
        self.worker.result.connect(self._result)
        self.worker.failed.connect(lambda error: self.show_message("位置操作未完成：" + error))
        self.worker.finished.connect(self._finished)
        self.show_message("正在写入并读回核对 OBS 保存位置…" if target else "正在读取 OBS 保存位置…")
        self._working = True
        self.busy_changed.emit(True)
        self.worker.start()

    def _finished(self):
        self._working = False
        self.busy_changed.emit(False)

    def _result(self, directory):
        self.set_actual(directory)
        if self._applied:
            if self.save_path.text().strip():
                self.save_path.setText(directory)
            self.show_message("OBS 保存位置已写入并读回确认。已有录像保留在原处。")
        else:
            self.show_message("已读取 OBS 的实际保存位置；上方回放目录设置保持不变。")
        if self._open_after:
            self._open_known_directory()

    def open_directory(self):
        # The app setting (or default ~/Movies/SplaReplay) is authoritative.
        # Opening it never depends on OBS running or opens an unrelated OBS folder.
        path = self.effective_directory()
        try:
            path.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        except OSError as exc:
            self.show_message(f"无法打开录像目录：{exc}")

    def _open_known_directory(self):
        if self.directory and self.directory.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.directory)))
        elif self.directory:
            self.show_message("OBS 的保存目录尚不存在；首次保存后会创建，或先同步该位置。")
