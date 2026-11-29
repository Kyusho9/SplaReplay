"""First-use OBS setup, with explicit preparation and read-only readiness checks."""
from __future__ import annotations

import copy
from dataclasses import fields
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, QThread, QTimer, QUrl, Signal, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFileDialog, QFormLayout, QFrame,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QSizePolicy,
    QStackedWidget, QVBoxLayout, QWidget,
)

from .platform_labels import CREDENTIAL_STORE
from .choice_controls import ChoiceComboBox as QComboBox
from .config import (
    DEFAULT_RECORDING_DIR, FULL_RECORD_END_LABELS, FULL_RECORDING_BRIEF, FULL_RECORDING_HELP, recording_directory_help,
)
from .input_widgets import ClickSpinBox
from .setup_inventory import (
    InventoryWatcher, MISSING_ROLE, choice_available, inventory_signature, scene_options, source_options, sync_combo,
)
from .tutorial_panel import SetupTutorialPanel
from .audio_sources import live_audio_error, parse_live_audio_inputs
from .audio_source_dialog import AudioSourceDialog
from .setting_controls import SwitchCheckBox
from .settings_interface_colors import ArtworkControls, InterfaceColorControls
from .ui_surfaces import CARD_PADDING, install_dialog_style, repolish

from .ui_theme import CONTROL_GAP, ROW_GAP, SECTION_GAP


class SetupWorker(QThread):
    result = Signal(str, dict)
    failed = Signal(str)

    def __init__(self, operation, cfg, password, parent=None):
        super().__init__(parent)
        self.operation, self.cfg, self.password = operation, copy.deepcopy(cfg), password

    def run(self):
        from .obs import OBSClient
        from . import setup_obs
        from .gui import safe_error
        client = None
        try:
            options = {"event_subscriptions": 1 | 2 | 4 | 8 | (1 << 16)} if self.operation == "probe" else {}
            client = OBSClient(self.cfg.obs_host, self.cfg.obs_port, self.password or None, **options)
            client.connect()
            from .setup_probe import probe_sources
            function = {"discover": setup_obs.discover_setup, "prepare": setup_obs.prepare_setup,
                        "check": setup_obs.check_setup, "probe": probe_sources}[self.operation]
            result = function(client, self.cfg)
            self.result.emit(self.operation, result)
        except Exception as error:
            self.failed.emit(safe_error(error, self.password))
        finally:
            try:
                if client is not None:
                    client.close()
            except Exception as error:
                self.failed.emit("关闭初始化连接时：" + safe_error(error, self.password))
            finally:
                self.password = None


class OnboardingDialog(QDialog):
    busy_changed = Signal(bool)
    save_requested = Signal(object, str)

    def __init__(self, cfg, password="", parent=None, *, from_settings=False):
        super().__init__(parent)
        from .ui_theme import install_system_theme
        install_system_theme()
        self.cfg = copy.deepcopy(cfg)
        self.from_settings = from_settings
        self._optional_notes = []
        self.worker = None
        self._working = False
        self._saving = False
        self._close_requested = False
        self.discovery = None
        self.preparation = None
        self.readiness = None
        self._guard_script = ""
        self._active_operation = ""
        self._inventory_worker = None
        self._inventory_workers = set()
        self._inventory_generation = 0
        self._inventory_online = False
        self._buffer_readback_missing = False
        self._watch_enabled = False
        self._pending_inventory = None
        self._pending_done = None
        self._operation_generation = 0
        self._page_layouts = []
        self._inventory_defer = QTimer(self)
        self._inventory_defer.setSingleShot(True)
        self._inventory_defer.timeout.connect(self._flush_inventory)
        self.setWindowTitle("首次配置向导 · SplaReplay")
        self.setModal(True)
        self.setMinimumWidth(460)
        self.resize(800, 680)
        layout = QVBoxLayout(self)
        self.step_titles = ["连接 OBS", "游戏画面", "自动准备", "检测与脚本", "完成配置"]
        steps = QHBoxLayout()
        steps.setSpacing(CONTROL_GAP)
        self.step_buttons = []
        for index, title in enumerate(self.step_titles):
            button = QPushButton(f"{index+1}  {title}")
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setMinimumWidth(36)
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            button.setProperty("role", "step")
            button.setAccessibleName(f"步骤 {index+1}：{title}")
            button.clicked.connect(lambda _checked=False, page=index: self._go(page))
            steps.addWidget(button, 1)
            self.step_buttons.append(button)
        layout.addLayout(steps)
        self.heading = QLabel()
        self.heading.setWordWrap(True)
        self.heading.setMinimumWidth(0)
        self.heading.setProperty("role", "heading")
        layout.addWidget(self.heading)
        self.pages = QStackedWidget()
        self.content_row = QHBoxLayout()
        self.content_row.setSpacing(SECTION_GAP)
        self.content_row.addWidget(self.pages, 1)
        layout.addLayout(self.content_row, 1)
        inventory_row = QHBoxLayout()
        inventory_row.setSpacing(CONTROL_GAP)
        self.inventory_status = QLabel("连接成功后，场景与源会自动同步。")
        self.inventory_status.setWordWrap(True)
        self.inventory_status.setMinimumWidth(0)
        self.inventory_status.setProperty("role", "hint")
        inventory_row.addWidget(self.inventory_status, 1)
        self.refresh_inventory_button = QPushButton("立即刷新列表")
        self.refresh_inventory_button.clicked.connect(self._refresh_inventory_now)
        inventory_row.addWidget(self.refresh_inventory_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self._inventory_row = inventory_row
        self.status = QLabel("先连接当前电脑上已打开的 OBS。检测连接只读取信息。")
        self.status.setWordWrap(True)
        self.status.setMinimumWidth(0)
        self.status.setProperty("role", "statusBar")
        layout.addWidget(self.status)
        self._connection_page(password)
        self._source_page()
        self._page_layouts[1].insertLayout(1, inventory_row)
        self._prepare_page()
        self._checks_page()
        self._finish_page()
        self.tutorial = SetupTutorialPanel()
        from .settings_design import Disclosure
        self.tutorial_fold = Disclosure("操作演示", self.tutorial)
        self.tutorial_fold.button.setChecked(self.cfg.show_setting_descriptions)
        self._show_tutorial_step(0)
        footer = QHBoxLayout()
        footer.setSpacing(CONTROL_GAP)
        self.cancel = QPushButton("稍后配置")
        self.cancel.setAutoDefault(False)
        self.cancel.clicked.connect(self.reject)
        footer.addWidget(self.cancel)
        footer.addStretch()
        self.back = QPushButton("上一步")
        self.back.setAutoDefault(False)
        self.back.clicked.connect(lambda: self._go(self.pages.currentIndex()-1))
        self.next = QPushButton("下一步")
        self.next.clicked.connect(self._next)
        self.next.setDefault(True)
        footer.addWidget(self.back)
        footer.addWidget(self.next)
        layout.addLayout(footer)
        self.pages.currentChanged.connect(self._refresh)
        self.pages.currentChanged.connect(self._show_tutorial_step)
        # Native form controls retain their ownership/signals inside a shared card surface.
        for page_layout in self._page_layouts:
            for position in range(page_layout.count()-1, -1, -1):
                form = page_layout.itemAt(position).layout()
                if not isinstance(form, QFormLayout):
                    continue
                page_layout.takeAt(position)
                form.setParent(None)
                card = QWidget()
                card.setProperty("role", "card")
                card.setLayout(form)
                form.setContentsMargins(*CARD_PADDING)
                page_layout.insertWidget(position, card)
        install_dialog_style(
            self,
            primary=(self.next,),
            toggles=(self.remember, self.sync_obs_buffer, self.record_full),
            flexible=(self.source, self.live_scene, self.appearance.preset_combo),
        )
        self.cancel.setProperty("role", "quiet")
        repolish(self.cancel)
        self._update_step_labels()
        self._refresh()

    @property
    def busy(self):
        return self._working or self._saving or (self._pending_done is not None and self.background_active)

    @property
    def background_active(self):
        return bool(self._inventory_workers)

    def _optional_note(self, label, brief=None):
        self._optional_notes.append((label, label.text(), brief))
        if brief is not None and not self.cfg.show_setting_descriptions:
            label.setText(brief)
        label.setVisible(self.cfg.show_setting_descriptions or bool(brief))

    def set_descriptions_visible(self, enabled):
        self.cfg.show_setting_descriptions = enabled
        for label, detail, brief in self._optional_notes:
            if brief is not None:
                label.setText(detail if enabled else brief)
            label.setVisible(enabled or bool(brief))
        self.tutorial_fold.button.setChecked(enabled)

    def _page(self, text, brief=""):
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 0, CONTROL_GAP, 0)
        box.setSpacing(SECTION_GAP)
        self._page_layouts.append(box)
        if text or brief:
            label = QLabel(text)
            self._optional_note(label, brief)
            label.setWordWrap(True)
            label.setMinimumWidth(0)
            label.setProperty("role", "hint")
            box.addWidget(label)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        self.pages.addWidget(scroll)
        return box

    def _card(self, spacing=CONTROL_GAP):
        card = QWidget()
        card.setProperty("role", "card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(*CARD_PADDING)
        layout.setSpacing(spacing)
        return card, layout

    def _set_status(self, text, state=""):
        self.status.setText(text)
        self.status.setProperty("statusState", state)
        self.status.setVisible(bool(text.strip()))
        repolish(self.status)

    def _show_tutorial_step(self, index):
        self.tutorial.set_step(index)
        self._place_tutorial()

    def _place_tutorial(self):
        wide = self.width() >= 1000
        fold = self.tutorial_fold
        host = self if wide else self.pages.currentWidget().widget()
        if fold.parentWidget() is not host:
            fold.setParent(host)
            if wide:
                self.content_row.addWidget(fold, 0, Qt.AlignmentFlag.AlignTop)
            else:
                box = self._page_layouts[self.pages.currentIndex()]
                box.insertWidget(max(0, box.count()-1), fold)
        fold.setMinimumWidth(0)
        fold.setMaximumWidth(340 if wide else 16777215)
        fold.setVisible(self.tutorial.has_content)

    def _connection_page(self, password):
        box = self._page("在 OBS「工具 → WebSocket 服务器设置」中启用服务器，并保留身份验证。"
                         "填入连接信息后即可查找游戏源。配置完成后，在概览点「开始自动回放」。",
                         "在 OBS 启用 WebSocket 服务器，填入连接信息后检测。")
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.host = QLineEdit(self.cfg.obs_host)
        self.host.setMinimumWidth(0)
        self.host.setAccessibleName("OBS 本机地址")
        self.port = ClickSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(self.cfg.obs_port)
        self.port.setAccessibleName("OBS WebSocket 端口")
        self.password = QLineEdit(password)
        self.password.setMinimumWidth(0)
        self.password.setPlaceholderText("输入 OBS 的连接密码")
        self.password.setAccessibleName("OBS 连接密码")
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.remember = QCheckBox(f"保存密码到{CREDENTIAL_STORE}，下次自动填写")
        self.remember.setChecked(self.cfg.remember_password)
        form.addRow("本机地址", self.host)
        form.addRow("端口", self.port)
        form.addRow("密码", self.password)
        form.addRow(self.remember)
        box.addLayout(form)
        self.discover_button = QPushButton("检测连接并查找游戏源")
        self.discover_button.clicked.connect(lambda: self._start("discover"))
        box.addWidget(self.discover_button)
        from .settings_design import Disclosure
        ws_manual_card, ws_manual_box = self._card(spacing=6)
        ws_manual_text = QLabel(
            "1. 打开 OBS，进入「工具 → WebSocket 服务器设置」。\n"
            "2. 勾选“开启 WebSocket 服务器”并保持“开启身份验证”（默认端口 4455）。\n"
            "3. 点击“显示连接信息”复制密码，填回上方密码栏后再点检测连接。"
        )
        ws_manual_text.setWordWrap(True)
        ws_manual_text.setMinimumWidth(0)
        ws_manual_text.setProperty("role", "hint")
        ws_manual_box.addWidget(ws_manual_text)
        self.ws_manual_fold = Disclosure("手动开启 OBS WebSocket 步骤", ws_manual_card)
        box.addWidget(self.ws_manual_fold)
        box.addStretch()
        for signal in (self.host.textChanged, self.port.valueChanged, self.password.textChanged):
            signal.connect(self._connection_changed)

    def _source_page(self):
        box = self._page("选择已经出现在 OBS 中的原始游戏画面。回放助手将为回放建立独立场景和媒体源，"
                         "游戏源与采集设备本身仍由 OBS 提供。")
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.source = QComboBox()
        self.live_scene = QComboBox()
        for combo in (self.source, self.live_scene):
            combo.setMinimumWidth(0)
            combo.setMinimumContentsLength(8)
            combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.audio = QLineEdit("、".join(self.cfg.live_audio_inputs))
        self.audio.setMinimumWidth(0)
        self.audio.setPlaceholderText("发出游戏声音的 OBS 源；多个名称用、分隔")
        self.audio.setToolTip(self.audio.text())
        self.audio.textChanged.connect(self.audio.setToolTip)
        audio_row = QWidget()
        audio_layout = QHBoxLayout(audio_row)
        audio_layout.setContentsMargins(0, 0, 0, 0)
        audio_layout.setSpacing(CONTROL_GAP)
        audio_layout.addWidget(self.audio, 1)
        self.choose_audio = QPushButton("从 OBS 选择…")
        self.choose_audio.clicked.connect(self._choose_audio)
        audio_layout.addWidget(self.choose_audio)
        initial_dir = self.cfg.replay_save_dir.strip() or str(DEFAULT_RECORDING_DIR)
        self.directory = QLineEdit(initial_dir)
        self.directory.setMinimumWidth(0)
        self.directory.setPlaceholderText(f"默认：{DEFAULT_RECORDING_DIR}")
        self.directory.setToolTip(self.directory.text())
        self.directory.textChanged.connect(self.directory.setToolTip)
        self.directory_row = QWidget()
        row_layout = QHBoxLayout(self.directory_row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(CONTROL_GAP)
        row_layout.addWidget(self.directory, 1)
        choose = QPushButton("选择…")
        choose.clicked.connect(self._choose_directory)
        row_layout.addWidget(choose)
        form.addRow("原始游戏画面", self.source)
        form.addRow("实时游戏场景", self.live_scene)
        form.addRow("游戏声音源", audio_row)
        box.addLayout(form)
        notes = QVBoxLayout()
        notes.setSpacing(CONTROL_GAP)
        self.audio_help = QLabel("选择在 OBS 混音器中随游戏发声、电平会跳动的源，例如采集卡自带音频或单独的采集卡声音。"
                                 "回放时按设置压低或静音这些实时游戏声，返回游戏后恢复；不要选麦克风或回放媒体。")
        self.audio_help.setWordWrap(True)
        self.audio_help.setMinimumWidth(0)
        self.audio_help.setProperty("role", "hint")
        self._optional_note(self.audio_help)
        notes.addWidget(self.audio_help)
        self.audio_warning = QLabel()
        self.audio_warning.setWordWrap(True)
        self.audio_warning.setMinimumWidth(0)
        self.audio_warning.setProperty("role", "warningBox")
        notes.addWidget(self.audio_warning)
        self.source_hint = QLabel("尚未检测到游戏源。先在上一步检测连接。")
        self.source_hint.setWordWrap(True)
        self.source_hint.setMinimumWidth(0)
        self.source_hint.setProperty("role", "statusBar")
        notes.addWidget(self.source_hint)
        box.addLayout(notes)
        box.addStretch()
        for signal in (self.source.currentIndexChanged, self.live_scene.currentIndexChanged):
            signal.connect(self._source_changed)
        self.audio.textChanged.connect(self._audio_changed)
        self.directory.textChanged.connect(self._directory_changed)

    def _prepare_page(self):
        box = self._page("点击下面的按钮后，回放助手会创建或复用回放场景与媒体源，写入并读回核对录像目录，"
                         "核对或同步回放缓冲，并生成已填好参数的回退脚本。当前游戏画面不会被切走。"
                         "正在录制、直播或使用缓冲时，需要先完成当前任务再修改输出设置。",
                         "OBS 空闲时可准备场景、录像目录和回放缓冲。")
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.addRow("录像保存位置", self.directory_row)
        box.addLayout(form)
        self.directory_help = QLabel()
        self.directory_help.setWordWrap(True)
        self.directory_help.setMinimumWidth(0)
        self.directory_help.setProperty("role", "hint")
        self._optional_note(self.directory_help)
        box.addWidget(self.directory_help)
        self.obs_directory_hint = QLabel()
        self.obs_directory_hint.setWordWrap(True)
        self.obs_directory_hint.setMinimumWidth(0)
        self.obs_directory_hint.setProperty("role", "hint")
        self.obs_directory_hint.hide()
        box.addWidget(self.obs_directory_hint)

        options_card, options_box = self._card(spacing=10)
        options_title = QLabel("自动准备选项")
        options_title.setProperty("role", "cardTitle")
        options_box.addWidget(options_title)

        self.sync_obs_buffer = SwitchCheckBox(f"自动同步 OBS 回放缓冲（{self.cfg.buffer_seconds:g} 秒）")
        self.sync_obs_buffer.setChecked(bool(getattr(self.cfg, "sync_obs_buffer", True)))
        self.sync_obs_buffer.setAccessibleName("自动同步 OBS 回放缓冲秒数")
        options_box.addWidget(self.sync_obs_buffer)
        sync_buffer_note = QLabel(
            f"默认开启。允许向导与启用自动时把 OBS 回放缓冲同步为 {self.cfg.buffer_seconds:g} 秒；"
            "关闭后不改动 OBS 缓冲设置，但仍会自动读回核验实际长度。"
        )
        sync_buffer_note.setWordWrap(True)
        sync_buffer_note.setMinimumWidth(0)
        sync_buffer_note.setProperty("role", "hint")
        self._optional_note(sync_buffer_note)
        options_box.addWidget(sync_buffer_note)

        organize_note = QLabel("自动准备会将回放助手的转场组件归入 OBS 分组。")
        organize_note.setWordWrap(True)
        organize_note.setMinimumWidth(0)
        organize_note.setProperty("role", "hint")
        self._optional_note(organize_note)
        options_box.addWidget(organize_note)

        self.sync_obs_buffer.toggled.connect(self._prepare_option_changed)
        box.addWidget(options_card)

        self.prepare_summary = QLabel()
        self.prepare_summary.setWordWrap(True)
        self.prepare_summary.setMinimumWidth(0)
        self.prepare_summary.setProperty("role", "result")
        box.addWidget(self.prepare_summary)
        action_group = QVBoxLayout()
        action_group.setSpacing(CONTROL_GAP)
        self.prepare_button = QPushButton("自动准备 OBS")
        self.prepare_button.clicked.connect(lambda: self._start("prepare"))
        action_group.addWidget(self.prepare_button)
        self.prepare_result = QLabel("准备操作会即时作用于 OBS；关闭向导不会删除已经建立的回放场景。")
        self.prepare_result.setWordWrap(True)
        self.prepare_result.setMinimumWidth(0)
        self.prepare_result.setProperty("role", "statusBar")
        action_group.addWidget(self.prepare_result)
        box.addLayout(action_group)

        from .settings_design import Disclosure
        prep_manual_card, prep_manual_box = self._card(spacing=6)
        prep_manual_text = QLabel(
            "如果当前 OBS 版本限制或忙碌导致无法自动写入，可在 OBS 中手动设置后重新核验：\n"
            "• 录像路径：OBS「设置 → 输出 → 录像路径」设为上方目标目录（普通录像与回放缓冲共用此初次落盘位置）。\n"
            f"• 回放缓存：OBS「设置 → 输出 → 回放缓存」勾选启用，时长设为 {self.cfg.buffer_seconds:g} 秒；首次启用后请重启 OBS。"
        )
        prep_manual_text.setWordWrap(True)
        prep_manual_text.setMinimumWidth(0)
        prep_manual_text.setProperty("role", "hint")
        prep_manual_box.addWidget(prep_manual_text)
        self.prepare_manual_fold = Disclosure("如需手动配置 OBS 录像路径与回放缓存", prep_manual_card)
        box.addWidget(self.prepare_manual_fold)
        box.addStretch()
        self._refresh_directory_help()

    def _checks_page(self):
        box = self._page("首次使用还需把下面的回退脚本添加到 OBS「工具 → 脚本 → ＋」。"
                         "该文件已填好场景、音源和路径，不需要逐项填写。已有脚本检查通过时不必替换；"
                         "需要替换时先移除旧脚本条目，再添加新文件，避免同时运行两份回退。"
                         "首次启用回放缓冲后，OBS 可能需要重开一次，再回来检查。",
                         "在 OBS「工具 → 脚本」添加下方脚本。让游戏画面动起来并发出声音，再运行检测。")
        script_card, script_box = self._card()
        self.guard_path = QLineEdit()
        self.guard_path.setReadOnly(True)
        self.guard_path.setMinimumWidth(0)
        self.guard_path.setPlaceholderText("完成“自动准备”后生成脚本路径")
        script_box.addWidget(self.guard_path)
        row = QHBoxLayout()
        row.setSpacing(CONTROL_GAP)
        self._open_guard_button = QPushButton("打开脚本所在文件夹")
        self._open_guard_button.clicked.connect(self._open_guard)
        self._copy_guard_button = QPushButton("复制脚本路径")
        self._copy_guard_button.clicked.connect(self._copy_guard)
        row.addWidget(self._open_guard_button)
        row.addWidget(self._copy_guard_button)
        script_box.addLayout(row)
        box.addWidget(script_card)

        probe_card, probe_box = self._card()
        criteria = QLabel("检测前让游戏画面动起来，并播放菜单音效或游戏音乐。自动检测会检查连续画面、OBS 音量信号和两个场景中的源配置。"
                          "通过标准：能读取变化的画面；选中的音源未静音、有可用音轨，并收到声音信号。")
        criteria.setWordWrap(True)
        criteria.setMinimumWidth(0)
        criteria.setProperty("role", "hint")
        self._optional_note(criteria)
        probe_box.addWidget(criteria)
        self.probe_button = QPushButton("检测画面与声音 · 约 5 秒")
        self.probe_button.clicked.connect(lambda: self._start("probe"))
        probe_box.addWidget(self.probe_button)
        self.source_verified = QCheckBox("画面检测通过：有连续变化的帧，两个场景均保留游戏源")
        self.source_verified.setChecked(self.cfg.source_activity_verified)
        self.source_verified.setEnabled(False)
        self.source_verified.hide()
        self.source_result = QLabel()
        self.source_result.setWordWrap(True)
        self.source_result.setMinimumWidth(0)
        self.source_result.setProperty("role", "result")
        probe_box.addWidget(self.source_result)
        self.probe_results = QLabel("尚未检测。主机未开机或画面静止时不会判定为通过。")
        self.probe_results.setWordWrap(True)
        self.probe_results.setMinimumWidth(0)
        self.probe_results.setProperty("role", "hint")
        probe_box.addWidget(self.probe_results)
        self.source_verified.toggled.connect(self._refresh_source_result)
        self._refresh_source_result()
        box.addWidget(probe_card)

        confirm_card, confirm_box = self._card()
        confirmation_heading = QLabel("需要你确认")
        confirmation_heading.setProperty("role", "cardTitle")
        confirm_box.addWidget(confirmation_heading)
        self.audio_verified = QCheckBox("已试听：游戏声清楚且无回声")
        self.audio_verified.setChecked(self.cfg.audio_verified)
        self.audio_verified.setToolTip("确认只有一份游戏声音，没有双重声或回声。")
        self.exclusive_verified = QCheckBox("仅由回放助手保存回放缓冲")
        self.exclusive_verified.setToolTip("自动运行期间，不同时手动保存或使用其他自动保存插件。")
        self.exclusive_verified.setChecked(self.cfg.buffer_exclusive_verified)
        self.buffer_manual_verified = QCheckBox()
        self.buffer_manual_verified.setChecked(bool(self.cfg.buffer_duration_verified))
        for widget in (
            self.source_verified,
            self.audio_verified,
            self.exclusive_verified,
            self.buffer_manual_verified,
        ):
            widget.toggled.connect(self._invalidate_readiness)
        confirm_box.addWidget(self.source_verified)
        self.source_verified.hide()
        confirm_box.addWidget(self.audio_verified)
        audio_note = QLabel("确认只有一份游戏声音，没有双重声或回声。")
        audio_note.setWordWrap(True)
        audio_note.setMinimumWidth(0)
        audio_note.setContentsMargins(33, 0, 0, 0)
        audio_note.setProperty("role", "hint")
        self._optional_note(audio_note)
        confirm_box.addWidget(audio_note)
        confirm_box.addWidget(self.exclusive_verified)
        exclusive_note = QLabel("自动运行期间，不同时手动保存缓冲，也不使用其他自动保存插件。")
        exclusive_note.setWordWrap(True)
        exclusive_note.setMinimumWidth(0)
        exclusive_note.setContentsMargins(33, 0, 0, 0)
        exclusive_note.setProperty("role", "hint")
        self._optional_note(exclusive_note)
        confirm_box.addWidget(exclusive_note)
        confirm_box.addWidget(self.buffer_manual_verified)
        self.buffer_manual_note = QLabel()
        self.buffer_manual_note.setWordWrap(True)
        self.buffer_manual_note.setMinimumWidth(0)
        self.buffer_manual_note.setContentsMargins(33, 0, 0, 0)
        self.buffer_manual_note.setProperty("role", "hint")
        confirm_box.addWidget(self.buffer_manual_note)
        self._refresh_legacy_buffer_confirm()
        box.addWidget(confirm_card)

        check_group = QVBoxLayout()
        check_group.setSpacing(CONTROL_GAP)
        self.check_button = QPushButton("重新检查脚本、画面与运行条件")
        self.check_button.clicked.connect(lambda: self._start("check"))
        check_group.addWidget(self.check_button)
        self.check_results = QLabel("回放缓冲长度、录像路径与脚本均由系统自动读回核验；未完成的画面或试听项目会逐项列出。")
        self.check_results.setWordWrap(True)
        self.check_results.setMinimumWidth(0)
        self.check_results.setProperty("role", "statusBar")
        check_group.addWidget(self.check_results)
        box.addLayout(check_group)

        from .settings_design import Disclosure
        script_manual_card, script_manual_box = self._card(spacing=6)
        script_manual_text = QLabel(
            "• 添加回退脚本：OBS「工具 → 脚本 → ＋」选择上方生成的 Lua 文件（参数已自动填好）。\n"
            "• 替换旧脚本：先在列表中移除旧条目，再点「＋」添加新文件。\n"
            "• 缓冲或路径未通过：检查 OBS「设置 → 输出 → 录像路径 / 回放缓存」；首次启用回放缓存后重开 OBS 再重新检查。"
        )
        script_manual_text.setWordWrap(True)
        script_manual_text.setMinimumWidth(0)
        script_manual_text.setProperty("role", "hint")
        script_manual_box.addWidget(script_manual_text)
        self.script_manual_fold = Disclosure("手动添加回退脚本与排查步骤", script_manual_card)
        box.addWidget(self.script_manual_fold)
        box.addStretch()

    def _finish_page(self):
        save_hint = "保存时会一并应用设置页草稿。" if self.from_settings else ""
        box = self._page(save_hint, brief=save_hint)
        self.finish_summary = QLabel()
        self.finish_summary.setWordWrap(True)
        self.finish_summary.setMinimumWidth(0)
        self.finish_summary.setProperty("role", "result")
        box.addWidget(self.finish_summary)
        appearance_card, appearance_box = self._card()
        appearance_title = QLabel("软件外观")
        appearance_title.setProperty("role", "cardTitle")
        appearance_box.addWidget(appearance_title)
        self.appearance = InterfaceColorControls()
        self.appearance.load(self.cfg)
        appearance_title.setBuddy(self.appearance.scheme_combo)
        self.appearance.setToolTip("保存后应用外观，以后可在设置的「画面与声音」中更换。")
        appearance_box.addWidget(self.appearance)
        self.artwork_pack = ArtworkControls()
        pack_card, pack_box = self._card(spacing=ROW_GAP)
        pack_title = QLabel("美化包（可选）")
        pack_title.setProperty("role", "cardTitle")
        pack_title.setBuddy(self.artwork_pack.choose)
        pack_box.addWidget(pack_title)
        pack_note = QLabel("如果你不知道美化包是什么，就不用选。")
        pack_note.setWordWrap(True)
        pack_note.setMinimumWidth(0)
        pack_note.setProperty("role", "hint")
        self._optional_note(pack_note)
        pack_box.addWidget(pack_note)
        self.artwork_pack.load(self.cfg)
        pack_box.addWidget(self.artwork_pack)
        options_card, options_box = self._card(spacing=SECTION_GAP)
        record_group = QVBoxLayout()
        record_group.setSpacing(CONTROL_GAP)
        self.record_full = QCheckBox("保存每局完整录像（可选）")
        self.record_full.setChecked(self.cfg.record_full_matches)
        self.record_full.setToolTip(FULL_RECORDING_HELP)
        record_group.addWidget(self.record_full)
        recording_note = QLabel(FULL_RECORDING_HELP)
        recording_note.setWordWrap(True)
        recording_note.setMinimumWidth(0)
        recording_note.setContentsMargins(33, 0, 0, 0)
        recording_note.setProperty("role", "hint")
        self._optional_note(recording_note, FULL_RECORDING_BRIEF)
        record_group.addWidget(recording_note)
        self.full_record_end = QComboBox()
        self.full_record_end.setAccessibleName("整局录制结束点")
        for key, label in FULL_RECORD_END_LABELS.items():
            self.full_record_end.addItem(label, key)
        self.full_record_end.setCurrentIndex(self.full_record_end.findData(self.cfg.full_record_end))
        self.full_record_end.setSegmented()
        self.full_record_end.setVisible(self.record_full.isChecked())
        self.record_full.toggled.connect(self.full_record_end.setVisible)
        record_group.addWidget(self.full_record_end)
        options_box.addLayout(record_group)
        divider = QFrame()
        divider.setProperty("role", "divider")
        divider.setFixedHeight(1)
        options_box.addWidget(divider)
        run_group = QVBoxLayout()
        run_group.setSpacing(CONTROL_GAP)
        self.run_after = QCheckBox("保存后开始自动回放")
        self.run_after.setChecked(False)
        run_group.addWidget(self.run_after)
        self.run_after_reason = QLabel()
        self.run_after_reason.setWordWrap(True)
        self.run_after_reason.setMinimumWidth(0)
        self.run_after_reason.setContentsMargins(33, 0, 0, 0)
        self.run_after_reason.setProperty("role", "hint")
        run_group.addWidget(self.run_after_reason)
        options_box.addLayout(run_group)
        box.addWidget(options_card)
        box.addWidget(appearance_card)
        box.addWidget(pack_card)
        box.addStretch()

    def _refresh_source_result(self, *_args):
        passed = self.source_verified.isChecked()
        self.source_result.setText("✓ 画面检测通过 · 连续画面与游戏源配置正常" if passed else
                                   "○ 画面待检测 · 开启游戏后点击“检测画面与声音”")
        self.source_result.setProperty("state", "ok" if passed else "pending")
        repolish(self.source_result)

    def _refresh_legacy_buffer_confirm(self):
        if not hasattr(self, "buffer_manual_verified"):
            return
        seconds = f"{float(self.cfg.buffer_seconds):.2f}".rstrip("0").rstrip(".")
        self.buffer_manual_verified.setText(
            f"已手动启用 OBS 回放缓存并设为 {seconds} 秒（旧版 OBS 兼容确认）"
        )
        note = (
            "当前 OBS 缺少 GetProfileParameter 接口，无法自动读回缓冲设置。"
            f"请手动打开 OBS「设置 → 输出 → 回放缓存」，勾选启用并设为 {seconds} 秒"
            "（首次启用后请重开 OBS），确认后再勾选此项。"
        )
        self.buffer_manual_verified.setToolTip(note)
        self.buffer_manual_note.setText(note)
        visible = bool(self._buffer_readback_missing)
        self.buffer_manual_verified.setVisible(visible)
        self.buffer_manual_note.setVisible(visible)

    @staticmethod
    def _detect_buffer_readback_support(result) -> bool | None:
        requests = result.get("inventory", {}).get("version", {}).get("availableRequests")
        if not isinstance(requests, list):
            return None
        return "GetProfileParameter" in requests

    def _update_step_labels(self):
        if hasattr(self, "step_buttons"):
            compact = self.width() < 720
            for i, button in enumerate(self.step_buttons):
                button.setText(str(i+1) if compact else f"{i+1}  {self.step_titles[i]}")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_step_labels()
        if hasattr(self, "tutorial_fold"):
            self._place_tutorial()

    def _choose_audio(self):
        inventory = (self.discovery or {}).get("inventory", {})
        dialog = AudioSourceDialog(self._selected_audio_names(), inventory.get("inputs", []),
                                   self.cfg.media_input, self.cfg.overlay_input, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.audio.setText("、".join(dialog.selected_names()))

    def _connection_changed(self, *_args):
        self._operation_generation += 1
        self._watch_enabled = False
        self._stop_inventory()
        self._inventory_online = False
        self._buffer_readback_missing = False
        self.inventory_status.setText("连接设置已变化，请重新检测连接。")
        self._clear_result("discover")
        self._refresh_obs_directory_hint()
        if hasattr(self, "source_verified"):
            self.source_verified.setChecked(False)
            self.audio_verified.setChecked(False)
            self.exclusive_verified.setChecked(False)
            self.buffer_manual_verified.setChecked(False)
            self.probe_results.setText("连接已变化，请重新检测画面与声音。")
        self.cfg.buffer_duration_verified = False
        self._refresh()

    def _effective_directory(self) -> Path:
        raw = self.directory.text().strip()
        return self.cfg.path(raw).resolve() if raw else DEFAULT_RECORDING_DIR.expanduser().resolve()

    def _refresh_directory_help(self):
        if not hasattr(self, "directory_help"):
            return
        target = self._effective_directory()
        self.directory_help.setText(recording_directory_help(
            target, self.cfg.favorite_directory if self.cfg.favorites_dir else None))
        self._refresh_obs_directory_hint()

    def _refresh_obs_directory_hint(self):
        if not hasattr(self, "obs_directory_hint"):
            return
        observed = (self.discovery or {}).get("inventory", {}).get("record_directory")
        if not observed:
            self.obs_directory_hint.hide()
            return
        obs_path = Path(observed).expanduser().resolve()
        target = self._effective_directory()
        if obs_path == target:
            self.obs_directory_hint.setText(f"已读取 OBS 当前录像路径：{obs_path}（与上方目标一致）。")
        else:
            self.obs_directory_hint.setText(
                f"已读取 OBS 当前录像路径：{obs_path}（未覆盖上方目标目录）；"
                f"点击“自动准备 OBS”后会写入目标目录 {target} 并读回确认，已有录像不会移动。"
            )
        self.obs_directory_hint.show()

    def _prepare_option_changed(self, *_args):
        self.preparation = self.readiness = None
        self._refresh()

    def _directory_changed(self, *_args):
        self.preparation = self.readiness = None
        if hasattr(self, "guard_path"):
            self._guard_script = ""
            self.guard_path.clear()
            self.guard_path.setToolTip("")
        self._refresh_directory_help()
        self._refresh()

    def _source_changed(self, *_args):
        self._audio_changed()
        if hasattr(self, "source_verified"):
            self.source_verified.setChecked(False)
            self.probe_results.setText("画面或声音设置已变化，请重新检测。")

    def _audio_changed(self, *_args):
        self.preparation = self.readiness = None
        if hasattr(self, "guard_path"):
            self._guard_script = ""
            self.guard_path.clear()
            self.guard_path.setToolTip("")
        if hasattr(self, "audio_verified"):
            self.audio_verified.setChecked(False)
            self.probe_results.setText("游戏声音源已变化，请重新检测并试听。")
        self._refresh()

    def _invalidate_readiness(self, *_args):
        self.readiness = None
        self._refresh()

    def _choose_directory(self):
        start = self._effective_directory()
        while not start.exists() and start != start.parent:
            start = start.parent
        value = QFileDialog.getExistingDirectory(self, "选择录像保存位置", str(start if start.exists() else Path.home()))
        if value:
            self.directory.setText(value)

    def _open_guard(self):
        if self._guard_script:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self._guard_script).parent)))

    def _copy_guard(self):
        if self._guard_script:
            QApplication.clipboard().setText(self._guard_script)
            self._set_status("已复制回退脚本路径到剪贴板。", "ok")

    def _read(self):
        cfg = copy.deepcopy(self.cfg)
        cfg.obs_host, cfg.obs_port = self.host.text().strip(), self.port.value()
        cfg.remember_password = self.remember.isChecked()
        cfg.source_name = str(self.source.currentData() or "") if self.source.count() else self.cfg.source_name
        cfg.live_scene = str(self.live_scene.currentData() or "") if self.live_scene.count() else self.cfg.live_scene
        cfg.live_audio_inputs = self._selected_audio_names()
        cfg.replay_save_dir = self.directory.text().strip() or str(DEFAULT_RECORDING_DIR)
        cfg.sync_obs_buffer = self.sync_obs_buffer.isChecked()
        cfg.record_full_matches = self.record_full.isChecked()
        cfg.full_record_end = self.full_record_end.currentData()
        self.appearance.write_to(cfg)
        self.artwork_pack.write_to(cfg)
        cfg.source_activity_verified = self.source_verified.isChecked()
        cfg.audio_verified = self.audio_verified.isChecked()
        cfg.buffer_exclusive_verified = self.exclusive_verified.isChecked()
        if self._buffer_readback_missing and hasattr(self, "buffer_manual_verified"):
            cfg.buffer_duration_verified = self.buffer_manual_verified.isChecked()
        return cfg

    def _start(self, operation):
        if self.busy:
            return
        self._operation_generation += 1
        generation = self._operation_generation
        self._pause_inventory()
        self._active_operation = operation
        self._clear_result(operation)
        self._refresh()
        try:
            cfg = self._read()
            cfg.validate()
            if operation != "discover" and (not self.discovery or not self._mapping_available()):
                raise ValueError("先检测连接并选择原始游戏画面与实时场景。")
        except Exception as error:
            self._set_status(str(error), "error")
            self._resume_inventory()
            return
        self.cfg = cfg
        self._working = True
        self.busy_changed.emit(True)
        self.worker = SetupWorker(operation, cfg, self.password.text(), self)
        self.worker.result.connect(lambda name, value: self._result(name, value)
                                   if generation == self._operation_generation and not self._close_requested else None)
        self.worker.failed.connect(lambda message: self._failed(message)
                                   if generation == self._operation_generation and not self._close_requested else None)
        self.worker.finished.connect(self._finished)
        self._set_status({"discover": "正在读取 OBS 的场景与源…", "prepare": "正在准备 OBS 并核对结果…",
                          "check": "正在检查脚本和运行条件…",
                          "probe": "正在采样画面和声音，请操作游戏并让游戏发声…"}[operation])
        self._refresh()
        self.worker.start()

    def _clear_result(self, operation):
        self.readiness = None
        if operation == "probe":
            self.source_verified.setChecked(False)
            self.audio_verified.setChecked(False)
            self.probe_results.setText("正在采样；本次检测完成后显示结果。")
        if operation in {"discover", "prepare"}:
            self.preparation = None
            self._guard_script = ""
            self.guard_path.clear()
            self.guard_path.setToolTip("")
        if operation == "discover":
            self.discovery = None
            self._buffer_readback_missing = False

    @staticmethod
    def _check_text(result):
        lines = []
        for item in result.get("checks", []):
            if not isinstance(item, dict):
                continue
            label = item.get("label", item.get("name", "检查项目"))
            lines.append(("✓ " if item.get("ok") else "待完成 · ") + str(label) +
                         ("：" + str(item["detail"]) if item.get("detail") else ""))
        lines.extend(str(item) for item in result.get("warnings", []))
        return "\n".join(lines)

    def _updates(self, result):
        allowed = {field.name for field in fields(self.cfg) if not field.name.startswith("_")}
        for key, value in result.get("config_updates", {}).items():
            if key in allowed:
                setattr(self.cfg, key, value)

    def _set_buffer_manual_checked(self, checked: bool):
        if not hasattr(self, "buffer_manual_verified"):
            return
        blocked = self.buffer_manual_verified.blockSignals(True)
        try:
            self.buffer_manual_verified.setChecked(bool(checked))
        finally:
            self.buffer_manual_verified.blockSignals(blocked)

    def _result(self, operation, result):
        self._updates(result)
        readback_support = self._detect_buffer_readback_support(result)
        if readback_support is False:
            self._buffer_readback_missing = True
        elif readback_support is True:
            self._buffer_readback_missing = False
            self._set_buffer_manual_checked(False)
        if (
            self._buffer_readback_missing
            and "buffer_duration_verified" in result.get("config_updates", {})
        ):
            self._set_buffer_manual_checked(self.cfg.buffer_duration_verified)
        if operation != "discover" and result.get("inventory"):
            inventory = result["inventory"]
            self.discovery = {**(self.discovery or {}), "inventory": inventory,
                              "source_options": source_options(inventory.get("inputs", []), self.cfg)}
            sync_combo(self.source, self.discovery["source_options"])
            sync_combo(self.live_scene, scene_options(inventory))
            self._inventory_online = True
        if operation == "discover":
            self.discovery = result
            self._inventory_online = True
            inventory = result.get("inventory", {})
            options = result.get("source_options", [])
            source = self.cfg.source_name or result.get("suggested_source", "")
            scene = self.cfg.live_scene or result.get("suggested_live_scene", inventory.get("current_scene", ""))
            sync_combo(self.source, options, preferred=source if not self.source.count() else None)
            sync_combo(self.live_scene, scene_options(inventory), preferred=scene if not self.live_scene.count() else None)
            if not self.cfg.live_audio_inputs:
                self.audio.setText("、".join(result.get("suggested_audio", [])))
            self._refresh_obs_directory_hint()
            self.source_hint.setText(self._check_text(result) or "已找到 OBS 的画面源，请确认原始游戏画面。")
            self._set_status("连接成功。下一步选择游戏画面。", "ok")
            self.inventory_status.setText("已连接 · 场景与源将自动同步，也可立即刷新。")
        elif operation == "prepare":
            self.preparation = result
            self._guard_script = str(result.get("guard_script", ""))
            self.guard_path.setText(self._guard_script)
            self.guard_path.setToolTip(self._guard_script)
            self.guard_path.setCursorPosition(0)
            self.prepare_result.setText(self._check_text(result) or "回放场景、媒体源和脚本已准备。")
            self._refresh_obs_directory_hint()
            warnings_text = " ".join(str(item) for item in result.get("warnings", []))
            if any(word in warnings_text for word in ("手动", "重开", "不支持")) and hasattr(self, "prepare_manual_fold"):
                self.prepare_manual_fold.button.setChecked(True)
            self._set_status("准备完成。下一步添加回退脚本并确认声音。", "ok")
        elif operation == "probe":
            self.probe_results.setText(self._check_text(result))
            self.source_verified.setChecked(bool(result.get("source_verified")))
            self.readiness = None
            if not result.get("audio_signal_ok"):
                self.audio_verified.setChecked(False)
            self._set_status("采样完成。查看逐项结果，试听无回声后勾选确认，再检查运行条件。",
                             "ok" if result.get("source_verified") else "warning")
        else:
            if result.get("guard_script"):
                self._guard_script = str(result["guard_script"])
                self.guard_path.setText(self._guard_script)
                self.guard_path.setToolTip(self._guard_script)
                self.guard_path.setCursorPosition(0)
            self.readiness = result
            self.check_results.setText(self._check_text(result) or "检查完成。")
            ready = bool(result.get("ready"))
            if not ready and hasattr(self, "script_manual_fold"):
                guard_diag = result.get("guard_diagnostic") or {}
                if not guard_diag.get("ok"):
                    self.script_manual_fold.button.setChecked(True)
            self._set_status("检查通过，可以保存并开始使用。" if ready else
                             "仍有待完成项目；可先保存配置，使用“只识别画面”。",
                             "ok" if ready else "warning")
        self._refresh()

    def _failed(self, message):
        self._clear_result(self._active_operation)
        if self._active_operation == "discover" and hasattr(self, "ws_manual_fold"):
            self.ws_manual_fold.button.setChecked(True)
        elif self._active_operation == "prepare" and hasattr(self, "prepare_manual_fold"):
            self.prepare_manual_fold.button.setChecked(True)
        self._set_status("操作未完成：" + message, "error")
        self._refresh()

    def _finished(self):
        self._working = False
        if self._active_operation == "discover" and self.discovery and not self._close_requested:
            self._watch_enabled = True
        self.busy_changed.emit(self.busy)
        self._refresh()
        if self._close_requested:
            self.reject()
        else:
            self._resume_inventory()

    def _mapping_available(self):
        if self._pending_inventory is not None:
            pending = self._pending_inventory
            if not (choice_available(self.source, pending.get("source_options", [])) and
                    choice_available(self.live_scene, scene_options(pending.get("inventory", {})))):
                return False
        return (self._inventory_online and not self._audio_problem()
                and bool(self.source.currentData()) and bool(self.live_scene.currentData())
                and not self.source.currentData(MISSING_ROLE) and not self.live_scene.currentData(MISSING_ROLE))

    def _audio_problem(self):
        if not self._inventory_online:
            return ""
        inventory = (self._pending_inventory or self.discovery or {}).get("inventory", {})
        return live_audio_error(self._selected_audio_names(), self.cfg.media_input, inventory.get("inputs", []))

    def _selected_audio_names(self):
        return parse_live_audio_inputs(self.audio.text())

    def _pause_inventory(self):
        self._inventory_generation += 1
        self._pending_inventory = None
        self._inventory_defer.stop()
        if self._inventory_worker:
            self._inventory_worker.configure(self._read(), self._inventory_generation, paused=True)
            self.inventory_status.setText("正在执行操作，列表同步暂时暂停。")

    def _resume_inventory(self):
        if not self._watch_enabled or self.busy or self._close_requested or not self.isVisible():
            return
        self._inventory_generation += 1
        if self._inventory_worker:
            self._inventory_worker.configure(self._read(), self._inventory_generation)
        else:
            worker = InventoryWatcher(self._read(), self.password.text(), self._inventory_generation, self)
            self._inventory_worker = worker
            self._inventory_workers.add(worker)
            worker.updated.connect(self._inventory_received)
            worker.unavailable.connect(self._inventory_failed)
            worker.finished.connect(lambda: self._inventory_finished(worker))
            worker.start()
        self.inventory_status.setText("正在同步 OBS 场景与源…")
        self._refresh()

    def _stop_inventory(self):
        self._inventory_generation += 1
        self._pending_inventory = None
        self._inventory_defer.stop()
        self._inventory_worker = None
        for worker in self._inventory_workers:
            worker.stop()

    def _inventory_finished(self, worker):
        self._inventory_workers.discard(worker)
        if self._inventory_worker is worker:
            self._inventory_worker = None
        worker.deleteLater()
        self._complete_close()

    def _refresh_inventory_now(self):
        if self._inventory_worker and not self.busy:
            self._inventory_worker.refresh_now()
            self.inventory_status.setText("正在刷新场景与源…")

    def _inventory_received(self, generation, result):
        if generation != self._inventory_generation or self.busy or self._close_requested:
            return
        self._inventory_online = True
        if inventory_signature(result) != inventory_signature(self.discovery or {}):
            # Revoke readiness even if the user has a popup open and its model
            # must remain undisturbed until they finish making a selection.
            self.readiness = None
        self._pending_inventory = result
        self._flush_inventory()

    def _flush_inventory(self):
        if self._pending_inventory is None or self.busy or self._close_requested:
            return
        if any(combo.view().isVisible() for combo in (self.source, self.live_scene)):
            self.inventory_status.setText("OBS 列表有更新，收起下拉框后同步。")
            self._inventory_defer.start(100)
            self._refresh()
            return
        result, self._pending_inventory = self._pending_inventory, None
        old = self.discovery or {}
        changed = inventory_signature(result) != inventory_signature(old)
        selected_audio = set(self._selected_audio_names())
        def audio_identity(snapshot):
            return {(row.get("inputName"), row.get("inputUuid", ""), row.get("inputKind", ""))
                    for row in snapshot.get("inventory", {}).get("inputs", [])
                    if row.get("inputName") in selected_audio}
        audio_changed = audio_identity(old) != audio_identity(result)
        self.discovery = {**old, **result, "inventory": {**old.get("inventory", {}), **result.get("inventory", {})}}
        readback_support = self._detect_buffer_readback_support(result)
        if readback_support is False:
            self._buffer_readback_missing = True
        elif readback_support is True:
            self._buffer_readback_missing = False
            self._set_buffer_manual_checked(False)
        self._refresh_obs_directory_hint()
        source_changed = changed and sync_combo(self.source, result.get("source_options", []))
        scene_changed = changed and sync_combo(self.live_scene, scene_options(result.get("inventory", {})))
        if source_changed or scene_changed:
            self._source_changed()
        elif audio_changed:
            self.audio_verified.setChecked(False)
            self.readiness = None
            self.probe_results.setText("所选游戏音源已变化，请重新检测和试听声音。")
        missing = [combo.currentText() for combo in (self.source, self.live_scene) if combo.currentData(MISSING_ROLE)]
        if missing:
            text = "；".join(missing) + "。请重新选择；不会自动替换成其他画面。"
        elif changed:
            text = "列表已更新 · 保留当前选择。若声音源改名，请核对声音源名称；完成后重新检查运行条件。"
        else:
            text = "已连接 · 场景与源每 1.5 秒自动同步。"
        self.inventory_status.setText(text)
        self._refresh()

    def _inventory_failed(self, generation, message):
        if generation != self._inventory_generation or self.busy or self._close_requested:
            return
        self._inventory_online = False
        self._pending_inventory = None
        self.readiness = None
        self.inventory_status.setText("OBS 连接暂时中断，正在自动重试；保留当前选择。" + message)
        self._refresh()

    def _refresh(self, *_args):
        if not hasattr(self, "next"):
            return
        self._refresh_legacy_buffer_confirm()
        index = self.pages.currentIndex()
        if index and self.status.text() == "先连接当前电脑上已打开的 OBS。检测连接只读取信息。":
            self._set_status("")
        else:
            self.status.setVisible(bool(self.status.text().strip()))
        audio_problem = self._audio_problem()
        self.audio_warning.setText(audio_problem)
        self.audio_warning.setVisible(bool(audio_problem))
        titles = ["连接 OBS", "选择游戏画面", "自动准备回放", "检测与脚本", "完成配置"]
        self.heading.setText(titles[index])
        for i, button in enumerate(self.step_buttons):
            button.setChecked(i == index)
            button.setEnabled(i <= index and not self.busy)
            button.setProperty("stepState", "current" if i == index else "done" if i < index else "upcoming")
            state_hint = "当前步骤" if i == index else "点击返回" if i < index else "按下方“下一步”继续"
            button.setToolTip(f"步骤 {i+1}：{self.step_titles[i]}（{state_hint}）")
            repolish(button)
        self.pages.setEnabled(not self.busy)
        self.back.setEnabled(index > 0 and not self.busy)
        self.cancel.setEnabled(not self.busy)
        from_settings = self.from_settings
        self.cancel.setText("返回设置" if from_settings else "取消" if index == 4 else "稍后配置")
        self.cancel.setToolTip("放弃本次向导修改，返回设置草稿。" if from_settings else "关闭向导并放弃本次修改。")
        self.refresh_inventory_button.setEnabled(self._inventory_worker is not None and not self.busy)
        self.prepare_button.setEnabled(self._mapping_available() and not self.busy)
        self.check_button.setEnabled(self._mapping_available() and not self.busy)
        self.probe_button.setEnabled(self._mapping_available() and not self.busy)
        self.choose_audio.setEnabled(self._inventory_online and not self.busy)
        has_guard = bool(self._guard_script)
        self._open_guard_button.setEnabled(has_guard and not self.busy)
        self._copy_guard_button.setEnabled(has_guard and not self.busy)
        ready_step = (bool(self.discovery and self._inventory_online) if index == 0 else self._mapping_available()
                      if index == 1 else bool(self.preparation) if index == 2 else True)
        self.next.setEnabled(ready_step and not self.busy)
        # One primary action per step; progression is primary after prerequisites pass.
        for button, active in ((self.discover_button, index == 0 and not ready_step),
                               (self.prepare_button, index == 2 and not ready_step),
                               (self.probe_button, index == 3 and not self.source_verified.isChecked()),
                               (self.next, bool(ready_step))):
            button.setProperty("role", "primary" if active else "secondary")
            repolish(button)
        self.source_hint.setProperty("statusState", "ok" if self.discovery and self._inventory_online else "")
        repolish(self.source_hint)
        self.prepare_result.setProperty("statusState", "ok" if self.preparation else "")
        repolish(self.prepare_result)
        self.check_results.setProperty(
            "statusState",
            "ok" if self.readiness and self.readiness.get("ready") else "warning" if self.readiness else "",
        )
        repolish(self.check_results)
        self.next.setText("保存并完成" if index == 4 and self.readiness and self.readiness.get("ready") else
                          "保存，稍后完成检查" if index == 4 else "下一步")
        self.prepare_summary.setText(f"游戏源：{self.source.currentText() or '尚未选择'}\n"
                                     f"实时场景：{self.live_scene.currentText() or '尚未选择'}\n"
                                     f"保存到：{self._effective_directory()}")
        if index == 4:
            ready = bool(self.readiness and self.readiness.get("ready"))
            result = self.readiness or {}
            if ready:
                summary = "初始化检查已通过，可以开始自动回放。"
            else:
                pending = [str(check.get("label") or check.get("name") or "检查项目")
                           for check in result.get("checks", []) if isinstance(check, dict) and not check.get("ok")]
                summary = ("配置可先保存。待完成：" + "、".join(pending) if pending else
                           "配置可先保存，请在「检测与脚本」完成运行检查。")
            self.finish_summary.setText(summary)
            self.finish_summary.setToolTip(self._check_text(result))
            self.finish_summary.setProperty("state", "ok" if ready else "pending")
            repolish(self.finish_summary)
            self.run_after.setEnabled(ready)
            if ready:
                run_note = "将以调试模式启动并采集本地战况样本。" if self.cfg.battle_sample_debug else ""
            else:
                run_note = "完成「检测与脚本」后即可启用。"
            self.run_after_reason.setText(run_note)
            self.run_after_reason.setVisible(bool(run_note))
            if not ready:
                self.run_after.setChecked(False)

    def _go(self, index):
        if not self.busy:
            self.pages.setCurrentIndex(max(0, min(index, 4)))

    def _next(self):
        if not self.next.isEnabled():
            return
        if self.pages.currentIndex() < 4:
            self._go(self.pages.currentIndex()+1)
            return
        cfg = self._read()
        cfg.setup_completed = bool(self.readiness and self.readiness.get("ready"))
        self._pause_inventory()
        self._saving = True
        self.busy_changed.emit(True)
        self._refresh()
        self.save_requested.emit(cfg, self.password.text())

    def save_finished(self, success, message=""):
        self._saving = False
        if success:
            self._request_close(QDialog.DialogCode.Accepted)
        else:
            self._set_status(message or "设置未保存，请重试。", "error")
            self.busy_changed.emit(self.busy)
            self._refresh()
            if self._close_requested:
                self.reject()
            else:
                self._resume_inventory()

    def reject(self):
        self._request_close(QDialog.DialogCode.Rejected)

    def _request_close(self, result):
        self._close_requested = True
        self._pending_done = result
        self._watch_enabled = False
        self._stop_inventory()
        if self.busy or self.background_active:
            self._set_status("正在完成当前操作；连接关闭后退出向导。")
            self.busy_changed.emit(True)
            self._refresh()
            return
        self._complete_close()

    def _complete_close(self):
        if self._pending_done is None or self._working or self._saving or self.background_active:
            return
        result, self._pending_done = self._pending_done, None
        with QSignalBlocker(self.password):
            self.password.clear()
        self.busy_changed.emit(False)
        super().done(result)

    def showEvent(self, event):
        super().showEvent(event)
        self._update_step_labels()
        self._resume_inventory()

    def hideEvent(self, event):
        self._stop_inventory()
        super().hideEvent(event)

    def closeEvent(self, event):
        self.reject()
        if self.busy or self.background_active:
            event.ignore()
        else:
            event.accept()
