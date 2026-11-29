"""Non-modal sharing controls; all media reads and encoding run off Qt's UI thread."""
from __future__ import annotations

import math
from pathlib import Path
import threading

from PySide6.QtCore import QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
     QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QProgressBar, QPushButton, QVBoxLayout, QWidget,
)

from .choice_controls import ChoiceComboBox as QComboBox
from .input_widgets import ClickDoubleSpinBox
from .share_export import ExportCancelled, ExportOptions, export_media, make_plan, probe_media
from .ui_surfaces import CARD_PADDING, RangeArrow, install_dialog_style, repolish

from .ui_theme import CONTROL_GAP


def size_text(value):
    return f"{value/1024/1024:.1f} MB" if value >= 1024*1024 else f"{value/1024:.0f} KB"


class _ExportWorker(QThread):
    result = Signal(object)
    failed = Signal(str)
    cancelled = Signal()
    progress = Signal(int)

    def __init__(self, role, source=None, *, info=None, options=None, destination=None, parent=None):
        super().__init__(parent)
        self.role, self.source = role, source
        self.info, self.options, self.destination = info, options, destination
        self.cancel_event = threading.Event()

    def run(self):
        try:
            if self.role == "probe":
                value = probe_media(self.source, self.cancel_event)
            else:
                value = export_media(self.info, self.options, self.destination, self.cancel_event,
                                     lambda x: self.progress.emit(round(x*100)))
            self.result.emit(value)
        except ExportCancelled:
            self.cancelled.emit()
        except Exception as exc:
            self.failed.emit(str(exc))

    def cancel(self):
        self.cancel_event.set()


class ShareExportDialog(QDialog):
    """Caller retains source clip protection until QDialog.finished is emitted.

    `initial_range` is a pair of seconds within the selected file. Closing while
    probing or encoding cancels the process and waits asynchronously for its
    thread to finish before this dialog emits finished / releases that lease.
    """

    completed = Signal(dict)
    busy_changed = Signal(bool)

    def __init__(self, entry, kind="gif", parent=None, initial_range=None):
        super().__init__(parent)
        if kind not in {"gif", "video"}:
            raise ValueError("导出类型无效")
        self.entry, self.kind = entry, kind
        self.source_path = Path(entry.path).resolve()
        self.clip_id = entry.clip_id
        self.initial_range = initial_range
        self.info = None
        self._worker = None
        self._close_pending = False
        self._busy = False
        self._output = None
        self.setWindowTitle("转换为 GIF" if kind == "gif" else "压缩视频 · MP4")
        self.setModal(False)
        self.setMinimumWidth(440)
        self.resize(660, 650)
        layout = QVBoxLayout(self)
        header = QVBoxLayout()
        header.setSpacing(4)
        title = QLabel("转换为 GIF" if kind == "gif" else "压缩视频")
        title.setWordWrap(True)
        title.setMinimumWidth(0)
        title.setProperty("role", "heading")
        header.addWidget(title)
        selected = QLabel(entry.title)
        selected.setWordWrap(True)
        selected.setMinimumWidth(0)
        selected.setProperty("role", "subtitle")
        header.addWidget(selected)
        self.media_label = QLabel("正在读取实际视频尺寸、时长与音轨…")
        self.media_label.setWordWrap(True)
        self.media_label.setMinimumWidth(0)
        self.media_label.setProperty("role", "hint")
        header.addWidget(self.media_label)
        layout.addLayout(header)
        self.options_widget = QWidget()
        self.options_widget.setProperty("role", "card")
        form = QFormLayout(self.options_widget)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.start = ClickDoubleSpinBox()
        self.end = ClickDoubleSpinBox()
        for spin in (self.start, self.end):
            spin.setRange(0, max(1., entry.duration_ms/1000))
            spin.setDecimals(2)
            spin.setSuffix(" 秒")
            spin.valueChanged.connect(self._update_estimate)
        time_range = QWidget()
        range_row = QHBoxLayout(time_range)
        range_row.setContentsMargins(0, 0, 0, 0)
        range_row.setSpacing(CONTROL_GAP)
        range_row.addWidget(self.start)
        range_row.addWidget(RangeArrow(time_range))
        range_row.addWidget(self.end)
        range_row.addStretch()
        self.start.setAccessibleName("开始时间（秒）")
        self.end.setAccessibleName("结束时间（秒）")
        form.addRow("时间范围", time_range)
        self.resolution = QComboBox()
        self.resolution.setMinimumWidth(160)
        for value in ((320, 480, 640) if kind == "gif" else (360, 480, 720, 1080)):
            self.resolution.addItem(f"宽 {value} 像素" if kind == "gif" else f"{value}p", value)
        self.resolution.setCurrentIndex(self.resolution.findData(480 if kind == "gif" else 720))
        form.addRow("画面大小" if kind == "gif" else "清晰度", self.resolution)
        self.fps = QComboBox()
        self.fps.setMinimumWidth(160)
        for rate in ((15, 24, 30, 50) if kind == "gif" else (24, 30, 45, 50, 60)):
            self.fps.addItem(f"{rate} 帧 / 秒", rate)
        self.fps.setCurrentIndex(self.fps.findData(24 if kind == "gif" else 30))
        form.addRow("流畅度", self.fps)
        self.colors = QComboBox(self.options_widget)
        self.colors.setMinimumWidth(160)
        for text, value in (("精简 · 64 色", 64), ("均衡 · 128 色", 128), ("细腻 · 256 色", 256)):
            self.colors.addItem(text, value)
        self.colors.setCurrentIndex(1)
        if kind == "gif":
            form.addRow("颜色", self.colors)
        else:
            self.colors.hide()
        for combo in (self.resolution, self.fps, self.colors):
            combo.currentIndexChanged.connect(self._update_estimate)
        layout.addWidget(self.options_widget)
        self.estimate = QLabel("读取视频后显示预计大小")
        self.estimate.setWordWrap(True)
        self.estimate.setMinimumWidth(0)
        self.estimate.setProperty("role", "result")
        layout.addWidget(self.estimate)
        note = QLabel("GIF 没有声音。短一点、小一点会更容易分享；高帧率会增大文件，最多导出 30 秒。"
                      "实际流畅度也受分享平台影响。"
                      if kind == "gif" else
                      "保留原片声音，按所选清晰度和帧率压缩。大小按目标码率估算，静态画面通常更小。")
        note.setWordWrap(True)
        note.setMinimumWidth(0)
        note.setProperty("role", "hint")
        from .settings_design import Disclosure
        layout.addWidget(Disclosure("关于画质与文件大小", note))
        output_group = QVBoxLayout()
        output_group.setSpacing(CONTROL_GAP)
        path_row = QHBoxLayout()
        path_row.setSpacing(CONTROL_GAP)
        self.destination = QLineEdit(str(self._default_destination()))
        self.destination.setMinimumWidth(0)
        self.destination.setAccessibleName("导出保存路径")
        self.destination.setToolTip(self.destination.text())
        self.destination.textChanged.connect(self.destination.setToolTip)
        self.browse = QPushButton("保存到…")
        self.browse.clicked.connect(self._browse)
        path_row.addWidget(self.destination, 1)
        path_row.addWidget(self.browse)
        output_group.addLayout(path_row)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.setAccessibleName("导出进度")
        output_group.addWidget(self.progress)
        self.progress_label = QLabel()
        self.progress_label.setWordWrap(True)
        self.progress_label.setMinimumWidth(0)
        self.progress_label.setProperty("role", "hint")
        output_group.addWidget(self.progress_label)
        self.progress.valueChanged.connect(lambda value: self.progress_label.setText(f"正在导出 · {value}%"))
        self.status = QLabel("原视频会保留，导出结果另存为新文件。")
        self.status.setWordWrap(True)
        self.status.setMinimumWidth(0)
        self.status.setProperty("role", "statusBar")
        output_group.addWidget(self.status)
        layout.addLayout(output_group)
        layout.addStretch()
        actions = QHBoxLayout()
        actions.setSpacing(CONTROL_GAP)
        self.export_button = QPushButton("转换为 GIF" if kind == "gif" else "开始压缩")
        self.export_button.clicked.connect(self.start_export)
        self.cancel_button = QPushButton("取消导出")
        self.cancel_button.clicked.connect(self.cancel_export)
        self.open_button = QPushButton("打开结果文件夹")
        self.open_button.setEnabled(False)
        self.open_button.clicked.connect(self.open_output_folder)
        self.close_button = QPushButton("关闭")
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.open_button)
        actions.addStretch()
        for button in (self.close_button, self.cancel_button, self.export_button):
            actions.addWidget(button)
        layout.addLayout(actions)
        install_dialog_style(self, primary=(self.export_button,),
                             flexible=(self.resolution, self.fps, self.colors))
        self.open_button.setProperty("role", "quiet")
        repolish(self.open_button)
        for spin in (self.start, self.end):
            spin.setMinimumWidth(84)
            spin.setMaximumWidth(124)
        form.setContentsMargins(*CARD_PADDING)
        self._set_busy(False)
        QTimer.singleShot(0, self._probe)

    def _set_status(self, text, state=""):
        self.status.setText(text)
        self.status.setProperty("statusState", state)
        repolish(self.status)

    @property
    def busy(self):
        return self._busy

    def _default_destination(self):
        tag, suffix = ("GIF", ".gif") if self.kind == "gif" else ("分享版", ".mp4")
        path = self.source_path.with_name(f"{self.source_path.stem}-{tag}{suffix}")
        number = 2
        while path.exists() or path.is_symlink():
            path = self.source_path.with_name(f"{self.source_path.stem}-{tag}-{number}{suffix}")
            number += 1
        return path

    def _probe(self):
        if self._close_pending:
            return
        self._start_worker(_ExportWorker("probe", self.source_path, parent=self))

    def _set_busy(self, busy):
        changed = self._busy != busy
        self._busy = busy
        self.options_widget.setEnabled(not busy and self.info is not None)
        self.destination.setEnabled(not busy)
        self.browse.setEnabled(not busy)
        self.export_button.setEnabled(not busy and self.info is not None)
        self.cancel_button.setEnabled(busy and self._worker is not None and self._worker.role == "export")
        exporting = busy and self._worker is not None and self._worker.role == "export"
        self.cancel_button.setVisible(exporting)
        self.open_button.setVisible(self._output is not None)
        self.progress.setVisible(exporting)
        self.progress_label.setVisible(exporting)
        self.export_button.setText(("转换中…" if self.kind == "gif" else "压缩中…") if exporting else
                                   "转换为 GIF" if self.kind == "gif" else "开始压缩")
        if changed:
            self.busy_changed.emit(busy)
        if not busy:
            self._update_estimate()

    def _start_worker(self, worker):
        self._worker = worker
        worker.result.connect(self._result)
        worker.failed.connect(lambda message: self._set_status("未完成：" + message, "error"))
        worker.cancelled.connect(lambda: self._set_status("已取消，原视频和已有文件均保留。"))
        worker.progress.connect(self.progress.setValue)
        worker.finished.connect(self._worker_finished)
        self._set_busy(True)
        worker.start()

    def _result(self, value):
        if self._worker.role == "probe":
            self.info = value
            self.media_label.setText(f"原片 {value.width}×{value.height} · {value.fps:g} 帧/秒 · "
                                     f"{value.duration:.2f} 秒 · {size_text(value.size)}")
            # Spin boxes round to centiseconds; never round a source's last
            # playable instant beyond its actual packet duration.
            last = math.floor(value.duration*100)/100
            start, end = 0., min(6., last) if self.kind == "gif" else last
            if (isinstance(self.initial_range, (tuple, list)) and len(self.initial_range) == 2
                    and all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
                            for x in self.initial_range)):
                start = max(0., min(float(self.initial_range[0]), last-.1))
                end = min(last, float(self.initial_range[1]))
                if end <= start:
                    end = min(last, start+6.)
            for spin in (self.start, self.end):
                spin.setMaximum(last)
            self.start.setValue(start)
            self.end.setValue(end)
            self._update_estimate()
        else:
            self._output = Path(value["path"])
            self.progress.setValue(100)
            self._set_status(f"已生成 {self._output.name} · 实际 {size_text(value['bytes'])} · "
                             f"{value['width']}×{value['height']}，{value['duration']:.2f} 秒", "ok")
            self.open_button.setEnabled(True)
            self.completed.emit(value)

    def _worker_finished(self):
        worker, self._worker = self._worker, None
        worker.deleteLater()
        self._set_busy(False)
        if self._close_pending:
            super().reject()

    def _options(self):
        return ExportOptions(self.kind, self.start.value(), self.end.value(), self.fps.currentData(),
                             self.resolution.currentData() if self.kind == "video" else 720,
                             self.resolution.currentData() if self.kind == "gif" else 480,
                             self.colors.currentData())

    def _update_estimate(self, *_args):
        if self.info is None:
            return
        try:
            plan = make_plan(self.info, self._options())
            amount = (f"粗估 {size_text(plan.estimate_low)}–{size_text(plan.estimate_high)}，随画面复杂度变化"
                      if self.kind == "gif" else f"预计约 {size_text(plan.estimated_bytes)}，以实际结果为准")
            self.estimate.setText(f"实际输出 {plan.width}×{plan.height} · {plan.fps:g} 帧/秒 · "
                                  f"{plan.duration:.2f} 秒\n{amount}")
            self.estimate.setProperty("state", "")
            repolish(self.estimate)
            self.export_button.setEnabled(not self._busy)
        except ValueError as exc:
            self.estimate.setText(str(exc))
            self.estimate.setProperty("state", "error")
            repolish(self.estimate)
            self.export_button.setEnabled(False)

    def _browse(self):
        suffix = "GIF (*.gif)" if self.kind == "gif" else "MP4 (*.mp4)"
        path, _ = QFileDialog.getSaveFileName(self, "选择新的分享文件", self.destination.text(), suffix,
                                             options=QFileDialog.Option.DontConfirmOverwrite)
        if path:
            self.destination.setText(path)

    def start_export(self):
        if self._busy or self.info is None:
            return
        try:
            options = self._options()
            make_plan(self.info, options)
            path = Path(self.destination.text().strip()).expanduser()
            if not path.name:
                raise ValueError("请选择保存位置")
            if path.exists() or path.is_symlink() or path.resolve() == self.source_path:
                raise ValueError("目标文件已存在，请换一个新文件名")
            self.progress.setValue(0)
            self._set_status("正在准备或生成分享文件，可继续使用回放助手；多个任务会依次导出，关闭窗口可取消。")
            self._start_worker(_ExportWorker("export", info=self.info, options=options,
                                             destination=path, parent=self))
        except ValueError as exc:
            self._set_status(str(exc), "error")

    def cancel_export(self):
        if self._worker is not None:
            self._worker.cancel()
            self.cancel_button.setEnabled(False)
            self._set_status("正在取消并清理本次未完成的文件…")

    def open_output_folder(self):
        if self._output is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._output.parent)))

    def reject(self):
        if self._worker is not None:
            self._close_pending = True
            self.cancel_export()
            self.close_button.setEnabled(False)
            return
        self._close_pending = True
        super().reject()

    def closeEvent(self, event):
        if self._worker is not None:
            self.reject()
            event.ignore()
        else:
            self._close_pending = True
            super().closeEvent(event)

    def accept(self):
        self.reject()
