"""Animated choices that retain QComboBox's model, data and activation contract."""
from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPointF, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QComboBox, QLabel, QListView, QSizePolicy, QStyledItemDelegate, QStyle, QStyleOptionViewItem,
)
from .ui_surfaces import repolish, surface_tokens
from .ui_theme import CONTROL_RADIUS, INNER_RADIUS, theme_colors, watch_theme


class _Rows(QStyledItemDelegate):
    def __init__(self, view, combo):
        super().__init__(view)
        self.combo = combo

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        icon_reserve = (opt.decorationSize.width() + 8) if not opt.icon.isNull() else 0
        opt.text = opt.fontMetrics.elidedText(opt.text, Qt.TextElideMode.ElideMiddle,
                                              max(1, opt.rect.width() - 42 - icon_reserve))
        opt.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem,opt,painter,opt.widget)
        if index.row() == self.combo.currentIndex():
            c = theme_colors()
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(c['on_accent'] if opt.state & QStyle.StateFlag.State_Selected else c['accent']),1.8))
            rtl = opt.direction == Qt.LayoutDirection.RightToLeft
            x = (opt.rect.left() + 14) if rtl else (opt.rect.right() - 14)
            y = opt.rect.center().y()
            painter.drawPolyline(QPolygonF([QPointF(x-4,y),QPointF(x-1,y+3),QPointF(x+5,y-4)]))
            painter.restore()

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setHeight(max(36, size.height()))
        return size


class ChoiceComboBox(QComboBox):
    _SEG_INSET = 4.0
    _SEG_PAD_X = 16
    _SEG_COMPACT_PAD_X = 10
    _SEG_PAD_Y = 6
    _SEG_MIN_HEIGHT = 40
    _SEG_OUTER_RADIUS = float(CONTROL_RADIUS + 2)
    _SEG_INNER_RADIUS = max(4.0, _SEG_OUTER_RADIUS - _SEG_INSET + 0.5)

    def __init__(self, *args, **kwargs):
        self._segments = False
        super().__init__(*args, **kwargs)
        view = QListView(self)
        view.setItemDelegate(_Rows(view, self))
        view.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        view.setMouseTracking(True)
        view.entered.connect(lambda index: view.setToolTip(str(index.data() or '')))
        self.setView(view)
        self.setMaxVisibleItems(10)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setProperty("customChoice", True)
        self.setMouseTracking(True)
        self.setStyleSheet('QComboBox { combobox-popup: 0; } QComboBox::down-arrow { image: none; }')
        self._view_theme = watch_theme(view, self._style_view)
        self._hovered = False
        self._hover_index = -1
        self._fraction = 0.
        self._paint_index = -1
        self._motion = QVariantAnimation(self)
        self._motion.setDuration(160)
        self._motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._motion.valueChanged.connect(self._frame)
        self.currentIndexChanged.connect(self._changed)
        self.currentTextChanged.connect(self.setToolTip)
        self._popup_motion = QVariantAnimation(self)
        self._popup_motion.setDuration(140)
        self._popup_motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._popup_motion.valueChanged.connect(self._popup_frame)
        self._popup = None
        self._target_pos = QPoint()
        self._direction = 1
        self._closing = False
        self._arrow_progress = 0.
        self._arrow = QVariantAnimation(self)
        self._arrow.setDuration(160)
        self._arrow.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._arrow.valueChanged.connect(self._arrow_frame)
        for signal in (self.model().rowsInserted, self.model().rowsRemoved, self.model().modelReset, self.model().dataChanged):
            signal.connect(self._model_changed)

    def _style_view(self):
        c = theme_colors()
        t = surface_tokens(c)
        self.view().setStyleSheet(
            f"QListView {{ background:{c['surface']}; color:{c['text']}; font-size:14px; "
            f"border:1px solid {t['input_border']}; border-radius:{INNER_RADIUS}px; padding:5px; outline:none; }} "
            f"QListView::item {{ padding:7px 12px; border-radius:{CONTROL_RADIUS}px; }} "
            f"QListView::item:hover {{ background:{c['raised']}; }} "
            f"QListView::item:selected {{ background:{c['accent_fill']}; color:{c['on_accent']}; }} "
            f"QListView::item:disabled {{ color:{c['disabled']}; }}"
        )

    def _arrow_frame(self, value):
        self._arrow_progress = float(value)
        self.update()

    def _turn_arrow(self, target):
        self._arrow.stop()
        self._arrow.setStartValue(self._arrow_progress)
        self._arrow.setEndValue(float(target))
        self._arrow.start()

    def _model_changed(self, *_args):
        self._sync_segmented_property()
        self.updateGeometry()
        self.update()
        if self._popup is not None and self._popup.isVisible():
            if not self.count():
                self.hidePopup()
            else:
                self._place_popup()

    def _sync_segmented_property(self):
        is_seg = self.segmented()
        if self.property("segmentedChoice") != is_seg:
            self.setProperty("segmentedChoice", is_seg)
            repolish(self)
        if is_seg and not self.accessibleDescription():
            self.setAccessibleDescription("分段选项，可用方向键切换")

    def setSegmented(self, enabled=True):
        self._segments = bool(enabled)
        if self._segments:
            self.setMinimumHeight(self._SEG_MIN_HEIGHT)
            self.setMinimumWidth(0)
            self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        else:
            self.setMinimumHeight(0)
        self._sync_segmented_property()
        self._changed(self.currentIndex())
        self.updateGeometry()
        self.update()

    def segmented(self):
        return self._segments and self.count() == 2 and not self.isEditable()

    def _is_rtl(self):
        return self.layoutDirection() == Qt.LayoutDirection.RightToLeft

    def _segment_slot(self, index):
        return (1 - index) if self._is_rtl() else index

    def _index_at_x(self, x):
        slot = 0 if x < self.width() / 2.0 else 1
        return (1 - slot) if self._is_rtl() else slot

    def _segment_fonts(self):
        base_font = self.font()
        active_font = QFont(base_font)
        active_font.setWeight(QFont.Weight.DemiBold)
        return base_font, active_font

    def _segmented_size(self, pad_x, min_segment_w):
        _, active_font = self._segment_fonts()
        fm = QFontMetrics(active_font)
        max_text = max((fm.horizontalAdvance(self.itemText(i)) for i in range(2)), default=0)
        seg_w = max(min_segment_w, max_text + pad_x * 2)
        total_w = int(seg_w * 2 + self._SEG_INSET * 2 + 2)
        total_h = max(self._SEG_MIN_HEIGHT, fm.height() + int((self._SEG_PAD_Y + self._SEG_INSET) * 2))
        return QSize(total_w, total_h)

    def sizeHint(self):
        if self.segmented():
            return self._segmented_size(self._SEG_PAD_X, 88)
        return super().sizeHint()

    def minimumSizeHint(self):
        if self.segmented():
            size = self._segmented_size(self._SEG_COMPACT_PAD_X, 64)
            return QSize(min(200, size.width()), size.height())
        return super().minimumSizeHint()

    def changeEvent(self, event):
        super().changeEvent(event)
        etype = event.type()
        if etype in (QEvent.Type.FontChange, QEvent.Type.LayoutDirectionChange, QEvent.Type.StyleChange):
            if self.segmented():
                self.updateGeometry()
            self.update()
        elif etype in (QEvent.Type.EnabledChange, QEvent.Type.PaletteChange,
                       QEvent.Type.ApplicationPaletteChange, QEvent.Type.ThemeChange):
            self.update()

    def _frame(self, value):
        self._fraction = float(value)
        self.update()

    def _changed(self, index):
        self._paint_index = index
        self._motion.stop()
        if self.segmented() and self.isVisible():
            self._motion.setStartValue(self._fraction)
            self._motion.setEndValue(float(max(0, index)))
            self._motion.start()
        else:
            self._fraction = float(max(0, index))
        self.update()

    def _activate(self, index):
        if not self.isEnabled() or not 0 <= index < self.count():
            return
        model_index = self.model().index(index, self.modelColumn(), self.rootModelIndex())
        if not self.model().flags(model_index) & Qt.ItemFlag.ItemIsEnabled:
            return
        self.setCurrentIndex(index)
        self.activated.emit(index)
        self.textActivated.emit(self.currentText())

    def enterEvent(self, event):
        self._hovered = True
        if self.segmented():
            self.update()
        super().enterEvent(event)

    def mouseMoveEvent(self, event):
        if self.segmented():
            idx = self._index_at_x(event.position().x())
            if idx != self._hover_index:
                self._hover_index = idx
                self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._hover_index = -1
        if self.segmented():
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if self.segmented() and event.button() == Qt.MouseButton.LeftButton:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self._activate(self._index_at_x(event.position().x()))
            event.accept()
        else:
            super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if self.segmented():
            key = event.key()
            rtl = self._is_rtl()
            if key == Qt.Key.Key_Left:
                self._activate(1 if rtl else 0)
            elif key == Qt.Key.Key_Right:
                self._activate(0 if rtl else 1)
            elif key in (Qt.Key.Key_Up, Qt.Key.Key_Home):
                self._activate(0)
            elif key in (Qt.Key.Key_Down, Qt.Key.Key_End):
                self._activate(1)
            elif key in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._activate(self.currentIndex())
            else:
                super().keyPressEvent(event)
                return
            event.accept()
            return
        super().keyPressEvent(event)

    def wheelEvent(self, event):
        if self.segmented() or not self.hasFocus():
            event.ignore()
        else:
            super().wheelEvent(event)

    def paintEvent(self, event):
        if not self.segmented():
            super().paintEvent(event)
            c = theme_colors()
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            arrow_color = c['disabled'] if not self.isEnabled() else c['muted']
            painter.setPen(QPen(QColor(arrow_color), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            arrow_x = 16 if self._is_rtl() else (self.width() - 16)
            painter.translate(arrow_x, self.height() / 2)
            painter.rotate(180*self._arrow_progress)
            painter.drawPolyline(QPolygonF([QPointF(-4,-2),QPointF(0,2),QPointF(4,-2)]))
            return
        if self._paint_index != self.currentIndex():
            self._changed(self.currentIndex())
        c = theme_colors()
        t = surface_tokens(c)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        outer = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        focused = self.isEnabled() and self.hasFocus()
        if not self.isEnabled():
            border_pen = Qt.PenStyle.NoPen
            track_rect = outer
        elif focused:
            border_pen = QPen(QColor(c['accent']), 2.0)
            track_rect = outer
        elif self._hovered:
            border_pen = QPen(QColor(c['border']), 1.0)
            track_rect = outer.adjusted(0.5, 0.5, -0.5, -0.5)
        else:
            border_pen = QPen(QColor(t['input_border']), 1.0)
            track_rect = outer.adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(border_pen)
        painter.setBrush(QColor(c['raised']))
        painter.drawRoundedRect(track_rect, self._SEG_OUTER_RADIUS, self._SEG_OUTER_RADIUS)
        inset = self._SEG_INSET
        inner_h = max(1.0, self.height() - inset * 2.0)
        slot_w = max(1.0, (self.width() - inset * 2.0) / 2.0)
        inner_radius = min(self._SEG_INNER_RADIUS, inner_h / 2.0)
        if self.isEnabled() and self._hover_index in (0, 1) and self._hover_index != self.currentIndex():
            hover_slot = self._segment_slot(self._hover_index)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(c['hover']))
            painter.drawRoundedRect(QRectF(inset + hover_slot * slot_w, inset, slot_w, inner_h),
                                    inner_radius, inner_radius)
        visual_fraction = (1.0 - self._fraction) if self._is_rtl() else self._fraction
        painter.setPen(QPen(QColor(c['primary_border']), 1.0) if self.isEnabled() else Qt.PenStyle.NoPen)
        painter.setBrush(QColor(c['accent_fill'] if self.isEnabled() else c['hover']))
        painter.drawRoundedRect(QRectF(inset + visual_fraction * slot_w, inset, slot_w, inner_h),
                                inner_radius, inner_radius)
        base_font, active_font = self._segment_fonts()
        for index in range(2):
            active = index == self.currentIndex()
            painter.setFont(active_font if active else base_font)
            painter.setPen(QColor(c['disabled'] if not self.isEnabled() else
                                 c['on_accent'] if active else c['text']))
            slot = self._segment_slot(index)
            pill_rect = QRectF(inset + slot * slot_w, inset, slot_w, inner_h)
            fm = painter.fontMetrics()
            full_text = self.itemText(index)
            needed = fm.horizontalAdvance(full_text)
            if needed + self._SEG_PAD_X * 2 <= slot_w:
                pad_x = self._SEG_PAD_X
            elif needed + self._SEG_COMPACT_PAD_X * 2 <= slot_w:
                pad_x = self._SEG_COMPACT_PAD_X
            else:
                pad_x = 8
            text_rect = pill_rect.adjusted(pad_x, 0.0, -pad_x, 0.0)
            text = fm.elidedText(full_text, Qt.TextElideMode.ElideRight, max(1, int(text_rect.width())))
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, text)

    def showPopup(self):
        if self.segmented():
            return
        self._popup_motion.stop()
        super().showPopup()
        popup = self.view().window()
        if not popup.isVisible():
            return
        self._popup = popup
        self.view().setCurrentIndex(self.model().index(self.currentIndex(), self.modelColumn(), self.rootModelIndex()))
        self._place_popup()
        self._turn_arrow(1)
        self._popup_motion.setStartValue(0.)
        self._popup_motion.setEndValue(1.)
        self._popup_motion.start()

    def _place_popup(self):
        popup = self._popup
        screen = self.screen().availableGeometry()
        anchor = self.mapToGlobal(QPoint(0, self.height()+4))
        width = min(max(self.width(), popup.width()), screen.width()-16)
        height = min(max(1, min(self.count(),10))*36+12, screen.height()-16)
        self._direction = 1 if anchor.y()+height <= screen.bottom()-8 else -1
        y = anchor.y() if self._direction == 1 else self.mapToGlobal(QPoint()).y()-4-height
        x = max(screen.left()+8, min(anchor.x(), screen.right()-width-8))
        y = max(screen.top()+8, min(y, screen.bottom()-height-8))
        popup.resize(width,height)
        self._target_pos = QPoint(x,y)
        popup.move(self._target_pos)

    def _popup_frame(self, fraction):
        if self._popup is not None and self._popup.isVisible():
            self._popup.setWindowOpacity(float(fraction))
            self._popup.move(self._target_pos + QPoint(0, round(-6*self._direction*(1-fraction))))

    def hidePopup(self):
        self._popup_motion.stop()
        self._turn_arrow(0)
        popup = self.view().window()
        # Dismiss the real popup immediately: no delayed selection, focus or input grab.
        ghost = None
        if popup is not self.window() and popup.isVisible() and not self._closing:
            ghost = QLabel(None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus)
            ghost.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            ghost.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            ghost.setPixmap(popup.grab())
            ghost.setGeometry(popup.geometry())
        self._closing = True
        super().hidePopup()
        self._closing = False
        if ghost is not None:
            ghost.show()
            animation = QVariantAnimation(ghost)
            animation.setDuration(90)
            animation.setStartValue(1.)
            animation.setEndValue(0.)
            animation.valueChanged.connect(ghost.setWindowOpacity)
            animation.finished.connect(ghost.deleteLater)
            animation.start()
