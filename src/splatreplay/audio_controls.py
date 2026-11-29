"""Local-player volume with explicit device routing and default-device refresh."""
from PySide6.QtCore import QEasingCurve, QSignalBlocker, Qt, QVariantAnimation, Signal
from PySide6.QtMultimedia import QMediaDevices
from PySide6.QtWidgets import QHBoxLayout, QMenu, QSlider, QToolButton, QWidget

from .player_icons import icon
from .ui_theme import CONTROL_GAP, theme_colors, watch_theme


class LocalAudioControl(QWidget):
    toggled = Signal(bool)
    preferences_changed = Signal()

    def __init__(self, player, audio, parent=None, *, devices=None):
        super().__init__(parent)
        self.player, self.audio = player, audio
        self.devices = devices or QMediaDevices(self)
        self._device_id = None
        self._level = 70
        self._gain = 1.0
        self._audible = False
        self._fade = QVariantAnimation(self)
        self._fade.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._fade.valueChanged.connect(self._apply_transition_gain)
        self.button = QToolButton(self)
        self.button.setCheckable(True)
        self.button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.button.setAccessibleName("本地声音")
        self.button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.button.customContextMenuRequested.connect(self._device_menu)
        self.slider = QSlider(Qt.Orientation.Horizontal, self)
        self.slider.setRange(0, 100)
        self.slider.setValue(70)
        self.slider.setFixedWidth(90)
        self.slider.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.slider.setAccessibleName("本地音量")
        self.slider.setToolTip("本地音量；右键声音图标可选择输出设备")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(CONTROL_GAP)
        layout.addWidget(self.button)
        layout.addWidget(self.slider)
        self.button.toggled.connect(self._toggle)
        self.slider.valueChanged.connect(self._volume_changed)
        self.devices.audioOutputsChanged.connect(self._apply)
        for signal in (player.playbackStateChanged, player.mediaStatusChanged, player.tracksChanged):
            signal.connect(self._apply)
        self._apply()
        self._theme_binding = watch_theme(self, self._refresh_icon)

    def _refresh_icon(self):
        colors = theme_colors()
        name = "volume" if getattr(self, "_audible", False) else "muted"
        self.button.setProperty("replayIconName", name)
        self.button.setIcon(icon(name, color=colors["text"], disabled_color=colors["disabled"]))

    @property
    def volume_value(self):
        return self._level if self.isChecked() else 0

    def isChecked(self):
        return self.button.isChecked()

    @property
    def transition_gain(self) -> float:
        return self._gain

    def _apply_transition_gain(self, value: float):
        self._gain = max(0.0, min(1.0, value))
        self.audio.setVolume(self._level / 100 * self._gain if self._audible else 0)

    def set_transition_gain(self, value: float):
        self._fade.stop()
        self._apply_transition_gain(value)

    def fade_transition_gain(self, target: float, duration_ms: int):
        self._fade.stop()
        target = max(0.0, min(1.0, target))
        if duration_ms <= 0 or self._gain == target:
            self._apply_transition_gain(target)
            return
        current = self._gain
        # Updating either endpoint can itself emit a value from the previous animation.
        with QSignalBlocker(self._fade):
            self._fade.setStartValue(current)
            self._fade.setEndValue(target)
            self._fade.setDuration(duration_ms)
            self._fade.setCurrentTime(0)
        self._fade.start()

    def restore_volume(self, level: int, enabled: bool):
        """Apply a saved level and mute state together without momentarily opening the output."""
        self._level = max(0, min(100, level))
        with QSignalBlocker(self.slider), QSignalBlocker(self.button):
            self.slider.setValue(self._level)
            self.button.setChecked(enabled and self._level > 0)
        self._apply()

    def setChecked(self, enabled):
        self.button.setChecked(bool(enabled))
        self._apply()

    def setVolume(self, value):
        value = max(0, min(100, int(value)))
        self.slider.setValue(value)
        self.setChecked(value > 0)

    def _toggle(self, enabled):
        if enabled and not self._level:
            self.slider.setValue(70)
        self._apply()
        self.toggled.emit(enabled)
        self.preferences_changed.emit()

    def _volume_changed(self, value):
        self._level = value
        self.button.setChecked(value > 0)
        self._apply()
        self.preferences_changed.emit()

    def _apply(self, *_args):
        output = (self.devices.defaultAudioOutput() if self._device_id is None else
                  next((device for device in self.devices.audioOutputs() if bytes(device.id()) == self._device_id), None))
        available = output is not None and not output.isNull()
        if available and self.audio.device() != output:
            self.audio.setDevice(output)
        # Reassert both flags; changing volume alone cannot undo a muted output.
        enabled = self.isChecked() and self._level > 0 and available
        self._audible = enabled
        self._apply_transition_gain(self._gain)
        self.audio.setMuted(not enabled)
        # Keep silent review independent of Qt's audio renderer during seeks and page changes.
        desired_output = self.audio if enabled else None
        if self.player.audioOutput() is not desired_output:
            self.player.setAudioOutput(desired_output)
        if enabled and self.player.audioTracks() and self.player.activeAudioTrack() < 0:
            self.player.setActiveAudioTrack(0)
        name = output.description() if available else "没有可用输出，请右键选择设备"
        follow = "跟随系统默认 · " if self._device_id is None else ""
        self._refresh_icon()
        self.button.setAccessibleDescription(("已开启" if enabled else "已静音") + f" · {follow}{name}")
        self.button.setToolTip(f"本地声音 · {follow}{name}\n点击静音／开启，右键选择输出设备。")

    def _choose_device(self, device_id):
        self._device_id = device_id
        self._apply()

    def _device_menu(self, point):
        menu = QMenu(self)
        default = menu.addAction("跟随系统默认输出")
        default.setCheckable(True)
        default.setChecked(self._device_id is None)
        default.triggered.connect(lambda: self._choose_device(None))
        menu.addSeparator()
        for device in self.devices.audioOutputs():
            identity = bytes(device.id())
            action = menu.addAction(device.description())
            action.setCheckable(True)
            action.setChecked(identity == self._device_id)
            action.triggered.connect(lambda checked=False, value=identity: self._choose_device(value))
        if self.isChecked() and not self.player.hasAudio():
            action = menu.addAction("当前录像尚未载入音轨，或没有音轨")
            action.setEnabled(False)
        anchor = point if self.button.rect().contains(point) else self.button.rect().bottomLeft()
        menu.exec(self.button.mapToGlobal(anchor))
        menu.deleteLater()
