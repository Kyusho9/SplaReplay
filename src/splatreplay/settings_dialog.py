"""Categorized settings shell with one draft and the existing async save path."""
from PySide6.QtCore import QSignalBlocker, Signal, Qt
from PySide6.QtWidgets import (
    QAbstractSpinBox, QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QMenu, QMessageBox, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from .setting_controls import SwitchCheckBox, SwitchIndicator
from .settings_interface_colors import ArtworkControls
from .ui_surfaces import BANNER_PADDING, menu_button, repolish, surface_styles, surface_tokens
from .ui_theme import CARD_RADIUS, CONTROL_GAP, CONTROL_RADIUS, INNER_RADIUS, ROW_GAP, theme_colors, watch_theme

SAVE_HINT = "“应用”会保存更改并留在此页。“保存”会保存并关闭窗口。"


def capture_form(panel):
    values = []
    for widget in panel.findChildren(QWidget):
        if isinstance(widget, ArtworkControls):
            values.append((widget, widget.path))
            continue
        if not isinstance(widget, (QLineEdit, QCheckBox, QComboBox, QAbstractSpinBox)):
            continue
        # Editable combo/spin line editors are owned by their outer control.
        if isinstance(widget, QLineEdit) and isinstance(widget.parent(), (QComboBox, QAbstractSpinBox)):
            continue
        if isinstance(widget, QComboBox):
            value = (widget.currentIndex(), widget.currentText())
        elif isinstance(widget, QCheckBox):
            value = widget.isChecked()
        elif isinstance(widget, QAbstractSpinBox):
            value = widget.value()
        else:
            value = widget.text()
        values.append((widget, value))
    return values


def restore_form(values, refresh_sound_sources):
    blockers = [QSignalBlocker(widget) for widget, _value in values]
    try:
        for widget, value in values:
            if isinstance(widget, ArtworkControls) and widget.path != value:
                widget.set_path(value)
        refresh_sound_sources()
        for widget, value in values:
            if isinstance(widget, ArtworkControls):
                continue
            elif isinstance(widget, QComboBox):
                index, text = value
                if widget.isEditable():
                    widget.setCurrentText(text)
                else:
                    widget.setCurrentIndex(index)
            elif isinstance(widget, QCheckBox):
                widget.setChecked(value)
            elif isinstance(widget, QAbstractSpinBox):
                widget.setValue(value)
            else:
                widget.setText(value)
    finally:
        del blockers


class SettingsDialog(QDialog):
    wizard_requested = Signal()

    def __init__(self, owner, panel):
        super().__init__(owner)
        self.owner, self.panel = owner, panel
        self.snapshot = None
        self._saving = False
        self._reset_undo = []
        self.setObjectName("settingsDialog")
        self.setWindowTitle("设置 · SplaReplay")
        self.resize(960, 800)
        layout = QVBoxLayout(self)
        self._root_layout = layout
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(ROW_GAP)
        header = QVBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(4)
        heading = QLabel("设置")
        heading.setProperty("role", "heading")
        header.addWidget(heading)
        self.status = QLabel(SAVE_HINT)
        self.status.setWordWrap(True)
        self.status.setProperty("role", "hint")
        header.addWidget(self.status)
        layout.addLayout(header)
        self._dirty_bar = QWidget()
        self._dirty_bar.setObjectName("settingsDirtyBar")
        self._dirty_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.dirty_label = QLabel()
        self.dirty_label.setWordWrap(True)
        self.dirty_label.setMinimumWidth(0)
        self.dirty_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        dirty_row = QHBoxLayout(self._dirty_bar)
        dirty_row.setContentsMargins(*BANNER_PADDING)
        dirty_row.setSpacing(ROW_GAP)
        dirty_row.addWidget(self.dirty_label, 1)
        self.undo_reset = QPushButton("撤销恢复默认")
        self.undo_reset.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.undo_reset.clicked.connect(self._undo_defaults)
        self.undo_reset.hide()
        dirty_row.addWidget(self.undo_reset, 0, Qt.AlignmentFlag.AlignVCenter)
        self._dirty_bar.hide()
        layout.addWidget(self._dirty_bar)
        layout.addWidget(panel, 1)
        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.NoFrame)
        divider.setFixedHeight(1)
        divider.setProperty("role", "divider")
        layout.addWidget(divider)
        footer = QVBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(CONTROL_GAP)
        self._footer_meta = QHBoxLayout()
        self._footer_meta.setContentsMargins(0, 0, 0, 0)
        self._footer_meta.setSpacing(CONTROL_GAP)
        note = QLabel("测试连接、同步 OBS 和向导准备会立即执行。")
        note.setWordWrap(True)
        note.setProperty("role", "hint")
        self._footer_note = note
        self._footer_meta.addWidget(note, 1)
        footer.addLayout(self._footer_meta)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(CONTROL_GAP)
        self._actions_layout = actions
        self.wizard = QPushButton("配置向导…")
        self.wizard.setToolTip("带着当前设置草稿进入向导，完成时一并保存。")
        self.wizard.clicked.connect(lambda: self.wizard_requested.emit())
        actions.addWidget(self.wizard)
        self.reset = QPushButton("恢复默认")
        menu_button(self.reset)
        self.reset.setToolTip("恢复偏好设置的默认值，点击应用或保存后生效。")
        reset_menu = QMenu(self.reset)
        self.reset_page_action = reset_menu.addAction("当前分类恢复默认", lambda: self.reset_defaults(current_page=True))
        reset_menu.addAction("恢复所有分类默认值…", self._confirm_all_defaults)
        reset_menu.aboutToShow.connect(self._refresh_reset_menu)
        owner.settings_tabs.currentChanged.connect(self._refresh_reset_menu)
        self.reset.setMenu(reset_menu)
        actions.addWidget(self.reset)
        self.description_toggle = SwitchCheckBox("详细说明")
        self.description_toggle.setAccessibleName("详细说明")
        self.description_toggle.setToolTip("显示各项设置的用途和示例，切换后立即生效。")
        self.description_toggle.setAccessibleDescription(self.description_toggle.toolTip())
        self.description_toggle.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.description_toggle.setChecked(owner.cfg.show_setting_descriptions)
        self.description_toggle.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._description_switch = SwitchIndicator(self.description_toggle)
        self.description_toggle.toggled.connect(self._on_descriptions_toggled)
        owner.settings_descriptions_changed.connect(self._sync_description_toggle)
        self._description_in_meta = None
        self.stop_edit = QPushButton("停止连接并编辑")
        self.stop_edit.clicked.connect(lambda: owner.send_command("stop"))
        actions.addWidget(self.stop_edit)
        actions.addStretch(1)
        self.cancel = QPushButton("取消")
        self.cancel.clicked.connect(self._request_discard)
        self.apply = QPushButton("应用")
        self.apply.clicked.connect(lambda: self._save(close=False))
        self.save = QPushButton("保存")
        self.save.setProperty("role", "primary")
        self.save.setDefault(True)
        self.save.clicked.connect(self._save)
        actions.addWidget(self.cancel)
        actions.addWidget(self.apply)
        actions.addWidget(self.save)
        for button in (self.wizard, self.reset, self.stop_edit, self.cancel, self.apply, self.save):
            button.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        footer.addLayout(actions)
        layout.addLayout(footer)
        self._update_footer_layout()
        self._dialog_theme = watch_theme(self, self._apply_theme)
        for widget, _value in capture_form(panel):
            signal = (widget.path_changed if isinstance(widget, ArtworkControls) else
                      widget.currentTextChanged if isinstance(widget, QComboBox) and widget.isEditable() else
                      widget.currentIndexChanged if isinstance(widget, QComboBox) else
                      widget.toggled if isinstance(widget, QCheckBox) else
                      widget.valueChanged if isinstance(widget, QAbstractSpinBox) else widget.textChanged)
            signal.connect(self._draft_changed)

    def _apply_theme(self):
        c = theme_colors()
        t = surface_tokens(c)
        base_controls = (
            f"QDialog#settingsDialog {{ background: {c['window']}; color: {c['text']}; }}"
            "#settingsDialog QLabel, #settingsDialog QPushButton, #settingsDialog QToolButton, "
            "#settingsDialog QLineEdit, #settingsDialog QSpinBox, #settingsDialog QDoubleSpinBox, "
            "#settingsDialog QComboBox, #settingsDialog QCheckBox, #settingsDialog QRadioButton, "
            "#settingsDialog QListWidget, #settingsDialog QTabBar { font-size: 14px; }"
        )
        extra = f"""
            #settingsDialog QGroupBox[settingsCard="true"] {{
                background: {c['surface']}; border: 1px solid {t['card_border']};
                border-radius: {CARD_RADIUS}px; padding: 0; margin: 0;
            }}
            #settingsDialog QGroupBox[settingsContainer="true"] {{
                background: transparent; border: none; border-radius: 0px; padding: 0; margin: 0;
            }}
            #settingsDialog QAbstractSpinBox[compactNumber="true"] {{
                padding: 6px 10px; min-height: 22px;
            }}
            #settingsDialog QAbstractSpinBox[compactNumber="true"]:focus {{
                padding: 5px 9px;
            }}
            #settingsDialog QWidget#settingsDirtyBar {{
                background: {t['accent_soft']}; border: 1px solid {t['accent_border']};
                border-radius: {INNER_RADIUS}px;
            }}
            #settingsDialog QWidget#settingsDirtyBar QLabel {{
                color: {t['accent_text']}; font-size: 13px; font-weight: 600;
            }}
            #settingsDialog QListWidget#settingsNavigation {{
                background: transparent; border: none; border-radius: 0px; padding: 0; outline: none;
            }}
            #settingsDialog QListWidget#settingsNavigation:focus {{
                border: none; padding: 0;
            }}
            #settingsDialog QTabWidget#settingsPages::pane {{
                border: none; background: transparent; margin-top: 8px;
            }}
            #settingsDialog QTabWidget#settingsPages > QTabBar {{
                background: transparent;
            }}
            #settingsDialog QTabWidget#settingsPages > QTabBar::tab {{
                background: transparent; color: {c['muted']};
                border: 1px solid transparent; border-radius: {CONTROL_RADIUS}px;
                padding: 7px 12px; margin-right: 4px; font-weight: 500;
            }}
            #settingsDialog QTabWidget#settingsPages > QTabBar::tab:hover {{
                background: {c['hover']}; color: {c['text']};
            }}
            #settingsDialog QTabWidget#settingsPages > QTabBar::tab:selected {{
                background: {c['nav_bg']}; color: {c['nav_ink']};
                border: 1px solid {c['nav_mark']}; font-weight: 600;
            }}
            #settingsDialog QTabWidget#settingsPages > QTabBar::tab:focus,
            #settingsDialog QTabWidget#settingsPages > QTabBar::tab:selected:focus {{
                border: 2px solid {c['nav_focus']}; padding: 6px 11px;
            }}
        """
        self.setStyleSheet(base_controls + surface_styles("#settingsDialog") + extra)
        if hasattr(self.owner, "settings_nav"):
            self.owner.settings_nav.viewport().update()

    def _update_footer_layout(self):
        threshold = (680 if self.stop_edit.isHidden() else 760) + self.apply.sizeHint().width() + CONTROL_GAP
        in_meta = (self.width() or 960) < threshold
        if in_meta == self._description_in_meta:
            return
        self._description_in_meta = in_meta
        self._footer_meta.removeWidget(self.description_toggle)
        self._actions_layout.removeWidget(self.description_toggle)
        if in_meta:
            self._footer_meta.addWidget(self.description_toggle, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        else:
            self._actions_layout.insertWidget(2, self.description_toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        order = ([self.description_toggle, self.wizard, self.reset] if in_meta
                 else [self.wizard, self.reset, self.description_toggle])
        order.extend((self.stop_edit, self.cancel, self.apply, self.save))
        for first, second in zip(order, order[1:]):
            self.setTabOrder(first, second)

    def _on_descriptions_toggled(self, enabled):
        if not self.owner.set_setting_descriptions(enabled):
            self._sync_description_toggle(self.owner.cfg.show_setting_descriptions)
            self._set_status("详细说明偏好未能保存。", "error")

    def _sync_description_toggle(self, enabled):
        if self.description_toggle.isChecked() != enabled:
            with QSignalBlocker(self.description_toggle):
                self.description_toggle.setChecked(enabled)
        self._description_switch.sync()
        self._footer_note.setVisible(enabled)
        self.description_toggle.update()

    def showEvent(self, event):
        super().showEvent(event)
        self._update_footer_layout()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._root_layout.setSpacing(CONTROL_GAP if self.width() < 660 or self.height() < 680 else ROW_GAP)
        if self.width() < 660:
            self._root_layout.setContentsMargins(16, 14, 16, 14)
        else:
            self._root_layout.setContentsMargins(20, 18, 20, 16)
        self._update_footer_layout()

    def _sync_dirty_bar(self):
        self._dirty_bar.setVisible(bool(self.dirty_label.text()) or not self.undo_reset.isHidden())

    def _set_status(self, text, state=""):
        self.status.setText(text)
        if self.status.property("statusState") != state:
            self.status.setProperty("statusState", state)
            repolish(self.status)

    def _draft_changed(self, *_args):
        if self.snapshot is None:
            self.apply.setEnabled(False)
            self.dirty_label.clear()
            self._sync_dirty_bar()
            return
        current = dict(capture_form(self.panel))
        changed = [widget for widget, value in self.snapshot if current.get(widget) != value
                   and widget is not self.owner.playback_options["loop_replays"]]
        self.dirty_label.setText("有未保存的更改" if changed else "")
        self.apply.setEnabled(bool(changed) and self.save.isEnabled())
        if changed and self.status.property("statusState") == "ok":
            self._set_status(SAVE_HINT)
        self._sync_dirty_bar()
        for index in range(self.owner.settings_tabs.count()):
            page = self.owner.settings_tabs.widget(index)
            dirty = any(page.isAncestorOf(widget) for widget in changed)
            title = self.owner.settings_pages.page_titles[index] + ("  •" if dirty else "")
            self.owner.settings_nav.item(index).setText(title)
            self.owner.settings_tabs.setTabText(index, title)

    def has_unsaved_changes(self):
        return self.snapshot is not None and capture_form(self.panel) != self.snapshot

    def _request_discard(self):
        if not self.cancel.isEnabled():
            return False
        if self.has_unsaved_changes() and QMessageBox.question(self, "放弃更改？", "尚未保存的设置将被放弃。",
                QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Discard:
            return False
        self.reject()
        return not self.isVisible()

    def reset_defaults(self, *, current_page=True):
        """Reset only preference controls in the draft, without changing installation identity.

        The configured OBS buffer length and its checks form one verified state,
        so they must not be reset independently by a visual preference action.
        """
        self.refresh_state()
        if not self.reset.isEnabled() or self.snapshot is None:
            return
        index = self.owner.settings_tabs.currentIndex()
        about_index = getattr(self.owner.settings_pages, "about_index", None)
        if current_page and (index == 3 or (about_index is not None and index == about_index)):
            self._set_status("关于页没有可恢复的设置项。" if index == about_index else "OBS 连接配置不参与恢复默认。")
            return
        from .config import Config
        owner = self.owner
        before = capture_form(self.panel)
        protected = {owner.host, owner.port, owner.calibration_path, owner.data_dir, owner.waiting_file,
                     owner.live_audio, owner.numeric["buffer_seconds"],
                     owner.storage_panel.save_path, owner.storage_panel.favorite_path,
                     *owner.mapping.values(), *owner.verified.values()}
        protected.update(widget for widget, _value in before
                         if owner.password_panel.isAncestorOf(widget))
        page = owner.settings_tabs.currentWidget()
        targets = {widget for widget, _value in before if widget not in protected
                   and (not current_page or page.isAncestorOf(widget))}
        owner._fill_settings(Config(_base_dir=owner.cfg._base_dir), owner.password.text())
        defaults = dict(capture_form(self.panel))
        restore_form([(widget, defaults[widget] if widget in targets else value)
                      for widget, value in before], owner._refresh_sound_sources)
        with QSignalBlocker(owner.playback_options["loop_replays"]):
            owner.playback_options["loop_replays"].setChecked(bool(owner.loop_policy.currentData()))
        after = dict(capture_form(self.panel))
        self._reset_undo = [(widget, value, after[widget]) for widget, value in before if value != after[widget]]
        self.undo_reset.setVisible(bool(self._reset_undo))
        owner._update_audio_settings()
        owner.color_theme.setEnabled(owner.color_mode.currentData() == "fixed")
        owner._refresh_settings_visibility()
        self._draft_changed()
        self._set_status("默认值已填入草稿，点击应用或保存后生效。"
                         if any(defaults[widget] != value for widget, value in before if widget in targets)
                         else "此范围的偏好已是默认值。连接、保存位置和校准不参与重置。")

    def _refresh_reset_menu(self, *_):
        index = self.owner.settings_tabs.currentIndex()
        title = self.owner.settings_pages.page_titles[index]
        about_index = getattr(self.owner.settings_pages, "about_index", None)
        is_about = about_index is not None and index == about_index
        self.reset_page_action.setText(f"恢复“{title}”默认值")
        self.reset_page_action.setEnabled(index != 3 and not is_about)
        if index == 3:
            self.reset_page_action.setToolTip("OBS 连接配置不参与恢复默认")
        elif is_about:
            self.reset_page_action.setToolTip("关于页没有可恢复的设置项")
        else:
            self.reset_page_action.setToolTip("仅修改当前分类草稿，包括折叠选项")

    def _confirm_all_defaults(self):
        box = QMessageBox(self)
        box.setWindowTitle("恢复所有分类默认值")
        box.setText("将可调整的偏好恢复为默认值，点击应用或保存后生效。")
        box.setInformativeText("保留 OBS 地址、密码保存偏好、场景、音源、存储路径、校准及安全验证。\n"
                               "OBS 缓存长度保持原值。不会删除录像或连接 OBS。")
        apply = box.addButton("恢复默认", QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        from .ui_surfaces import install_dialog_style
        install_dialog_style(box, primary=(apply,))
        box.exec()
        if box.clickedButton() is apply:
            self.reset_defaults(current_page=False)

    def _undo_defaults(self):
        self.refresh_state()
        if not self.reset.isEnabled():
            return
        current = dict(capture_form(self.panel))
        # Preserve edits made after the reset, undo only unchanged reset values.
        restore_form([(widget, old) for widget, old, applied in self._reset_undo
                      if current.get(widget) == applied], self.owner._refresh_sound_sources)
        self.owner._update_audio_settings()
        self.owner.color_theme.setEnabled(self.owner.color_mode.currentData() == "fixed")
        self.owner._refresh_settings_visibility()
        self._reset_undo = []
        self.undo_reset.hide()
        self._draft_changed()
        self._set_status("已撤销恢复默认；你之后手动修改的值仍保留。")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._request_discard()
            return
        super().keyPressEvent(event)

    def begin(self, page=None):
        self.snapshot = capture_form(self.panel)
        self._saving = False
        self._reset_undo = []
        self.undo_reset.hide()
        if hasattr(self.owner, "battle_samples_status"):
            self.owner.battle_samples_status.clear()
            self.owner.battle_samples_status.hide()
        self._sync_description_toggle(self.owner.cfg.show_setting_descriptions)
        if page is not None:
            self.owner.settings_tabs.setCurrentIndex(page)
        self.refresh_state()
        self._draft_changed()
        self.show()
        self.raise_()
        self.activateWindow()

    def refresh_state(self):
        running = self.owner.worker is not None and self.owner.worker.isRunning()
        busy = self.owner.password_panel.busy or self.owner.storage_panel.busy or self.owner.replay_panel.trash_busy
        self.save.setEnabled(not running and not busy and not self._saving)
        self.apply.setEnabled(self.save.isEnabled() and self.snapshot is not None and bool(self.dirty_label.text()))
        self.cancel.setEnabled(not busy and not self._saving)
        self.wizard.setEnabled(not running and not busy and not self._saving)
        self.reset.setEnabled(not running and not busy and not self._saving)
        self.undo_reset.setEnabled(self.reset.isEnabled())
        self.description_toggle.setEnabled(not busy and not self._saving)
        self.stop_edit.setVisible(running)
        self._update_footer_layout()
        self.owner._refresh_sample_debug_note()
        self.stop_edit.setEnabled(running and not getattr(self.owner.worker, "inspect_only", False))
        if running:
            self._set_status("运行期间可以查看修复说明、导出诊断日志或使用排障工具。要修改录制或回放设置，请先断开连接。", "warning")
        elif busy or self._saving:
            self._set_status("正在完成设置操作，请稍候…")
        else:
            self._set_status(SAVE_HINT)

    def _save(self, *, close=True):
        if not self.save.isEnabled():
            return
        self._saving = True
        self.refresh_state()

        def completed():
            self._saving = False
            if close:
                self.snapshot = None
                self.accept()
            else:
                self.snapshot = capture_form(self.panel)
                self._reset_undo = []
                self.undo_reset.hide()
                self._draft_changed()
                self.refresh_state()
                self._set_status("设置已应用。", "ok")

        def failed(message):
            self._saving = False
            self.refresh_state()
            self._set_status(message, "error")
            self._focus_error(message)

        if not self.owner.save_config(continuation=completed, failure=failed) and self._saving:
            failed(self.owner.reason.text())

    def _focus_error(self, message):
        fields = dict(self.owner.numeric)
        fields.update({"obs_host": self.owner.host, "obs_port": self.owner.port,
                       "calibration_path": self.owner.calibration_path, "data_dir": self.owner.data_dir,
                       "battle_sample_debug": self.owner.collect_battle_samples})
        for key, widget in fields.items():
            if key not in message:
                continue
            from .settings_design import Disclosure
            for group in self.panel.findChildren(Disclosure):
                if group.isAncestorOf(widget):
                    group.button.setChecked(True)
            for index in range(self.owner.settings_tabs.count()):
                page = self.owner.settings_tabs.widget(index)
                if page.isAncestorOf(widget):
                    self.owner.settings_tabs.setCurrentIndex(index)
                    page.ensureWidgetVisible(widget)
                    widget.setFocus()
                    return

    def reject(self):
        if self._saving or self.owner.password_panel.busy or self.owner.storage_panel.busy:
            return
        if self.snapshot is not None:
            restore_form(self.snapshot, self.owner._refresh_sound_sources)
            self.owner._update_audio_settings()
            self.owner.color_theme.setEnabled(self.owner.color_mode.currentData() == "fixed")
            self.owner._refresh_settings_visibility()
            self.snapshot = None
        super().reject()

    def closeEvent(self, event):
        if self._saving or self.owner.password_panel.busy or self.owner.storage_panel.busy:
            event.ignore()
            return
        if self._request_discard():
            event.accept()
        else:
            event.ignore()
