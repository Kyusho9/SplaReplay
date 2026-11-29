from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QFormLayout,
    QFrame,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .choice_controls import ChoiceComboBox
from .config import Config

TRACK_STYLE_CHOICES: tuple[tuple[str, str], ...] = (
    ("ink", "潜行墨迹"),
    ("comet", "流星光线"),
)

EFFECT_PRESET_CHOICES: tuple[tuple[str, str], ...] = (
    ("off", "关闭"),
    ("soft", "柔和"),
    ("standard", "标准（默认）"),
    ("intense", "强烈"),
    ("custom", "自定义"),
)

LEVEL_CHOICES: tuple[tuple[int, str], ...] = (
    (0, "关闭"),
    (1, "轻度"),
    (2, "适中"),
    (3, "强烈"),
)

CUSTOM_LEVEL_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("analysis_rings", "波纹光环", "控制命中或事件触发时的扩散光环层级"),
    ("analysis_sparks", "火花与墨滴", "设置交锋时火花或墨滴的飞溅密度"),
    ("analysis_shake", "画面震动", "调节击倒、阵亡和团灭瞬间的镜头位移和倾斜幅度"),
)

PRESET_HINTS: dict[str, str] = {
    "off": "仅保留基础轨迹与标记，保持镜头稳定。",
    "soft": "光环和飞溅较轻，镜头平稳。",
    "standard": "交锋时镜头轻震一下。胜方继续前进，败方短暂散开下沉。",
    "intense": "交锋时镜头明显震动并短暂倾斜，伴随更密集的光环与飞溅。",
    "custom": "分别调整光环、飞溅和镜头震动。",
}


class AnalysisVisualControls(QWidget):
    """Native-themed visual settings form embedded inside the 对战分析室 card."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("analysisVisualControls")
        self.setAccessibleName("对战分析室视觉设置")
        self.setAccessibleDescription("配置对战分析室的轨迹样式、动效预设及自定义动效强度等级")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        self.controls: dict[str, ChoiceComboBox] = {}
        self._field_labels: dict[str, QLabel] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        primary_form = self._create_form_layout()
        root.addLayout(primary_form)

        track_combo = self._build_combo(
            parent=self,
            object_name="analysisTrackStyleCombo",
            choices=TRACK_STYLE_CHOICES,
            accessible_name="轨迹样式",
            accessible_description="选择对战分析室的轨迹样式",
            tooltip="分别以发光轨迹或墨迹呈现同一场交锋",
        )
        track_combo.setSegmented()
        self.controls["analysis_track_style"] = track_combo
        track_label = self._build_label("轨迹样式", track_combo)
        self._field_labels["analysis_track_style"] = track_label
        primary_form.addRow(track_label, track_combo)

        preset_combo = self._build_combo(
            parent=self,
            object_name="analysisEffectPresetCombo",
            choices=EFFECT_PRESET_CHOICES,
            accessible_name="动效预设",
            accessible_description="选择整体视觉动效预设，选择自定义后可分别调节三项强度",
            tooltip="选择预设动效强度，或切换至自定义单独调节各项等级",
        )
        self.controls["analysis_effect_preset"] = preset_combo
        preset_label = self._build_label("动效预设", preset_combo)
        self._field_labels["analysis_effect_preset"] = preset_label
        primary_form.addRow(preset_label, preset_combo)

        self.preset_description = QLabel(self)
        self.preset_description.setObjectName("analysisEffectPresetHint")
        self.preset_description.setProperty("role", "hint")
        self.preset_description.setWordWrap(True)
        self.preset_description.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.preset_description.setAccessibleName("动效预设说明")
        self.preset_description.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        hint_font = self.preset_description.font()
        if hint_font.pointSizeF() > 0:
            hint_font.setPointSizeF(max(9.0, hint_font.pointSizeF() - 1.0))
            self.preset_description.setFont(hint_font)
        primary_form.addRow("", self.preset_description)

        self._custom_container = QWidget(self)
        self._custom_container.setObjectName("analysisCustomEffectsContainer")
        self._custom_container.setAccessibleName("自定义动效强度")
        self._custom_container.setAccessibleDescription(
            "分别调节波纹光环、火花与墨滴与画面震动的强度等级"
        )
        self._custom_container.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )

        custom_layout = QVBoxLayout(self._custom_container)
        custom_layout.setContentsMargins(0, 2, 0, 0)
        custom_layout.setSpacing(8)

        self._custom_separator = QFrame(self._custom_container)
        self._custom_separator.setObjectName("analysisCustomEffectsDivider")
        self._custom_separator.setFrameShape(QFrame.Shape.NoFrame)
        self._custom_separator.setFixedHeight(1)
        self._custom_separator.setProperty("role", "divider")
        custom_layout.addWidget(self._custom_separator)

        custom_form = self._create_form_layout()
        custom_layout.addLayout(custom_form)

        for key, label_text, description in CUSTOM_LEVEL_FIELDS:
            combo = self._build_combo(
                parent=self._custom_container,
                object_name=f"{key}Combo",
                choices=LEVEL_CHOICES,
                accessible_name=label_text,
                accessible_description=description,
                tooltip=description,
            )
            self.controls[key] = combo
            label = self._build_label(label_text, combo, parent=self._custom_container)
            self._field_labels[key] = label
            custom_form.addRow(label, combo)

        root.addWidget(self._custom_container)

        self._align_label_widths()
        preset_combo.currentIndexChanged.connect(self.sync_visibility)
        self._configure_tab_order()
        self.sync_visibility()

    def _create_form_layout(self) -> QFormLayout:
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        return form

    def _build_label(
        self,
        text: str,
        buddy: ChoiceComboBox,
        parent: QWidget | None = None,
    ) -> QLabel:
        label = QLabel(text, parent or self)
        label.setBuddy(buddy)
        label.setWordWrap(False)
        label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        return label

    def _build_combo(
        self,
        parent: QWidget,
        object_name: str,
        choices: tuple[tuple[Any, str], ...],
        accessible_name: str,
        accessible_description: str,
        tooltip: str,
    ) -> ChoiceComboBox:
        combo = ChoiceComboBox(parent)
        combo.setObjectName(object_name)
        combo.setAccessibleName(accessible_name)
        combo.setAccessibleDescription(accessible_description)
        combo.setToolTip(tooltip)
        combo.setMinimumWidth(0)
        combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        for value, label in choices:
            combo.addItem(label, value)
        return combo

    def _align_label_widths(self) -> None:
        if not self._field_labels:
            return
        width = max(label.sizeHint().width() for label in self._field_labels.values())
        for label in self._field_labels.values():
            label.setMinimumWidth(width)

    def _configure_tab_order(self) -> None:
        ordered = (
            self.controls["analysis_track_style"],
            self.controls["analysis_effect_preset"],
            self.controls["analysis_rings"],
            self.controls["analysis_sparks"],
            self.controls["analysis_shake"],
        )
        for first, second in zip(ordered, ordered[1:]):
            self.setTabOrder(first, second)

    def load(self, cfg: Config) -> None:
        for key, combo in self.controls.items():
            with QSignalBlocker(combo):
                combo.setCurrentIndex(combo.findData(getattr(cfg, key)))
        self.sync_visibility()

    def write_to(self, cfg: Config) -> None:
        for key, combo in self.controls.items():
            setattr(cfg, key, combo.currentData())

    def sync_visibility(self) -> None:
        preset = self.controls["analysis_effect_preset"].currentData()
        preset_key = preset or "standard"
        is_custom = preset_key == "custom"

        self.preset_description.setText(PRESET_HINTS.get(preset_key, PRESET_HINTS["standard"]))
        self._custom_separator.setVisible(is_custom)
        self._custom_container.setVisible(is_custom)
        for key, _, _ in CUSTOM_LEVEL_FIELDS:
            self._field_labels[key].setVisible(is_custom)
            self.controls[key].setVisible(is_custom)
        self.updateGeometry()

