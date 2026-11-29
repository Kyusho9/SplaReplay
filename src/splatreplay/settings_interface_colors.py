"""Desktop appearance and local artwork controls shared by settings and the setup wizard."""
from pathlib import Path

from PySide6.QtCore import QRect, QRectF, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QColorDialog, QComboBox, QFileDialog, QFormLayout, QLabel, QLineEdit, QPushButton,
    QSizePolicy, QVBoxLayout, QWidget,
)

from .choice_controls import ChoiceComboBox
from .interface_colors import DEFAULT_CUSTOM_COLOR, DEFAULT_PRESET, PRESET_LABELS, SCHEME_LABELS, build_palette, preset_seed
from .local_artwork import import_artwork
from .setting_controls import SwitchCheckBox
from .squid_emblem import draw_brand_mark
from .ui_theme import CONTROL_GAP, ROW_GAP, is_dark_theme, theme_colors, watch_theme


def _swatch_icon(hex_color: str, dark: bool) -> QIcon:
    pixmap = QPixmap(28, 28)
    pixmap.setDevicePixelRatio(2.0)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        border = QColor(255, 255, 255, 56) if dark else QColor(0, 0, 0, 44)
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(QColor(hex_color))
        painter.drawRoundedRect(QRectF(1.0, 1.0, 12.0, 12.0), 3.5, 3.5)
    finally:
        painter.end()
    return QIcon(pixmap)


class _PreviewStrip(QWidget):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._preset = DEFAULT_PRESET
        self._custom = DEFAULT_CUSTOM_COLOR
        self._dark = is_dark_theme(theme_colors())
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("界面强调色预览")

    def sizeHint(self) -> QSize:
        return QSize(180, 40)

    def minimumSizeHint(self) -> QSize:
        return QSize(120, 36)

    def update_preview(self, preset: str, custom: str, dark: bool) -> None:
        self._preset = preset
        self._custom = custom
        self._dark = dark
        self.setAccessibleDescription(f"SplaReplay，{'深色' if dark else '浅色'}，{PRESET_LABELS[preset]}，{preset_seed(preset, custom)}")
        self.update()

    def paintEvent(self, event) -> None:
        w, h = self.width(), self.height()
        dark = self._dark
        colors = build_palette(self._preset, self._custom, dark)
        painter = QPainter(self)
        try:
            painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
            painter.setPen(QPen(QColor(colors["accent_border"]), 1.0))
            painter.setBrush(QColor(colors["nav_bg"]))
            painter.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 7.0, 7.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colors["nav_mark"]))
            painter.drawRoundedRect(QRectF(8.0, 9.0, 4.0, max(8.0, h - 18.0)), 2.0, 2.0)

            logo_rect = QRect(18, (h - 28) // 2, 28, 28)
            draw_brand_mark(painter, logo_rect, dark=dark, preset=self._preset, custom=self._custom)

            fm = painter.fontMetrics()
            caption = "按钮示例"
            btn_w = min(fm.horizontalAdvance(caption) + 18, max(36, w - 48))
            btn_h = min(26, h - 12)
            btn_rect = QRectF(w - btn_w - 8, (h - btn_h) / 2, btn_w, btn_h)
            painter.setPen(QPen(QColor(colors["primary_border"]), 1))
            painter.setBrush(QColor(colors["primary_fill"]))
            painter.drawRoundedRect(btn_rect, 5.0, 5.0)
            painter.setPen(QColor(colors["primary_ink"]))
            painter.drawText(btn_rect, Qt.AlignmentFlag.AlignCenter, caption)

            text_left = logo_rect.right() + 8
            text_w = int(btn_rect.left() - text_left - 8)
            if text_w > 8:
                painter.setPen(QColor(colors["nav_ink"]))
                elided = fm.elidedText("SplaReplay", Qt.TextElideMode.ElideRight, text_w)
                painter.drawText(
                    QRectF(text_left, 0.0, text_w, float(h)),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided,
                )
        finally:
            painter.end()


class InterfaceColorControls(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAccessibleName("软件外观")
        self.scheme_combo = ChoiceComboBox(self)
        self.scheme_combo.setAccessibleName("明暗模式")
        for key, label in SCHEME_LABELS.items():
            self.scheme_combo.addItem(label, key)
        self.preset_combo = ChoiceComboBox(self)
        self.preset_combo.setAccessibleName("界面配色预设")
        self.preset_combo.setAccessibleDescription("选择标志、导航和主要按钮的颜色。")
        self.preset_combo.setIconSize(QSize(14, 14))
        self.preset_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.preset_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.preset_combo.setMinimumContentsLength(4)
        for key, label in PRESET_LABELS.items():
            self.preset_combo.addItem(label, key)

        self._custom_row = QWidget(self)
        self._custom_row.setMaximumWidth(320)
        self._custom_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self._custom_row)
        self._custom_layout.setContentsMargins(0, 0, 0, 0)
        self._custom_layout.setSpacing(6)
        self.custom_hex = QLineEdit(DEFAULT_CUSTOM_COLOR, self._custom_row)
        self.custom_hex.setReadOnly(True)
        self.custom_hex.setAccessibleName("自定义强调色色号")
        self.custom_hex.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._pick_button = QPushButton("选择颜色…", self._custom_row)
        self._pick_button.setAccessibleName("选择自定义强调色")
        self._pick_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._pick_button.clicked.connect(self._choose_color)
        self._custom_layout.addWidget(self.custom_hex, 1)
        self._custom_layout.addWidget(self._pick_button)

        self.preview = _PreviewStrip(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(CONTROL_GAP)
        choices = QFormLayout()
        choices.setContentsMargins(0, 0, 0, 0)
        choices.setHorizontalSpacing(ROW_GAP)
        choices.setVerticalSpacing(CONTROL_GAP)
        choices.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        choices.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        choices.addRow("明暗模式", self.scheme_combo)
        choices.addRow("界面配色", self.preset_combo)
        layout.addLayout(choices)
        layout.addWidget(self._custom_row)
        layout.addWidget(self.preview)
        self.setTabOrder(self.scheme_combo, self.preset_combo)
        self.setTabOrder(self.preset_combo, self.custom_hex)
        self.setTabOrder(self.custom_hex, self._pick_button)
        self.preset_combo.currentIndexChanged.connect(self.sync_from_controls)
        self.scheme_combo.currentIndexChanged.connect(self.sync_from_controls)
        self.custom_hex.textChanged.connect(self.sync_from_controls)
        self._theme = watch_theme(self, self.sync_from_controls)

    def load(self, cfg) -> None:
        with QSignalBlocker(self.preset_combo), QSignalBlocker(self.custom_hex), QSignalBlocker(self.scheme_combo):
            self.custom_hex.setText(cfg.ui_custom_color.lower())
            self.preset_combo.setCurrentIndex(self.preset_combo.findData(cfg.ui_color_preset))
            self.scheme_combo.setCurrentIndex(self.scheme_combo.findData(cfg.ui_scheme))
        self.sync_from_controls()

    def write_to(self, cfg) -> None:
        cfg.ui_color_preset = self.preset_combo.currentData()
        cfg.ui_custom_color = self.custom_hex.text()
        cfg.ui_scheme = self.scheme_combo.currentData()

    def sync_from_controls(self, *_args) -> None:
        preset = self.preset_combo.currentData()
        custom = self.custom_hex.text()
        dark = is_dark_theme(theme_colors())
        for index in range(self.preset_combo.count()):
            item_key = self.preset_combo.itemData(index)
            self.preset_combo.setItemIcon(index, _swatch_icon(preset_seed(item_key, custom), dark))
        self._custom_row.setVisible(preset == "custom")
        scheme = self.scheme_combo.currentData()
        manager = getattr(QApplication.instance(), "_splareplay_system_theme", None)
        system_dark = manager.system_dark if manager and manager.scheme != "system" else dark
        self.preview.update_preview(preset, custom, system_dark if scheme == "system" else scheme == "dark")

    def _choose_color(self) -> None:
        color = QColorDialog.getColor(QColor(self.custom_hex.text()), self, "选择界面强调色")
        if color.isValid():
            self.custom_hex.setText(color.name(QColor.NameFormat.HexRgb))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        narrow = self.width() < self._pick_button.sizeHint().width() + 96
        direction = QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight
        if self._custom_layout.direction() != direction:
            self._custom_layout.setDirection(direction)


class ArtworkControls(QWidget):
    """Import one optional artwork source and show its current selection."""

    path_changed = Signal()

    def __init__(self, *, sidebar=False) -> None:
        super().__init__()
        self._sidebar = sidebar
        self._key = "sidebar_image_path" if sidebar else "artwork_pack_path"
        self._value = ""
        self.setAccessibleName("侧栏图片" if sidebar else "美化包")
        hint = (
            "为侧栏选一张本地图片。" if sidebar else
            "可放 sidebar.png，或在 players、weapons、badges 子文件夹中按玩家名、武器名或徽章 ID 放图片。"
            "players/self.png 可作为本人头像。把短 WAV 放进 sounds 即可用作转场音效。"
        )

        self.current = QLabel(self)
        self.current.setProperty("role", "hint")
        self.current.setWordWrap(True)
        self.current.setToolTip(hint)
        self.choose = QPushButton("选择侧栏图片…" if sidebar else "导入美化包…", self)
        self.choose.setToolTip(hint)
        self.choose.clicked.connect(self._choose_artwork)
        self.clear = QPushButton("清除", self)
        self.clear.setAccessibleName("清除侧栏图片" if sidebar else "清除美化包")
        self.clear.clicked.connect(lambda: self.set_path(""))

        buttons = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        buttons.setSpacing(CONTROL_GAP)
        buttons.addWidget(self.choose)
        buttons.addWidget(self.clear)
        self._import_row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._import_row.setSpacing(CONTROL_GAP)
        self._import_row.addWidget(self.current, 1, Qt.AlignmentFlag.AlignVCenter)
        self._import_row.addLayout(buttons)
        buttons.setAlignment(Qt.AlignmentFlag.AlignLeft)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(ROW_GAP)
        layout.addLayout(self._import_row)
        self._error = QLabel(self)
        self._error.setProperty("role", "hint")
        self._error.setWordWrap(True)
        self._error.hide()
        layout.addWidget(self._error)

        if sidebar:
            self.sidebar_weapon = SwitchCheckBox("在侧栏使用美化包中的武器图", self)
            self.sidebar_weapon.setToolTip("没有单独选择侧栏图片时，显示最近识别到且在美化包中有图的武器。")
            self.follow_match = SwitchCheckBox("浏览对战时显示该局武器", self)
            self.follow_match.setToolTip("在回放资料库和对战分析室中，随选中的对战切换插图。")
            self.sidebar_weapon.toggled.connect(self.follow_match.setEnabled)
            switches = QVBoxLayout()
            switches.setSpacing(CONTROL_GAP)
            switches.addWidget(self.sidebar_weapon)
            switches.addWidget(self.follow_match)
            layout.addLayout(switches)
        self.set_path("")

    def load(self, cfg) -> None:
        self._artwork_root = cfg.path(cfg.data_dir) / "local-artwork"
        path = getattr(cfg, self._key)
        self.set_path(str(cfg.path(path)) if path else "")
        if self._sidebar:
            self.sidebar_weapon.setChecked(cfg.sidebar_weapon_enabled)
            self.follow_match.setChecked(cfg.sidebar_weapon_follow_match)
            self.sync_visibility()

    def sync_visibility(self) -> None:
        if self._sidebar:
            self.follow_match.setEnabled(self.sidebar_weapon.isChecked())

    def write_to(self, cfg) -> None:
        setattr(cfg, self._key, self._value)
        if self._sidebar:
            cfg.sidebar_weapon_enabled = self.sidebar_weapon.isChecked()
            cfg.sidebar_weapon_follow_match = self.follow_match.isChecked()

    @property
    def path(self) -> str:
        return self._value

    def set_path(self, value, *, pending=False):
        changed = value != self._value
        self._value = value
        if value:
            status = "已选择侧栏图片" if self._sidebar else "已导入美化包"
            if pending:
                status += " · 保存后应用"
        else:
            status = "未单独选择侧栏图片" if self._sidebar else "未导入美化包"
        self.current.setText(status)
        self.clear.setEnabled(bool(value))
        self._error.hide()
        if changed:
            self.path_changed.emit()

    def _choose_artwork(self):
        if self._sidebar:
            pick, _ = QFileDialog.getOpenFileName(self, "选择侧栏图片", "", "图片 (*.png *.jpg *.jpeg *.webp)")
        else:
            pick = QFileDialog.getExistingDirectory(self, "选择美化包文件夹")
        if not pick:
            return
        try:
            stored = import_artwork(Path(pick), self._artwork_root, sidebar_only=self._sidebar)
        except (OSError, ValueError) as error:
            self._error.setText(f"导入失败：{error}")
            self._error.show()
        else:
            self.set_path(str(stored), pending=True)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        status_width = self.current.fontMetrics().horizontalAdvance("已选择侧栏图片 · 保存后应用")
        action_width = self.choose.sizeHint().width() + self.clear.sizeHint().width() + 2 * CONTROL_GAP
        direction = (QBoxLayout.Direction.TopToBottom if self.width() < status_width + action_width
                     else QBoxLayout.Direction.LeftToRight)
        if direction != self._import_row.direction():
            self._import_row.setDirection(direction)
