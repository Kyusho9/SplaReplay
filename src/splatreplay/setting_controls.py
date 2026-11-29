"""Compact precise editors paired with animated bounded sliders."""
from PySide6.QtCore import QEvent, QEasingCurve, QObject, QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractSpinBox, QCheckBox, QHBoxLayout, QSlider, QWidget
from .ui_theme import CONTROL_GAP, SECTION_GAP, is_dark_theme, theme_colors


class AnimatedSettingSlider(QSlider):
    _TRACK_PAD = 14.0
    _TRACK_HEIGHT = 4.0
    _THUMB_RADIUS = 7.5
    _HOVER_HALO_RADIUS = 11.0
    _FOCUS_HALO_RADIUS = 12.5

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setMinimumWidth(100)
        self.setFixedHeight(32)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
        self._display = 0.0
        self._hovered = False
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(160)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.valueChanged.connect(self._animate)
        self.valueChanged.connect(self._target)

    def _animate(self, value):
        self._display = float(value)
        self.update()

    def _target(self, value):
        self.animation.stop()
        if self.isSliderDown() or not self.isVisible():
            self._animate(value)
        else:
            self.animation.setStartValue(self._display)
            self.animation.setEndValue(float(value))
            self.animation.start()

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (
            QEvent.Type.EnabledChange,
            QEvent.Type.PaletteChange,
            QEvent.Type.ApplicationPaletteChange,
            QEvent.Type.ThemeChange,
        ):
            if not self.isEnabled():
                self._hovered = False
            self.update()

    def wheelEvent(self, event):
        event.ignore()

    def _position(self, event):
        span = max(1.0, self.width() - self._TRACK_PAD * 2.0)
        fraction = min(1.0, max(0.0, (event.position().x() - self._TRACK_PAD) / span))
        self.setValue(round(self.minimum() + fraction * (self.maximum() - self.minimum())))

    def mousePressEvent(self, event):
        if self.isEnabled() and event.button() == Qt.MouseButton.LeftButton:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self._position(event)
            self.setSliderDown(True)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.isEnabled() and self.isSliderDown():
            self._position(event)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            if self.isEnabled():
                self._position(event)
            self.setSliderDown(False)
            self.update()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        c = theme_colors()
        is_dark = is_dark_theme(c)
        enabled = self.isEnabled()
        pressed = enabled and self.isSliderDown()
        focused = enabled and self.hasFocus()
        hovered = enabled and self._hovered
        if self.animation.state() != QVariantAnimation.State.Running:
            self._display = float(self.value())

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        y = self.height() / 2.0
        left = self._TRACK_PAD
        span = max(1.0, self.width() - self._TRACK_PAD * 2.0)
        denom = max(1, self.maximum() - self.minimum())
        ratio = max(0.0, min(1.0, (self._display - self.minimum()) / denom))
        x = left + ratio * span

        if not enabled:
            painter.setOpacity(0.55)

        track_h = self._TRACK_HEIGHT
        track_r = track_h / 2.0
        rail_color = c["hover"] if is_dark else c["gap"]
        rail_rect = QRectF(left, y - track_r, span, track_h)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(rail_color))
        painter.drawRoundedRect(rail_rect, track_r, track_r)

        fill_w = x - left
        if fill_w > 0.5:
            fill_color = c["accent"] if enabled else c["disabled"]
            fill_rect = QRectF(left, y - track_r, min(span, fill_w), track_h)
            painter.setBrush(QColor(fill_color))
            painter.drawRoundedRect(fill_rect, track_r, track_r)

        if focused or pressed:
            halo = QColor(c["accent"])
            halo.setAlpha(68 if is_dark else 56)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(halo)
            painter.drawEllipse(QPointF(x, y), self._FOCUS_HALO_RADIUS, self._FOCUS_HALO_RADIUS)
        elif hovered:
            halo = QColor(c["accent"])
            halo.setAlpha(30 if is_dark else 24)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(halo)
            painter.drawEllipse(QPointF(x, y), self._HOVER_HALO_RADIUS, self._HOVER_HALO_RADIUS)

        if enabled:
            shadow = QColor(0, 0, 0, 76 if is_dark else 24)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(shadow)
            painter.drawEllipse(
                QPointF(x, y + 1.0),
                self._THUMB_RADIUS + 0.3,
                self._THUMB_RADIUS + 0.3,
            )

        if not enabled:
            thumb_fill = QColor(c["raised"])
            thumb_border = QColor(c["disabled"])
            border_width = 1.25
        elif focused or pressed:
            thumb_fill = QColor(c["text"] if is_dark else "#ffffff")
            thumb_border = QColor(c["accent"])
            border_width = 2.0
        elif hovered:
            thumb_fill = QColor(c["text"] if is_dark else "#ffffff")
            thumb_border = QColor(c["accent"])
            border_width = 1.6
        else:
            thumb_fill = QColor(c["text"] if is_dark else "#ffffff")
            thumb_border = QColor(c["border"] if is_dark else c["track"])
            border_width = 1.5

        painter.setPen(QPen(thumb_border, border_width))
        painter.setBrush(thumb_fill)
        painter.drawEllipse(QPointF(x, y), self._THUMB_RADIUS, self._THUMB_RADIUS)


RETENTION_MATCHES_STOPS = (
    *range(1, 21),
    *range(25, 105, 5),
    *range(110, 210, 10),
    *range(250, 550, 50),
    *range(600, 1100, 100),
)
RETENTION_GB_STOPS = (
    0.0, 0.5, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0, 12.0, 15.0, 20.0,
    25.0, 30.0, 40.0, 50.0, 60.0, 80.0, 100.0, 120.0, 150.0, 200.0,
    250.0, 300.0, 400.0, 500.0, 600.0, 800.0, 1000.0, 1500.0, 2000.0,
    3000.0, 4096.0,
)
RETENTION_DAYS_STOPS = (
    0, 1, 2, 3, 5, 7, 10, 14, 21, 30, 45, 60, 90,
    120, 150, 180, 240, 300, 365, 540, 730,
)


class SliderNumberField(QWidget):
    def __init__(self, editor, title="", parent=None, *, stops=None, editor_width=88):
        super().__init__(parent)
        self.editor = editor
        self._syncing = False
        self.step = float(editor.singleStep())
        self.low = float(editor.minimum())
        self.stops = None
        self.slider = AnimatedSettingSlider(self)
        self.slider.setAccessibleName(title)
        self.slider.setToolTip("拖动快速调整，也可点击右侧数值精确输入；滚轮只滚动页面。")
        if stops is not None:
            high = float(editor.maximum())
            normalized = sorted({self.low, *(float(v) for v in stops if self.low <= float(v) <= high)})
            self.stops = tuple(normalized)
            self.slider.setRange(0, max(0, len(self.stops) - 1))
        else:
            self.slider.setRange(0, round((editor.maximum()-self.low)/self.step))
        self.slider.setPageStep(max(1, round(self.slider.maximum()/10)))
        editor.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        editor.setFixedWidth(editor_width)
        editor.setAlignment(Qt.AlignmentFlag.AlignRight)
        editor.setProperty("compactNumber", True)
        editor.setAccessibleName(title + " · 精确输入")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(CONTROL_GAP)
        layout.addWidget(self.slider, 1)
        layout.addWidget(editor)
        self.slider.valueChanged.connect(self._slide)
        editor.valueChanged.connect(self.sync)
        editor.installEventFilter(self)
        self.slider.setEnabled(editor.isEnabled())
        self.sync()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.EnabledChange:
            self.slider.setEnabled(self.editor.isEnabled())
        return False

    def _nearest_stop_index(self, value: float) -> int:
        stops = self.stops
        if not stops:
            return 0
        if value <= stops[0]:
            return 0
        if value >= stops[-1]:
            return len(stops) - 1
        # Keep small positive limits visually distinct from 0 ("不限").
        start = 1 if stops[0] == 0.0 and value > 0.0 and len(stops) > 1 else 0
        return min(range(start, len(stops)), key=lambda idx: abs(stops[idx] - value))

    def sync(self, *_args):
        self._syncing = True
        try:
            if self.stops is not None:
                target = self._nearest_stop_index(float(self.editor.value()))
            else:
                target = round((self.editor.value() - self.low) / self.step)
            target = max(self.slider.minimum(), min(self.slider.maximum(), target))
            self.slider.setValue(target)
            self.slider._target(self.slider.value())
        finally:
            self._syncing = False

    def _slide(self, value):
        if not self._syncing:
            if self.stops is not None:
                index = max(0, min(len(self.stops) - 1, int(value)))
                number = self.stops[index]
            else:
                number = self.low + value*self.step
            self.editor.setValue(int(round(number)) if isinstance(self.editor.value(), int) else float(number))


def modernize_settings(panel, owner):
    from PySide6.QtWidgets import QBoxLayout, QCheckBox, QComboBox, QFormLayout, QGroupBox, QLabel, QLayout
    keys = {"multikill_min", "multikill_window", "max_clips", "max_playback_seconds",
            "post_roll", "highlight_pre_roll", "death_pre_roll", "max_clip_seconds",
            "multikill_max_span", "results_skip_delay_seconds", "duck_multiplier"}
    selected = [owner.numeric[key] for key in keys]
    selected += [owner.sound_volume, owner.waiting_music_volume]
    custom_sliders = {}
    storage = getattr(owner, "storage_panel", None)
    if storage is not None:
        custom_sliders = {
            storage.matches: {"stops": RETENTION_MATCHES_STOPS, "editor_width": 108},
            storage.gigabytes: {"stops": RETENTION_GB_STOPS, "editor_width": 108},
            storage.days: {"stops": RETENTION_DAYS_STOPS, "editor_width": 108},
        }
        selected += list(custom_sliders)
    existing_fields = panel.findChildren(SliderNumberField)
    existing_editors = {field.editor for field in existing_fields}
    owner.number_fields = list(existing_fields)
    for editor in panel.findChildren(QAbstractSpinBox):
        editor.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        if editor in existing_editors:
            continue
        if editor not in selected:
            editor.setMaximumWidth(180)
            continue
        source = next((layout for layout in panel.findChildren(QLayout) if layout.indexOf(editor) >= 0), None)
        if source is None:
            continue
        title = "数值"
        if hasattr(source, "labelForField") and source.labelForField(editor):
            label = source.labelForField(editor)
            title = label.text()
            if '（' in title:
                if not editor.suffix():
                    title, unit = title.split('（', 1)
                    label.setText(title)
                    editor.setSuffix(' ' + unit.rstrip('）'))
                else:
                    title = title.split('（', 1)[0]
        elif isinstance(source, QBoxLayout) and isinstance(source.itemAt(0).widget(), QLabel):
            title = source.itemAt(0).widget().text()
        editor.setSuffix(editor.suffix().replace(' %', '%'))
        hidden = editor.isHidden()
        holder = QWidget()
        source.replaceWidget(editor, holder)
        field = SliderNumberField(editor, title, **custom_sliders.get(editor, {}))
        if editor.toolTip():
            field.setToolTip(editor.toolTip())
            field.slider.setToolTip(editor.toolTip())
            field.slider.setWhatsThis(editor.whatsThis())
            field.slider.setAccessibleDescription(editor.accessibleDescription())
            help_filter = editor.findChild(QObject, "focusHelp")
            if help_filter:
                field.slider.installEventFilter(help_filter)
        source.replaceWidget(holder, field)
        holder.hide()
        holder.deleteLater()
        field.setVisible(not hidden)
        editor.show()  # Visibility belongs to the whole row, not just its editor.
        owner.number_fields.append(field)
    from .ui_surfaces import CARD_PADDING, KeyboardFocusTracker
    for box in panel.findChildren(QGroupBox):
        layout = box.layout()
        if box.property("settingsContainer"):
            box.setTitle("")
            box.setFlat(True)
            if layout:
                layout.setContentsMargins(0, 0, 0, 0)
                layout.setSpacing(SECTION_GAP)
            continue
        title = box.title()
        box.setTitle('')
        box.setProperty('settingsCard', True)
        if layout:
            layout.setContentsMargins(*CARD_PADDING)
            layout.setSpacing(12)
        if title and isinstance(layout, (QBoxLayout, QFormLayout)):
            heading = QLabel(title)
            heading.setProperty('role', 'cardTitle')
            if isinstance(layout, QFormLayout):
                layout.insertRow(0, heading)
            else:
                layout.insertWidget(0, heading)
    for layout in panel.findChildren(QFormLayout):
        layout.setHorizontalSpacing(SECTION_GAP)
        layout.setVerticalSpacing(12)
        layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        layout.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        for row in range(layout.rowCount()):
            item = layout.itemAt(row, QFormLayout.ItemRole.LabelRole)
            if item and isinstance(item.widget(), QLabel):
                label = item.widget()
                label.setProperty("role", "fieldLabel")
                label.setProperty("settingsRowLabel", True)
                label.setFixedWidth(156)
                label.setWordWrap(True)
    # Existing horizontal sound/policy rows share the same label column.
    for layout in panel.findChildren(QBoxLayout):
        if layout.direction() != QBoxLayout.Direction.LeftToRight or layout.count() < 2:
            continue
        label = layout.itemAt(0).widget()
        if isinstance(label, QLabel) and not label.property("role"):
            label.setProperty("role", "fieldLabel")
            label.setProperty("settingsRowLabel", True)
            label.setFixedWidth(156)
            label.setWordWrap(True)
            layout.setSpacing(SECTION_GAP)
            layout.setAlignment(Qt.AlignmentFlag.AlignLeft)
    for combo in (owner.loop_policy, owner.color_mode, owner.full_record_end):
        combo.setSegmented()
    owner.settings_wheel_guard = SettingsWheelGuard(panel)
    for combo in panel.findChildren(QComboBox):
        combo.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        combo.installEventFilter(owner.settings_wheel_guard)
        # Source names can be long; leave those fields flexible.
        if combo not in owner.mapping.values():
            if getattr(combo, "segmented", lambda: False)():
                combo.setMinimumWidth(0)
                combo.setMaximumWidth(max(360, combo.sizeHint().width() + 32))
            else:
                combo.setMinimumWidth(180)
                combo.setMaximumWidth(320)
    for label in panel.findChildren(QLabel):
        if label.wordWrap() and not label.property("role"):
            label.setProperty('role', 'hint')
    owner.settings_focus_tracker = KeyboardFocusTracker(panel)
    verified_facts = {
        checkbox for key, checkbox in getattr(owner, "verified", {}).items()
        if key != "allow_streaming"
    }
    owner.setting_switches = []
    for check in panel.findChildren(QCheckBox):
        check.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
        if check in verified_facts:
            check.installEventFilter(owner.settings_focus_tracker)
        else:
            owner.setting_switches.append(SwitchIndicator(check))
    previous = owner._refresh_settings_visibility
    def refresh():
        previous()
        for field in owner.number_fields:
            field.sync()
        for switch in owner.setting_switches:
            switch.sync()
    owner._refresh_settings_visibility = refresh
    refresh()
    if hasattr(owner, "settings_pages") and hasattr(owner.settings_pages, "update_layout_mode"):
        owner.settings_pages.update_layout_mode()


class SettingsWheelGuard(QObject):
    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Wheel and not watched.hasFocus():
            event.ignore()
            return True
        return False


class SwitchCheckBox(QCheckBox):
    """Accessible checkbox paired with SwitchIndicator; full-row hit target and Enter toggle."""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.isEnabled():
                self.toggle()
            event.accept()
            return
        super().keyPressEvent(event)


class SwitchIndicator(QWidget):
    """Animated visual for the existing accessible checkbox; no duplicate setting state."""
    def __init__(self, check):
        super().__init__(check)
        self.check = check
        check.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
        check.setMinimumHeight(max(28, check.minimumHeight()))
        check.setCursor(Qt.CursorShape.PointingHandCursor)
        check.setProperty("animatedSwitch", True)
        style = check.style()
        if style is not None:
            style.unpolish(check)
            style.polish(check)
        self._target_checked = bool(check.isChecked())
        self._keyboard_focus = False
        self._hovered = False
        self.position = float(self._target_checked)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFixedSize(40, 28)
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(160)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.valueChanged.connect(self._frame)
        check.installEventFilter(self)
        check.toggled.connect(self._toggle)
        self._reposition()
        self.show()

    def _reposition(self):
        self.move(0, max(0, (self.check.height() - 28) // 2))

    def _sync_state(self):
        checked = bool(self.check.isChecked())
        running = self.animation.state() == QVariantAnimation.State.Running
        if running and self._target_checked == checked:
            return False
        changed = False
        if running:
            self.animation.stop()
            changed = True
        self._target_checked = checked
        target = float(checked)
        if self.position != target:
            self.position = target
            changed = True
        return changed

    def sync(self):
        self._reposition()
        if self._sync_state():
            self.update()

    def _frame(self, value):
        self.position = float(value)
        self.update()

    def _toggle(self, checked):
        checked = bool(checked)
        self._target_checked = checked
        self.animation.stop()
        self.animation.setStartValue(self.position)
        self.animation.setEndValue(float(checked))
        self.animation.start()

    def eventFilter(self, watched, event):
        etype = event.type()
        if etype == QEvent.Type.StyleChange:
            self.check.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
            self._reposition()
        elif etype in (QEvent.Type.Resize, QEvent.Type.Show):
            self._reposition()
        elif etype == QEvent.Type.Enter:
            self._hovered = True
            self.update()
        elif etype == QEvent.Type.Leave:
            self._hovered = False
            self.update()
        elif etype == QEvent.Type.MouseButtonPress:
            self._keyboard_focus = False
            self.update()
        elif etype == QEvent.Type.FocusIn:
            reason = event.reason()
            if reason == Qt.FocusReason.MouseFocusReason:
                self._keyboard_focus = False
            elif reason != Qt.FocusReason.ActiveWindowFocusReason:
                self._keyboard_focus = True
            self.update()
        elif etype == QEvent.Type.FocusOut:
            if event.reason() != Qt.FocusReason.ActiveWindowFocusReason:
                self._keyboard_focus = False
            self.update()
        elif etype == QEvent.Type.KeyPress and event.key() in (
            Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter
        ):
            self._keyboard_focus = True
            self.update()
        elif etype in (
            QEvent.Type.EnabledChange,
            QEvent.Type.PaletteChange,
            QEvent.Type.ApplicationPaletteChange,
            QEvent.Type.ThemeChange,
        ):
            self.update()
        elif etype == QEvent.Type.Paint and self._sync_state():
            self.update()
        return False

    def paintEvent(self, event):
        c = theme_colors()
        self._sync_state()
        checked = bool(self.check.isChecked())
        enabled = self.check.isEnabled()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not enabled:
            p.setOpacity(.45)
        track_rect = QRectF(3.0, 5.0, 34.0, 18.0)
        if checked:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(c['accent']))
            p.drawRoundedRect(track_rect, 9.0, 9.0)
        else:
            border_color = QColor(c['muted'])
            border_color.setAlpha(210 if (self._hovered and enabled) else 145)
            p.setPen(QPen(border_color, 1.0))
            p.setBrush(QColor(c['track']))
            p.drawRoundedRect(track_rect.adjusted(0.5, 0.5, -0.5, -0.5), 8.5, 8.5)
        if checked:
            thumb = QColor(c['on_accent'] if is_dark_theme(c) else '#ffffff')
            p.setPen(Qt.PenStyle.NoPen)
        else:
            thumb = QColor(c['text'] if is_dark_theme(c) else '#ffffff')
            edge = QColor(0, 0, 0, 70 if is_dark_theme(c) else 52)
            p.setPen(QPen(edge, 0.8))
        p.setBrush(thumb)
        p.drawEllipse(QPointF(12.0 + 16.0 * self.position, 14.0), 6.8, 6.8)
        if self.check.hasFocus() and self._keyboard_focus:
            p.setPen(QPen(QColor(c['accent']), 1.8))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(1.0, 3.0, 38.0, 22.0), 11.0, 11.0)
