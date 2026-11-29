"""A zoomable match clock; viewport changes never change stored I/O coordinates."""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QEvent, QEasingCurve, QPointF, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QBrush, QColor, QGradient, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QRegion
from PySide6.QtWidgets import QStyleOptionSlider, QToolTip

from .replay_range_slider import ReplayRangeSlider
from .platform_labels import PRIMARY_MODIFIER
from .room_chrome import _prefers_reduced_motion
from .ui_theme import CONTROL_RADIUS, theme_colors


class MatchTimelineSlider(ReplayRangeSlider):
    clip_clicked = Signal(str)
    clip_double_clicked = Signal(str)
    photo_clicked = Signal(str)
    view_changed = Signal(int, int)
    range_drag_started = Signal()
    range_drag_preview = Signal(object, object)
    range_dragged = Signal(object, object)
    MIN_VIEW_MS = 1000
    # Shared horizontal/vertical bands for both painting and hit-testing.
    _PAD_X = 12.
    _LANE_TOP = 5.
    _LANE_H = 19.
    _LANE_HIT_TOP = 0.
    _LANE_HIT_BOTTOM = 24.
    _PHOTO_Y = 24.
    _PHOTO_HIT_TOP = 19.
    _PHOTO_HIT_BOTTOM = 30.
    _RULER_HIT_TOP = 24.
    _RULER_HIT_BOTTOM = 43.
    _RULER_LABEL_TOP = 28.
    _RULER_LABEL_H = 15.
    _RULER_TICK_TOP = 43.
    _RULER_TICK_BOTTOM = 47.
    _TRACK_Y = 58.
    _MARK_HIT_TOP = 43.
    _MARK_HIT_PAD = 26.
    _CLIP_STYLE = {
        "kill": ("clip_kill", "击杀"), "multikill": ("clip_kill", "连杀"),
        "trade": ("clip_trade", "一换一"), "death": ("clip_death", "阵亡"), "manual": ("clip_manual", "手动"),
        "other": ("clip_other", "片段"),
    }
    _HEIGHT_BASE = 70
    _IO_HEIGHT = 15
    _OVERVIEW_HEIGHT = 9
    _STREAK_COLORS = {
        True: ("#ff5e7e", "#ffb84d", "#4be38a", "#38d4ff", "#9385ff"),
        False: ("#df3b66", "#cc790a", "#169b66", "#027eaf", "#655be2"),
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.spans, self.selected_id = [], ""
        self.photo_marks = []
        self._context = None
        self._view_start, self._view_end = float(self.minimum()), float(self.maximum())
        self._zoom_from = self._zoom_to = (self._view_start, self._view_end)
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(240)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.setStartValue(0.)
        self._animation.setEndValue(1.)
        self._animation.valueChanged.connect(self._animate_view)
        self._streak_timer = QTimer(self)
        self._streak_timer.setInterval(65)
        self._streak_timer.timeout.connect(self._advance_streak)
        self._streak_region = QRegion()
        self._streak_phase = 0.
        self._drag_x = None
        self._viewport_drag = None
        self._shift_gesture = None
        self._shift_dragged = False
        self._follow_after = 0.
        self._range_drag = None
        self._edit_bounds = (None, None)
        self._pan_timer = QTimer(self)
        self._pan_timer.setInterval(30)
        self._pan_timer.timeout.connect(self._pan_drag)
        self.rangeChanged.connect(self._range_changed)
        self._hover_point = None
        self._clip_label_side = {}
        self.setMouseTracking(True)
        # Lane 5-24, ruler 24-47, track at 58; I/O tags (66-81) and zoom overview expand height on demand.
        self.setFixedHeight(self._HEIGHT_BASE)
        self.setSingleStep(100)
        self.setPageStep(1000)
        self.setToolTip("单击色块：选择片段；双击：放大片段所在区间；双击空白：还原全局。\n"
                        "拖动下方播放位置或 I／O 边界；松手应用范围。\n"
                        "Shift＋单击放大该处；Shift＋拖动在全局框选放大，在局部平移。\n"
                        "放大后也可直接拖动刻度尺平移；播放时自动跟随。\n"
                        f"中键设置／清除 I／O。{PRIMARY_MODIFIER}＋滚轮缩放。")

    @property
    def range_drag_active(self):
        return self._range_drag is not None

    def _sync_height(self):
        height = self._HEIGHT_BASE
        if self.maximum() > self.minimum():
            if self.in_ms is not None or self.out_ms is not None:
                height += self._IO_HEIGHT
            if self.is_zoomed:
                height += self._OVERVIEW_HEIGHT
        if self.minimumHeight() != height:
            self.setFixedHeight(height)

    def set_selection(self, in_ms, out_ms):
        if not self.range_drag_active and (in_ms, out_ms) != (self.in_ms, self.out_ms):
            super().set_selection(in_ms, out_ms)
            self._sync_height()

    def set_edit_bounds(self, start_ms=None, end_ms=None):
        bounds = (start_ms, end_ms)
        if bounds != self._edit_bounds:
            self.cancel_range_drag()
            self._edit_bounds = bounds

    def cancel_range_drag(self):
        if self._range_drag is None:
            return
        self.in_ms, self.out_ms = self._range_drag["original"]
        self._range_drag = None
        self._drag_x = None
        self._pan_timer.stop()
        self._update_cursor(self._hover_point)
        self.range_drag_preview.emit(self.in_ms, self.out_ms)
        self.update()

    def _mark_at(self, point):
        # Guide line, track and the tag hanging below it (old 43-78 band included).
        if not self._MARK_HIT_TOP <= point.y() <= max(78., self._geometry()[3] + self._MARK_HIT_PAD):
            return ""
        nearest = sorted((abs(point.x()-self.position_for_value(value)), name)
                         for name, value in (("in", self.in_ms), ("out", self.out_ms))
                         if value is not None and self._view_start <= value <= self._view_end)
        return nearest[0][1] if nearest and nearest[0][0] <= 10 else ""

    def _move_range_boundary(self, x):
        if self._range_drag is None:
            return
        start, end = self._edit_bounds
        start = max(self.minimum(), self.minimum() if start is None else start)
        end = min(self.maximum(), self.maximum() if end is None else end)
        value = self.value_for_position(x)
        before = self.in_ms, self.out_ms
        if self._range_drag["name"] == "in":
            upper = min(end, self.out_ms if self.out_ms is not None else end)-250
            self.in_ms = max(start, min(value, upper)) if upper >= start else self.in_ms
        else:
            lower = max(start, self.in_ms if self.in_ms is not None else start)+250
            self.out_ms = min(end, max(value, lower)) if lower <= end else self.out_ms
        if (self.in_ms, self.out_ms) != before:
            self.range_drag_preview.emit(self.in_ms, self.out_ms)
            self.update()

    @property
    def view_range(self):
        """Visible global milliseconds, independent of the slider's global range."""
        return round(self._view_start), round(self._view_end)

    @property
    def zoom_factor(self):
        return max(1., (self.maximum()-self.minimum()) / max(1., self._view_end-self._view_start))

    @property
    def is_zoomed(self):
        return self._view_start > self.minimum()+.5 or self._view_end < self.maximum()-.5

    def set_spans(self, spans, selected_id=""):
        spans = list(spans)
        context = frozenset((span.entry.source, span.entry.match_id,
                             getattr(span.entry.clip, "source_epoch", "")) for span in spans)
        if self._context is not None and context != self._context:
            self.cancel_range_drag()
            self.reset_zoom(animated=False)
            self._end_viewport_drag()
            self._clip_label_side.clear()
        self._context = context
        self.spans, self.selected_id = spans, selected_id
        self._sync_streak_motion()
        if self._hover_point is not None:
            self._update_cursor(self._hover_point)
        self.update()

    def _range_changed(self, _minimum, _maximum):
        self._end_viewport_drag()
        self.cancel_range_drag()
        self._pan_timer.stop()
        self._clip_label_side.clear()
        self.reset_zoom(animated=False)

    def _bounded_view(self, start_ms, end_ms):
        total = self.maximum()-self.minimum()
        if total <= 0:
            return float(self.minimum()), float(self.maximum())
        width = min(total, max(min(self.MIN_VIEW_MS, total), end_ms-start_ms))
        start = max(self.minimum(), min((start_ms+end_ms-width)/2, self.maximum()-width))
        return float(start), float(start+width)

    def _apply_view(self, start, end):
        previous = self.view_range
        self._view_start, self._view_end = self._bounded_view(start, end)
        self._sync_streak_motion()
        self._sync_height()
        if self._hover_point is not None:
            self._update_cursor(self._hover_point)
            if self._is_pan_interaction(self._hover_point):
                QToolTip.hideText()
        self.update()
        if self.view_range != previous:
            self.view_changed.emit(*self.view_range)

    def _animate_view(self, progress):
        start, end = self._zoom_from
        target_start, target_end = self._zoom_to
        self._apply_view(start+(target_start-start)*progress, end+(target_end-end)*progress)

    def _set_view(self, start, end, animated):
        self._animation.stop()
        target = self._bounded_view(start, end)
        if not animated or target == (self._view_start, self._view_end) or _prefers_reduced_motion():
            self._apply_view(*target)
            return
        self._zoom_from = self._view_start, self._view_end
        self._zoom_to = target
        self._animation.start()

    def zoom_to_range(self, start_ms, end_ms, *, animated=True, padding=.12):
        """Frame a global range with proportional margins, without seeking."""
        if self.maximum() <= self.minimum() or end_ms <= start_ms:
            return False
        start, end = max(self.minimum(), start_ms), min(self.maximum(), end_ms)
        if end <= start:
            return False
        margin = max(0., padding) * (end-start)
        self._set_view(start-margin, end+margin, animated)
        return True

    def zoom_to_clip(self, clip_id, *, animated=True):
        span = next((item for item in self.spans if item.entry.clip_id == clip_id), None)
        return bool(span and self.zoom_to_range(span.start_ms, span.end_ms, animated=animated))

    def reset_zoom(self, *, animated=True):
        self._set_view(self.minimum(), self.maximum(), animated)

    def ensure_value_visible(self, value, *, animated=False):
        """Pan to a user-requested global position while preserving zoom."""
        width = self._view_end-self._view_start
        if width <= 0 or self._view_start <= value <= self._view_end:
            return
        value = max(self.minimum(), min(value, self.maximum()))
        self._set_view(value-width/2, value+width/2, animated)

    def follow_value(self, value):
        """Follow a running playhead, giving manual inspection a quiet interval."""
        if (not self.is_zoomed or self._viewport_drag is not None or self.isSliderDown()
                or self.range_drag_active or time.monotonic() < self._follow_after
                or self._animation.state() == QVariantAnimation.State.Running):
            return
        width = self._view_end-self._view_start
        if value < self._view_start+width*.08 or value > self._view_end-width*.08:
            self._set_view(value-width*.35, value+width*.65, True)

    def _contains_point(self, point):
        return (point is not None and 0. <= point.x() < self.width()
                and 0. <= point.y() < self.height())

    def _can_pan_at(self, point, modifiers=Qt.KeyboardModifier.NoModifier):
        """True when a left-drag at point starts viewport panning."""
        if (point is None or not self.isEnabled() or self.maximum() <= self.minimum()
                or not self.is_zoomed or self.isSliderDown() or self.range_drag_active
                or (self.photo_marks and not self.spans)):
            return False
        return (self._RULER_HIT_TOP < point.y() < self._RULER_HIT_BOTTOM
                or bool(modifiers & Qt.KeyboardModifier.ShiftModifier))

    def _is_pan_interaction(self, point=None):
        """Shared predicate for hand cursor and quiet pan feedback (no hover bubble/tooltip)."""
        if self._viewport_drag is not None:
            return True
        return self._can_pan_at(self._hover_point if point is None else point)

    def _end_viewport_drag(self, point=None):
        self._shift_gesture = None
        self._shift_dragged = False
        if self._viewport_drag is None:
            return
        self._viewport_drag = None
        self._follow_after = time.monotonic()+2.5
        if point is not None:
            self._hover_point = point if self._contains_point(point) else None
        elif self._hover_point is not None and not self._contains_point(self._hover_point):
            self._hover_point = None
        self._update_cursor(self._hover_point)
        self.update()

    def _geometry(self):
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        return option, self._PAD_X, max(1., self.width() - self._PAD_X * 2.), self._TRACK_Y

    def position_for_value(self, value):
        option, start, length, _ = self._geometry()
        fraction = (value-self._view_start) / max(1., self._view_end-self._view_start)
        if option.upsideDown:
            fraction = 1-fraction
        # Outside values deliberately stay outside: clipping must not turn an
        # offscreen clip or I/O mark into a clickable mark at the viewport edge.
        return start+fraction*length

    def value_for_position(self, x):
        option, start, length, _ = self._geometry()
        fraction = max(0., min(1., (x-start)/length))
        if option.upsideDown:
            fraction = 1-fraction
        value = round(self._view_start+fraction*(self._view_end-self._view_start))
        return max(self.minimum(), min(self.maximum(), value))

    def _rect(self, span):
        left, right = self.position_for_value(span.start_ms), self.position_for_value(span.end_ms)
        return QRectF(min(left, right), self._LANE_TOP, max(3., abs(right-left)), self._LANE_H)

    def _sync_streak_motion(self):
        dirty = QRegion()
        if self.isVisible() and self.isEnabled() and not self.window().isMinimized() and self.maximum() > self.minimum():
            _, start, length, _ = self._geometry()
            lane = QRectF(start, self._LANE_TOP, length, self._LANE_H)
            for span in self.spans:
                if (span.entry.timeline_kind == "multikill" and span.start_ms < self._view_end
                        and span.end_ms > self._view_start):
                    area = self._rect(span).intersected(lane)
                    if not area.isEmpty():
                        dirty |= QRegion(area.toAlignedRect().adjusted(-3, -3, 3, 3))
        self._streak_region = dirty
        if dirty.isEmpty() or _prefers_reduced_motion():
            self._streak_phase = 0.
            self._streak_timer.stop()
        elif not self._streak_timer.isActive():
            self._streak_phase = time.monotonic() / 5.6 % 1.
            self._streak_timer.start()

    def _advance_streak(self):
        self._streak_phase = time.monotonic() / 5.6 % 1.
        self.update(self._streak_region)

    def _clip_at(self, point):
        _, start, length, _ = self._geometry()
        if not self._LANE_HIT_TOP <= point.y() <= self._LANE_HIT_BOTTOM or not start <= point.x() <= start+length:
            return None
        hits = [span for span in self.spans if span.entry.clip.kind != "full_match"
                and span.start_ms < self._view_end and span.end_ms > self._view_start
                and self._rect(span).contains(point)]
        return min(hits, key=lambda item: item.end_ms-item.start_ms) if hits else None

    def mousePressEvent(self, event):
        if not self.isEnabled():
            event.ignore()
            return
        self._animation.stop()
        if event.button() == Qt.MouseButton.LeftButton and self._PHOTO_HIT_TOP <= event.position().y() <= self._PHOTO_HIT_BOTTOM:
            for at, key in self.photo_marks:
                if self._view_start <= at <= self._view_end and abs(self.position_for_value(at)-event.position().x()) <= 7:
                    self.photo_clicked.emit(key)
                    event.accept()
                    return
        if self.photo_marks and not self.spans:
            event.accept()
            return
        if event.button() == Qt.MouseButton.MiddleButton:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            if self.maximum() > self.minimum():
                x = event.position().x()
                nearest = sorted((abs(x-self.position_for_value(value)), name)
                                 for name, value in (("in", self.in_ms), ("out", self.out_ms))
                                 if value is not None and self._view_start <= value <= self._view_end)
                hit = nearest[0][1] if nearest and nearest[0][0] <= 10 else ""
                self.middle_clicked.emit(self.value_for_position(x), hit)
            event.accept()
            return
        shifted = (event.modifiers() == Qt.KeyboardModifier.ShiftModifier
                   and self.maximum() > self.minimum())
        if (event.button() == Qt.MouseButton.LeftButton
                and (shifted or self._can_pan_at(event.position(), event.modifiers()))):
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            pos = event.position()
            self._hover_point = pos if self._contains_point(pos) else None
            self._viewport_drag = (pos.x(), self._view_start, self._view_end)
            self._shift_gesture = ("pan" if self.is_zoomed else "range") if shifted else None
            self._shift_dragged = False
            self._set_viewport_cursor()
            QToolTip.hideText()
            self.update()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            mark = self._mark_at(event.position())
            if mark:
                self._range_drag = {"name": mark, "original": (self.in_ms, self.out_ms)}
                self._drag_x = event.position().x()
                self.range_drag_started.emit()
                event.accept()
                return
            span = self._clip_at(event.position())
            if span:
                self.clip_clicked.emit(span.entry.clip_id)
            elif event.position().y() > self._LANE_HIT_BOTTOM:
                self._drag_x = event.position().x()
                self.setSliderDown(True)
                self.setValue(self.value_for_position(self._drag_x))
                self._update_pan_timer()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self.isEnabled() and event.button() == Qt.MouseButton.LeftButton:
            span = self._clip_at(event.position())
            if span:
                self.zoom_to_clip(span.entry.clip_id)
                self.clip_double_clicked.emit(span.entry.clip_id)
            else:
                self.reset_zoom()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _update_pan_timer(self):
        _, start, length, _ = self._geometry()
        if self._drag_x is not None and not start <= self._drag_x <= start+length and self.is_zoomed:
            self._pan_timer.start()
        else:
            self._pan_timer.stop()

    def _pan_drag(self):
        if not (self.isSliderDown() or self.range_drag_active) or self._drag_x is None or not self.isEnabled():
            self._pan_timer.stop()
            return
        option, start, length, _ = self._geometry()
        overshoot = self._drag_x-min(max(self._drag_x, start), start+length)
        if not overshoot:
            self._pan_timer.stop()
            return
        direction = (1 if overshoot > 0 else -1) * (-1 if option.upsideDown else 1)
        shift = direction*(self._view_end-self._view_start)*min(.2, .025+abs(overshoot)/length*.3)
        self._apply_view(self._view_start+shift, self._view_end+shift)
        if self.range_drag_active:
            self._move_range_boundary(self._drag_x)
        else:
            self.setValue(self.value_for_position(self._drag_x))

    def _set_viewport_cursor(self):
        self.setCursor(Qt.CursorShape.CrossCursor if self._shift_gesture == "range" else Qt.CursorShape.ClosedHandCursor)

    def _update_cursor(self, point):
        """Pointer shape tells which gesture a press will start."""
        if self._viewport_drag is not None:
            self._set_viewport_cursor()
            return
        if not self.isEnabled() or self.maximum() <= self.minimum():
            self.unsetCursor()
        elif self.range_drag_active or (point is not None and not self.isSliderDown() and self._mark_at(point)):
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        elif point is not None and not self.isSliderDown() and self._clip_at(point) is not None:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        elif self._can_pan_at(point):
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.unsetCursor()

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            point = event.pos() if hasattr(event, "pos") else self._hover_point
            if self._is_pan_interaction(point):
                QToolTip.hideText()
                event.accept()
                return True
            span = self._clip_at(point) if point is not None else None
            if span is not None and span.entry.timeline_kind in ("trade", "death"):
                detail = "一换一 · 击倒 1 人，自己也阵亡" if span.entry.timeline_kind == "trade" else "阵亡片段"
                QToolTip.showText(event.globalPos(), detail + "\n" + self.toolTip(), self)
                event.accept()
                return True
        return super().event(event)

    def leaveEvent(self, event):
        self._hover_point = None
        self._update_cursor(None)
        self.update()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._viewport_drag is not None and not (event.buttons() & Qt.MouseButton.LeftButton):
            self._end_viewport_drag(pos)
        self._hover_point = pos if self._contains_point(pos) else None
        self._update_cursor(self._hover_point)
        if self._is_pan_interaction(self._hover_point):
            QToolTip.hideText()
        self.update()
        if self._viewport_drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
            origin, start, end = self._viewport_drag
            if self._shift_gesture:
                self._shift_dragged |= abs(pos.x() - origin) >= 5
                if self._shift_gesture == "range" or not self._shift_dragged:
                    event.accept()
                    return
            option, _, length, _ = self._geometry()
            shift = (origin-pos.x())/length*(end-start)*(-1 if option.upsideDown else 1)
            self._apply_view(start+shift, end+shift)
            event.accept()
            return
        if self.range_drag_active and event.buttons() & Qt.MouseButton.LeftButton:
            self._drag_x = pos.x()
            self._move_range_boundary(self._drag_x)
            self._update_pan_timer()
            event.accept()
            return
        if self.isSliderDown() and event.buttons() & Qt.MouseButton.LeftButton:
            self._drag_x = pos.x()
            self.setValue(self.value_for_position(self._drag_x))
            self._update_pan_timer()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._viewport_drag is not None:
            origin, start, end = self._viewport_drag
            gesture = self._shift_gesture
            dragged = self._shift_dragged or abs(event.position().x() - origin) >= 5
            self._end_viewport_drag(event.position())
            if gesture and not dragged:
                at = self.value_for_position(event.position().x())
                span = self._clip_at(event.position())
                if gesture == "range" and span is not None:
                    self.zoom_to_clip(span.entry.clip_id)
                else:
                    width = min(18_000, (end - start) / 2) if gesture == "range" else (end - start) / 2
                    self._set_view(at - width / 2, at + width / 2, True)
            elif gesture == "range":
                bounds = sorted((self.value_for_position(origin), self.value_for_position(event.position().x())))
                self.zoom_to_range(*bounds, padding=0)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self.range_drag_active:
            self._move_range_boundary(event.position().x())
            original = self._range_drag["original"]
            self._range_drag = None
            self._drag_x = None
            self._pan_timer.stop()
            pos = event.position()
            self._hover_point = pos if self._contains_point(pos) else None
            self._update_cursor(self._hover_point)
            if (self.in_ms, self.out_ms) != original:
                self.range_dragged.emit(self.in_ms, self.out_ms)
            self.update()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            self._pan_timer.stop()
            self._drag_x = None
            self.setValue(self.value_for_position(event.position().x()))
            self.setSliderDown(False)
            pos = event.position()
            self._hover_point = pos if self._contains_point(pos) else None
            self._update_cursor(self._hover_point)
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_streak_motion()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_streak_motion()

    def hideEvent(self, event):
        self._hover_point = None
        self._end_viewport_drag()
        self.cancel_range_drag()
        self._pan_timer.stop()
        self._animation.stop()
        self._streak_timer.stop()
        super().hideEvent(event)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.EnabledChange:
            if not self.isEnabled():
                self._end_viewport_drag()
                self.cancel_range_drag()
                QToolTip.hideText()
            self._update_cursor(self._hover_point)
            self._sync_streak_motion()
            self.update()
        elif event.type() == QEvent.Type.LayoutDirectionChange:
            self._sync_streak_motion()
        super().changeEvent(event)

    def wheelEvent(self, event):
        if self.isEnabled() and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y() or event.pixelDelta().y()
            if delta:
                self._animation.stop()
                anchor = self.value_for_position(event.position().x())
                factor = 1.35 ** (-delta/120)
                self._set_view(anchor+(self._view_start-anchor)*factor,
                               anchor+(self._view_end-anchor)*factor, True)
            event.accept()
            return
        # Scrolling the library must never silently seek a playing video.
        event.ignore()

    def keyPressEvent(self, event):
        previous = self.value()
        super().keyPressEvent(event)
        if self.value() != previous:
            self.ensure_value_visible(self.value())

    def _ticks(self):
        _, _, length, _ = self._geometry()
        # Roughly one labelled tick per 110 px keeps the ruler airy at 820 and 1440.
        interval = (self._view_end-self._view_start)/max(1., length/110.)
        steps = (100, 200, 500, 1000, 2000, 5000, 10_000, 15_000, 30_000,
                 60_000, 120_000, 300_000, 600_000, 1_800_000, 3_600_000)
        step = next((value for value in steps if value >= interval), steps[-1])
        first = math.ceil(self._view_start/step)*step
        return range(first, int(self._view_end)+1, step), step

    @staticmethod
    def _time_label(value, precise=False):
        seconds = value/1000
        hours = int(seconds//3600)
        prefix = f"{hours}:{int(seconds//60)%60:02d}" if hours else f"{int(seconds//60):02d}"
        return f"{prefix}:{seconds%60:04.1f}" if precise else f"{prefix}:{int(seconds)%60:02d}"

    def _clip_label_layout(self, clip_key, visible, full_text, fm, playhead_x, upside_down):
        """Place clip labels clear of the playhead line and top cap without flicker."""
        short_text = full_text[-2:]
        candidates = [(full_text, 5.), (short_text, 4.)] if short_text != full_text else [(full_text, 4.)]
        # Reserve enough horizontal clearance for both the vertical line halo and top cap.
        gap = 9.
        hyst = 18.
        state_key = (clip_key, bool(upside_down))
        for label, pad in candidates:
            tw = float(fm.horizontalAdvance(label))
            if visible.width() < tw + pad * 2.:
                continue
            center_x = visible.left() + (visible.width() - tw) / 2.
            if playhead_x is None or center_x >= playhead_x + gap or center_x + tw <= playhead_x - gap:
                self._clip_label_side.pop(state_key, None)
                return label, QRectF(center_x - 2., visible.top(), tw + 4., visible.height())
            left_min = visible.left() + pad
            left_max = min(visible.right() - pad, playhead_x - gap)
            right_min = max(visible.left() + pad, playhead_x + gap)
            right_max = visible.right() - pad
            left_w = left_max - left_min
            right_w = right_max - right_min
            left_fits = left_w >= tw
            right_fits = right_w >= tw
            if not left_fits and not right_fits:
                continue
            if left_fits and not right_fits:
                side = -1
            elif right_fits and not left_fits:
                side = 1
            else:
                prev = self._clip_label_side.get(state_key)
                mid = visible.center().x()
                if prev == -1 and playhead_x >= mid - hyst:
                    side = -1
                elif prev == 1 and playhead_x <= mid + hyst:
                    side = 1
                elif abs(left_w - right_w) <= 16.:
                    side = 1 if upside_down else -1
                else:
                    side = -1 if left_w > right_w else 1
            self._clip_label_side[state_key] = side
            x = min(center_x, left_max - tw) if side < 0 else max(center_x, right_min)
            return label, QRectF(x - 2., visible.top(), tw + 4., visible.height())
        self._clip_label_side.pop(state_key, None)
        return "", QRectF()

    @staticmethod
    def _subtract_intervals(start, end, blocked):
        """Return sorted open sub-intervals of [start, end] outside blocked spans."""
        intervals = sorted((max(start, a), min(end, b)) for a, b in blocked if b > start and a < end)
        result = []
        cursor = start
        for a, b in intervals:
            if a > cursor:
                result.append((cursor, a))
            cursor = max(cursor, b)
        if cursor < end:
            result.append((cursor, end))
        return result

    def _full_match_badge_rect(self, vis_left, vis_right, clip_rects, io_xs, playhead_x,
                               badge_w, badge_h, lane_top, lane_h, upside_down):
        """Find a quiet, unobstructed slot inside the visible full-match span."""
        inner_left = vis_left + 5.
        inner_right = vis_right - 5.
        if inner_right - inner_left < badge_w:
            return QRectF()
        blocked = [(rect.left() - 4., rect.right() + 4.) for rect in clip_rects]
        for io_x in io_xs:
            blocked.append((io_x - 5., io_x + 5.))
        gaps = self._subtract_intervals(inner_left, inner_right, blocked)
        if upside_down:
            gaps.reverse()
        top = lane_top + (lane_h - badge_h) / 2.
        play_pad = 10.
        for gl, gr in gaps:
            if gr - gl < badge_w:
                continue
            anchor = (gr - badge_w) if upside_down else gl
            if playhead_x is None or anchor + badge_w <= playhead_x - play_pad or anchor >= playhead_x + play_pad:
                return QRectF(anchor, top, badge_w, badge_h)
            sub_gaps = self._subtract_intervals(gl, gr, [(playhead_x - play_pad, playhead_x + play_pad)])
            if upside_down:
                sub_gaps.reverse()
            for sl, sr in sub_gaps:
                if sr - sl >= badge_w:
                    x = (sr - badge_w) if upside_down else sl
                    return QRectF(x, top, badge_w, badge_h)
        return QRectF()

    def _paint_full_match_base(self, painter, span, start, length, lane_top, lane_h, lane_radius, colors, dark):
        """Draw a quiet neutral coverage base and subtle real-boundary ticks for a selected full match."""
        raw_start = self.position_for_value(span.start_ms)
        raw_end = self.position_for_value(span.end_ms)
        span_left, span_right = min(raw_start, raw_end), max(raw_start, raw_end)
        vis_left, vis_right = max(start, span_left), min(start + length, span_right)
        if vis_right - vis_left < 1.:
            return None
        lane_bottom = lane_top + lane_h
        lane_path = QPainterPath()
        lane_path.addRoundedRect(QRectF(start, lane_top, length, lane_h), lane_radius, lane_radius)
        painter.save()
        painter.setClipPath(lane_path, Qt.ClipOperation.IntersectClip)
        base = QColor(colors["muted"])
        base.setAlpha(28 if dark else 22)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(base)
        painter.drawRect(QRectF(vis_left, lane_top, max(2., vis_right - vis_left), lane_h))
        rail = QColor(colors["muted"])
        rail.setAlpha(115 if dark else 95)
        painter.setBrush(rail)
        painter.drawRect(QRectF(vis_left, lane_bottom - 2., max(2., vis_right - vis_left), 2.))
        if vis_right - vis_left >= 10.:
            tick = QColor(colors["accent"])
            tick.setAlpha(185 if dark else 175)
            painter.setPen(QPen(tick, 2., Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            if start - .5 <= span_left <= start + length + .5:
                tx = max(start + 1.5, min(span_left + 1.5, start + length - 1.5))
                painter.drawLine(QPointF(tx, lane_top + 4.5), QPointF(tx, lane_bottom - 4.5))
            if start - .5 <= span_right <= start + length + .5:
                tx = max(start + 1.5, min(span_right - 1.5, start + length - 1.5))
                painter.drawLine(QPointF(tx, lane_top + 4.5), QPointF(tx, lane_bottom - 4.5))
        painter.restore()
        return vis_left, vis_right

    def _paint_full_match_badge(self, painter, vis_left, vis_right, clip_rects, io_xs, playhead_x,
                                lane_top, lane_h, colors, dark, upside_down):
        """Draw a compact, collision-free '整局' marker inside an open gap of the selected full match."""
        badge_font = painter.font()
        badge_font.setPixelSize(10)
        badge_font.setWeight(badge_font.Weight.DemiBold)
        painter.save()
        painter.setFont(badge_font)
        label = "整局"
        text_w = float(painter.fontMetrics().horizontalAdvance(label))
        dot_d = 4.5
        badge_w = text_w + 18.
        badge_h = 13.5
        rect = self._full_match_badge_rect(
            vis_left, vis_right, clip_rects, io_xs, playhead_x,
            badge_w, badge_h, lane_top, lane_h, upside_down
        )
        if not rect.isNull():
            fill = QColor(colors["raised"] if dark else colors["surface"])
            fill.setAlpha(232)
            edge = QColor(colors["border"])
            edge.setAlpha(190)
            painter.setPen(QPen(edge, 1.))
            painter.setBrush(fill)
            painter.drawRoundedRect(rect, badge_h / 2., badge_h / 2.)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colors["accent"]))
            dot_x = rect.left() + 5.
            dot_y = rect.center().y() - dot_d / 2.
            painter.drawEllipse(QRectF(dot_x, dot_y, dot_d, dot_d))
            ink = QColor(colors["text"])
            ink.setAlpha(210 if dark else 195)
            painter.setPen(ink)
            text_rect = QRectF(dot_x + dot_d + 3., rect.top(), text_w + 2., rect.height())
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
        painter.restore()

    def paintEvent(self, event):
        # QSlider's native handle only understands its global range; draw both
        # handle and annotations with the same viewport transform instead.
        # Vertical bands share the class constants used by hit-testing.
        painter = QPainter(self)
        colors = theme_colors()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(.45)
        option, start, length, y = self._geometry()
        lane_top, lane_h = self._LANE_TOP, self._LANE_H
        lane_radius = min(6., max(4., float(CONTROL_RADIUS) - 2.))
        dark = QColor(colors["window"]).lightness() < 128
        font = painter.font()
        font.setPixelSize(11)
        painter.setFont(font)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(colors["lane"]))
        painter.drawRoundedRect(QRectF(start, lane_top, length, lane_h), lane_radius, lane_radius)
        painter.setBrush(QColor(colors["gap"]))
        painter.drawRoundedRect(QRectF(start, y-3, length, 6), 3, 3)
        if self.maximum() <= self.minimum():
            painter.setOpacity(1)
            painter.setPen(QColor(colors["muted"]))
            font.setPixelSize(12)
            painter.setFont(font)
            painter.drawText(QRectF(start, lane_top, length, lane_h), Qt.AlignmentFlag.AlignCenter,
                             "选择录像后显示时间轴")
            return
        visible_spans = [span for span in self.spans
                         if span.end_ms > self._view_start and span.start_ms < self._view_end]
        hover = self._hover_point if self.isEnabled() else None
        pan_quiet = self._is_pan_interaction(hover)
        hovered = (self._clip_at(hover)
                   if hover is not None and not self.isSliderDown() and not pan_quiet else None)
        painter.save()
        painter.setClipRect(QRectF(start, 0, length, self.height()))
        # Recorded coverage: playable footage is solid, unsaved gaps stay dim.
        painter.setBrush(QColor(colors["track"]))
        for span in visible_spans:
            left, right = self.position_for_value(span.start_ms), self.position_for_value(span.end_ms)
            painter.drawRoundedRect(QRectF(min(left, right), y-3, max(2., abs(right-left)), 6), 3, 3)
        selected_full_bounds = []
        for span in visible_spans:
            if span.entry.clip.kind == "full_match" and span.entry.clip_id == self.selected_id:
                bounds = self._paint_full_match_base(
                    painter, span, start, length, lane_top, lane_h, lane_radius, colors, dark
                )
                if bounds is not None:
                    selected_full_bounds.append(bounds)
        if self.in_ms is not None or self.out_ms is not None:
            lower, upper = self._edit_bounds
            lower = self.minimum() if lower is None else lower
            upper = self.maximum() if upper is None else upper
            left = self.position_for_value(self.in_ms if self.in_ms is not None else lower)
            right = self.position_for_value(self.out_ms if self.out_ms is not None else upper)
            band = QColor(colors["accent"])
            band.setAlpha(34 if dark else 28)
            painter.fillRect(QRectF(min(left, right), lane_top, abs(right-left), y-lane_top), band)
            band = QColor(colors["accent_fill"])
            band.setAlpha(205 if dark else 225)
            if not dark:
                edge = QColor(colors["accent"])
                edge.setAlpha(115)
                painter.setPen(QPen(edge, 1.))
            else:
                painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(band)
            painter.drawRoundedRect(QRectF(min(left, right), y-4, abs(right-left), 8), 3, 3)
            painter.setPen(Qt.PenStyle.NoPen)
        # Clip lane: longest first so short clips nested inside stay clickable and visible.
        lane_font = painter.font()
        lane_font.setPixelSize(11)
        lane_font.setWeight(lane_font.Weight.DemiBold)
        painter.setFont(lane_font)
        raw_playhead_x = self.position_for_value(self.value())
        playhead_x = (max(start, min(raw_playhead_x, start+length))
                      if start-.5 <= raw_playhead_x <= start+length+.5 else None)
        if selected_full_bounds:
            clip_rects = [self._rect(span) for span in visible_spans if span.entry.clip.kind != "full_match"]
            io_xs = [self.position_for_value(value) for value in (self.in_ms, self.out_ms)
                     if value is not None and self._view_start <= value <= self._view_end]
            for vis_left, vis_right in selected_full_bounds:
                self._paint_full_match_badge(
                    painter, vis_left, vis_right, clip_rects, io_xs, playhead_x,
                    lane_top, lane_h, colors, dark, option.upsideDown
                )
        viewport = QRectF(start, lane_top, length, lane_h)
        for span in sorted(visible_spans, key=lambda item: item.start_ms-item.end_ms):
            if span.entry.clip.kind != "full_match":
                self._paint_clip_span(painter, span, viewport, colors, dark, hovered is span, playhead_x, option.upsideDown)
        painter.setFont(font)
        painter.restore()
        painter.setPen(QColor(colors["surface"]))
        painter.setBrush(QColor(colors["accent"]))
        for at, _key in self.photo_marks:
            if self._view_start <= at <= self._view_end:
                x = self.position_for_value(at)
                py = self._PHOTO_Y
                painter.drawPolygon(QPolygonF([QPointF(x, py-5), QPointF(x+5, py),
                                               QPointF(x, py+5), QPointF(x-5, py)]))
        # Ruler: labelled major ticks, quiet minor ticks, labels never collide
        # in normal, reversed (upsideDown), or narrow windows.
        ticks, step = self._ticks()
        minor_count = {15_000: 3, 30_000: 6, 60_000: 6, 1_800_000: 6}.get(
            step, 4 if str(step)[0] == "2" else 5)
        minor = step/minor_count
        painter.setPen(QPen(QColor(colors["border"]), 1))
        first_minor = math.ceil(self._view_start/minor)
        index = first_minor
        while index*minor <= self._view_end:
            if round(index*minor) % step:
                x = self.position_for_value(index*minor)
                if start-.5 <= x <= start+length+.5:
                    painter.drawLine(QPointF(x, self._RULER_TICK_TOP+1), QPointF(x, self._RULER_TICK_BOTTOM))
            index += 1
        painter.setPen(QColor(colors["muted"]))
        drawn_labels = []
        for value in ticks:
            x = self.position_for_value(value)
            if not start-.5 <= x <= start+length+.5:
                continue
            painter.drawLine(QPointF(x, self._RULER_TICK_TOP), QPointF(x, self._RULER_TICK_BOTTOM))
            label = self._time_label(value, step < 1000)
            width = painter.fontMetrics().horizontalAdvance(label)+4
            left = max(0., min(x-width/2, max(0., self.width()-width)))
            box = QRectF(left, self._RULER_LABEL_TOP, width, self._RULER_LABEL_H)
            padded = box.adjusted(-3., 0., 3., 0.)
            if not any(padded.intersects(other) for other in drawn_labels):
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter, label)
                drawn_labels.append(box)
        # I/O: thin guides through the lane plus grabbable tags under the track.
        bold = painter.font()
        bold.setWeight(bold.Weight.Bold)
        visible_marks = []
        for name, key, value, token in (("I", "in", self.in_ms, "accent"), ("O", "out", self.out_ms, "warning")):
            if value is None or not self._view_start <= value <= self._view_end:
                continue
            x = self.position_for_value(value)
            dragging = self._range_drag is not None and self._range_drag["name"] == key
            tag_w, tag_h = (18., 15.) if dragging else (16., 13.)
            tag_y = y+7. if dragging else y+8.
            tag_x = max(1., min(x-tag_w/2, max(1., self.width()-tag_w-1.)))
            visible_marks.append([name, key, x, token, dragging, tag_x, tag_y, tag_w, tag_h])
        if len(visible_marks) == 2:
            # Separate overlapping I/O badges visually in both normal and upsideDown axes.
            ordered = sorted(visible_marks, key=lambda item: item[2])
            left_mark, right_mark = ordered
            gap = 2.
            overlap = (left_mark[5]+left_mark[7]+gap) - right_mark[5]
            if overlap > 0:
                left_mark[5] = max(1., left_mark[5]-overlap/2)
                right_mark[5] = min(max(1., self.width()-right_mark[7]-1.), left_mark[5]+left_mark[7]+gap)
                left_mark[5] = max(1., right_mark[5]-left_mark[7]-gap)
        for name, _key, x, token, dragging, tag_x, tag_y, tag_w, tag_h in visible_marks:
            color = QColor(colors[token])
            guide = QColor(color)
            guide.setAlpha(155)
            painter.setPen(QPen(guide, 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(x, lane_top), QPointF(x, y-5))
            painter.setPen(QPen(color, 2))
            painter.drawLine(QPointF(x, y-6), QPointF(x, y+7))
            tag = QRectF(tag_x, tag_y, tag_w, tag_h)
            painter.setPen(QPen(QColor(colors["text"]), 1.2) if dragging else Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(tag, 3, 3)
            painter.setPen(QColor("#111522" if color.lightness() > 140 else "#ffffff"))
            painter.setFont(bold)
            painter.drawText(tag, Qt.AlignmentFlag.AlignCenter, name)
            painter.setFont(font)
        # Playhead: unbroken vertical position line with top cap and crisp handle;
        # a chevron at the viewport edge means it lies outside this zoomed view.
        x = self.position_for_value(self.value())
        ink = QColor(colors["text"])
        head_ink = QColor("#ffffff") if dark else QColor(colors["text"])
        halo = QColor(colors["surface"])
        if start-.5 <= x <= start+length+.5:
            px = max(start, min(x, start+length))
            near_head = (not pan_quiet and hover is not None
                         and abs(hover.x()-px) <= 10 and self._MARK_HIT_TOP <= hover.y() <= y+12)
            line_halo = QColor(halo)
            line_halo.setAlpha(210)
            painter.setPen(QPen(line_halo, 3.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(px, 3.0), QPointF(px, y+6.5))
            painter.setPen(QPen(head_ink, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(px, 3.0), QPointF(px, y+6.5))
            cap = QPolygonF([QPointF(px-4.2, 1.8), QPointF(px+4.2, 1.8),
                             QPointF(px+4.2, 4.2), QPointF(px, 7.2), QPointF(px-4.2, 4.2)])
            painter.setPen(QPen(halo, 1.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(head_ink)
            painter.drawPolygon(cap)
            radius = 7.5 if self.isSliderDown() else (6.8 if near_head else 6.2)
            if self.isSliderDown() or self.hasFocus():
                ring = QColor(colors["accent"])
                ring.setAlpha(165 if self.isSliderDown() else 135)
                painter.setPen(QPen(ring, 1.6 if self.isSliderDown() else 1.25))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QPointF(px, y), radius+2.4, radius+2.4)
            painter.setPen(QPen(halo, 2.2))
            painter.setBrush(head_ink)
            painter.drawEllipse(QPointF(px, y), radius, radius)
        else:
            edge, direction = (start, 1) if x < start else (start+length, -1)
            chevron = QPolygonF([QPointF(edge+direction*5.5, y-5.5), QPointF(edge, y),
                                 QPointF(edge+direction*5.5, y+5.5)])
            painter.setPen(QPen(halo, 3.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPolyline(chevron)
            painter.setPen(QPen(head_ink, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPolyline(chevron)
        # Time bubble: follows the drag (local seek, applied on release) or the pointer.
        bubble_value = None
        if self.isSliderDown():
            bubble_value, bubble_x, accent = self.value(), x, True
        elif self._range_drag is not None:
            value = self.in_ms if self._range_drag["name"] == "in" else self.out_ms
            if value is not None:
                bubble_value, bubble_x, accent = value, self.position_for_value(value), True
        elif not pan_quiet and hover is not None and start <= hover.x() <= start+length and hovered is None:
            bubble_x = hover.x()
            bubble_value, accent = self.value_for_position(bubble_x), False
            guide = QColor(ink)
            guide.setAlpha(70)
            painter.setPen(QPen(guide, 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(bubble_x, self._RULER_TICK_TOP), QPointF(bubble_x, y+6))
        if bubble_value is not None and start-1 <= bubble_x <= start+length+1:
            text = self._time_label(bubble_value, self._view_end-self._view_start < 120_000)
            painter.setFont(bold)
            width = painter.fontMetrics().horizontalAdvance(text)+14
            left = max(0., min(bubble_x-width/2, self.width()-width))
            box = QRectF(left, self._RULER_LABEL_TOP-1., width, self._RULER_LABEL_H+1.)
            painter.setPen(Qt.PenStyle.NoPen if accent else QPen(QColor(colors["border"]), 1))
            painter.setBrush(QColor(colors["accent_fill"] if accent else colors["raised"]))
            painter.drawRoundedRect(box, 8, 8)
            painter.setPen(QColor(colors["on_accent"] if accent else colors["text"]))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
            painter.setFont(font)
        if self._shift_gesture == "range" and self._shift_dragged and hover is not None:
            origin = self._viewport_drag[0]
            left, right = sorted((max(start, min(origin, start + length)),
                                  max(start, min(hover.x(), start + length))))
            tint = QColor(colors["accent"])
            tint.setAlpha(38)
            painter.setPen(QPen(QColor(colors["accent"]), 1.))
            painter.setBrush(tint)
            painter.drawRoundedRect(QRectF(left, lane_top, right - left, y + 5 - lane_top), 4, 4)
        # Overview: whole-match strip, only while zoomed, sharing the
        # slider's direction so the window sits where the view really is.
        if self.is_zoomed:
            bar_h = 4.
            has_io = self.in_ms is not None or self.out_ms is not None
            min_top = y + (27. if has_io else 13.)
            top = min(max(min_top, self.height() - bar_h - 3.), self.height() - bar_h - 1.)
            top = max(0., top)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colors["gap"]))
            painter.drawRoundedRect(QRectF(start, top, length, bar_h), 2, 2)
            left, right = self._overview_window(start, length)
            window = QColor(colors["accent"])
            window.setAlpha(78 if dark else 66)
            painter.setPen(QPen(QColor(colors["accent"]), 1.))
            painter.setBrush(window)
            painter.drawRoundedRect(QRectF(left, top-1., right-left, bar_h+2.), 2, 2)
            px = self._overview_x(self.value(), start, length)
            painter.setPen(QPen(QColor(colors["text"]), 1.5))
            painter.drawLine(QPointF(px, top-1.), QPointF(px, top+bar_h+1.))

    @staticmethod
    def _blend_color(color, target, ratio):
        inv = 1. - ratio
        return QColor(
            int(round(color.red() * inv + target.red() * ratio)),
            int(round(color.green() * inv + target.green() * ratio)),
            int(round(color.blue() * inv + target.blue() * ratio)),
            int(round(color.alpha() * inv + target.alpha() * ratio)),
        )

    @staticmethod
    def _clip_shape_path(rect, kind, reversed_axis):
        """Bilateral chamfers mark trades, a single folded corner marks deaths."""
        path = QPainterPath()
        radius = min(3., rect.width()/2)
        if kind == "trade":
            cut = min(3.5, rect.width() * .28, rect.height() * .26)
            left, top, right, bottom = rect.getCoords()
            path.addPolygon(QPolygonF([QPointF(left + cut, top), QPointF(right - cut, top),
                                       QPointF(right, top + cut), QPointF(right, bottom - cut),
                                       QPointF(right - cut, bottom), QPointF(left + cut, bottom),
                                       QPointF(left, bottom - cut), QPointF(left, top + cut)]))
            path.closeSubpath()
            return path
        if kind != "death" or rect.width() < 7.:
            path.addRoundedRect(rect, radius, radius)
            return path
        left, top, right, bottom = rect.left(), rect.top(), rect.right(), rect.bottom()
        cut = min(5., rect.width() / 2.)
        upper_left, upper_right = (cut, radius) if reversed_axis else (radius, cut)
        path.moveTo(left + upper_left, top)
        path.lineTo(right - upper_right, top)
        if reversed_axis:
            path.quadTo(right, top, right, top + upper_right)
        else:
            path.lineTo(right, top + upper_right)
        path.lineTo(right, bottom - radius)
        path.quadTo(right, bottom, right - radius, bottom)
        path.lineTo(left + radius, bottom)
        path.quadTo(left, bottom, left, bottom - radius)
        path.lineTo(left, top + upper_left)
        if not reversed_axis:
            path.quadTo(left, top, left + upper_left, top)
        path.closeSubpath()
        return path

    def _paint_streak(self, painter, path, rect, visible, dark):
        # Anchor the wrapping gradient to the actual clip, even when panned partway through it.
        period = min(320., max(16., rect.width()))
        x = visible.left() - (visible.left() - rect.left() + self._streak_phase * period) % period
        rim = QLinearGradient(x, 0., x + period, 0.)
        rim.setSpread(QGradient.Spread.RepeatSpread)
        body = QLinearGradient(rim)
        spectrum = self._STREAK_COLORS[dark]
        for index, color in enumerate((*spectrum, spectrum[0])):
            stop = index / len(spectrum)
            rim.setColorAt(stop, QColor(color))
            body.setColorAt(stop, QColor(color).darker(132 if dark else 125))
        painter.save()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setOpacity(painter.opacity() * (.33 if dark else .22))
        painter.setPen(QPen(QBrush(rim), 4.2))
        painter.drawPath(path)
        painter.restore()
        painter.fillPath(path, body)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QBrush(rim), 1.35))
        painter.drawPath(path)

    @staticmethod
    def _paint_clip_glyph(painter, kind, center, ink, glyph_width=13.):
        painter.save()
        painter.translate(center)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        if kind == "death":
            painter.setPen(QPen(ink, 1.65, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(-2.5, -2.5), QPointF(2.5, 2.5))
            painter.drawLine(QPointF(-2.5, 2.5), QPointF(2.5, -2.5))
        elif kind == "trade":
            painter.setPen(QPen(ink, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for direction in (-1., 1.):
                y = -1.75 * direction
                tip = QPointF(3. * direction, y)
                painter.drawLine(QPointF(-3. * direction, y), tip)
                painter.drawLine(QPointF(1.3 * direction, y - 1.6 * direction), tip)
        elif kind == "multikill":
            # Normalized coordinates keep the dark rims and two coloured reflections crisp at any DPI.
            painter.scale(glyph_width / 40., glyph_width / 40.)
            rim = QPainterPath(QPointF(-20., -5.))
            rim.quadTo(-13., -9., -3., -5.)
            rim.quadTo(0., -4., 3., -5.)
            rim.quadTo(13., -9., 20., -5.)
            rim.lineTo(19.5, -2.)
            rim.lineTo(18., -1.7)
            rim.quadTo(16.7, 6.8, 12., 7.)
            rim.quadTo(4.5, 8.5, 2.9, 3.)
            rim.lineTo(1.3, -.7)
            rim.quadTo(0., -1.6, -1.3, -.7)
            rim.lineTo(-2.9, 3.)
            rim.quadTo(-4.5, 8.5, -12., 7.)
            rim.quadTo(-16.7, 6.8, -18., -1.7)
            rim.lineTo(-19.5, -2.)
            rim.closeSubpath()
            painter.setPen(QPen(QColor("#17243a"), 1.6, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(QColor("#354e70"))
            painter.drawPath(rim)
            painter.setClipPath(rim, Qt.ClipOperation.IntersectClip)
            painter.setPen(Qt.PenStyle.NoPen)
            for x, top, bottom in ((-10., "#ffc28e", "#f5abf2"), (10., "#76e5ff", "#f2ffa9")):
                sheen = QLinearGradient(x, -5.5, x - 4., 6.)
                sheen.setColorAt(0., QColor(top))
                sheen.setColorAt(1., QColor(bottom))
                painter.setBrush(sheen)
                painter.drawPolygon(QPolygonF([QPointF(x, -5.8), QPointF(x+4.5, -5.6),
                                               QPointF(x+.1, 6.3), QPointF(x-4.5, 6.1)]))
        elif kind == "kill":
            painter.drawPolygon(QPolygonF([QPointF(0., -3.), QPointF(3., 0.), QPointF(0., 3.), QPointF(-3., 0.)]))
        elif kind == "manual":
            painter.drawPolygon(QPolygonF([QPointF(-2.5, -3.5), QPointF(2.5, -3.5), QPointF(2.5, 3.5),
                                           QPointF(0., 1.), QPointF(-2.5, 3.5)]))
        else:
            painter.drawRoundedRect(QRectF(-2., -2., 4., 4.), 1., 1.)
        painter.restore()

    def _paint_clip_span(self, painter, span, viewport, colors, dark, hovered, playhead_x, reversed_axis):
        entry = span.entry
        kind = entry.timeline_kind
        color_token, label = self._CLIP_STYLE.get(kind, self._CLIP_STYLE["other"])
        base = QColor(colors[color_token])
        accent = QColor(colors["accent"])
        ink = QColor(colors["clip_text"])
        selected = entry.clip_id == self.selected_id
        rect = self._rect(span)
        visible = rect.intersected(viewport)
        if visible.isEmpty():
            return
        # Allow a clipped end to continue past the viewport, but keep even a
        # match-long span inside Qt's raster coordinate range at maximum zoom.
        body = rect.intersected(viewport.adjusted(-8., 0., 8., 0.))
        path = self._clip_shape_path(body.adjusted(.35, .35, -.35, -.35), kind, reversed_axis)
        if selected:
            fill = base.lighter(106) if dark else base.darker(108)
            link = QColor(accent)
            link.setAlpha(52 if dark else 36)
            painter.fillRect(QRectF(visible.left(), viewport.bottom(), visible.width(),
                                    self._TRACK_Y - 3. - viewport.bottom()), link)
            crown = QRectF(visible.left(), viewport.top()-3., visible.width(), 2.)
            painter.fillRect(crown, accent)
        elif hovered:
            fill = base if dark else base.darker(110)
        else:
            fill = self._blend_color(base, QColor(colors["lane"]), .14) if dark else base
        streak = kind == "multikill"
        if streak:
            self._paint_streak(painter, path, rect, visible, dark)
        else:
            painter.fillPath(path, fill)
            trim = base.darker(152 if dark else 132)
            trim.setAlpha(190)
            painter.save()
            painter.setClipPath(path, Qt.ClipOperation.IntersectClip)
            if kind == "manual":
                for x in (body.left(), body.right()-2.2):
                    painter.fillRect(QRectF(x, body.top(), 2.2, body.height()), trim)
            else:
                y = body.top() if kind == "kill" else body.bottom()-2.
                painter.fillRect(QRectF(body.left(), y, body.width(), 2.), trim)
            painter.restore()
        if not streak or selected or hovered:
            edge = accent if selected else QColor(colors["text"]) if hovered else base.darker(145)
            painter.setPen(QPen(edge, 1.5 if selected or hovered else .8))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        rank = getattr(entry, "selected_rank", None)
        if rank:
            label = f"精选{rank} · {label}"
        key = entry.clip_id or (span.start_ms, span.end_ms)
        caption, label_rect = self._clip_label_layout(key, visible, label, painter.fontMetrics(),
                                                      playhead_x, reversed_axis)
        if streak and visible.width() < 56.:
            caption = ""
        if caption:
            if streak:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(12, 19, 31, 174))
                painter.drawRoundedRect(label_rect.adjusted(-1., 2., 1., -2.), 4., 4.)
            painter.setPen(QColor("white") if streak else ink)
            painter.drawText(label_rect, Qt.AlignmentFlag.AlignCenter, caption)
        # A short clip has room for just a symbol. On a wide clip, keep that
        # symbol beside its label and away from the playhead at either zoom.
        blocked = [] if playhead_x is None else [(playhead_x-4., playhead_x+4.)]
        glyph_width = min(23., max(8., visible.width() - 6.)) if streak else 8.
        gap = glyph_width / 2. + .5 if streak else 3.5
        slots = self._subtract_intervals(visible.left()+1.5, visible.right()-1.5, blocked)
        if caption:
            glyph_x = label_rect.right()+gap+2. if reversed_axis else label_rect.left()-gap-2.
        elif slots:
            lo, hi = max(slots, key=lambda interval: interval[1]-interval[0])
            glyph_x = (lo+hi)/2
        else:
            return
        if any(lo <= glyph_x-gap and glyph_x+gap <= hi for lo, hi in slots):
            self._paint_clip_glyph(painter, kind, QPointF(glyph_x, visible.center().y()), ink, glyph_width)

    def _overview_x(self, value, start, length):
        """Map a global value onto the full-axis overview, honouring upsideDown."""
        option, _, _, _ = self._geometry()
        span = max(1., self.maximum()-self.minimum())
        fraction = max(0., min(1., (value-self.minimum())/span))
        if option.upsideDown:
            fraction = 1-fraction
        return start+fraction*length

    def _overview_window(self, start, length):
        """Pixel (left, right) of the visible viewport inside the overview strip."""
        a = self._overview_x(self._view_start, start, length)
        b = self._overview_x(self._view_end, start, length)
        left, right = min(a, b), max(a, b)
        minimum = min(6., length)
        if right-left < minimum:
            centre = (left+right)/2
            left = max(start, min(centre-minimum/2, start+length-minimum))
            right = left+minimum
        return max(start, left), min(start+length, right)
