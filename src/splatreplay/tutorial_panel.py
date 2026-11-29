"""Continuous setup walkthroughs with discreet navigation between key moments."""
from __future__ import annotations

from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QTimer, QVariantAnimation, Qt
from PySide6.QtWidgets import QApplication, QLabel, QSizePolicy, QVBoxLayout, QWidget

from .tutorial_carousel_controls import CarouselArrow, CarouselDots
from .tutorial_vector import VectorTutorialCanvas
from .ui_surfaces import CARD_PADDING, surface_tokens
from .ui_theme import CARD_RADIUS, CONTROL_GAP, theme_colors, watch_theme


class SetupTutorialPanel(QWidget):
    """A single film per workflow; dots seek to moments without splitting it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._step = 0
        self._index = 0
        self._hovered = False
        self._pending_index = None
        self.setObjectName("setupTutorialCarousel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAccessibleName("配置流程连续动画")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*CARD_PADDING)
        layout.setSpacing(CONTROL_GAP)
        self.frame = VectorTutorialCanvas(self)
        self.frame.setMinimumWidth(1)
        self.frame.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.frame.setFixedHeight(260)
        self.frame.set_slideshow_mode(True)
        layout.addWidget(self.frame)
        self.instruction = QLabel()
        self.instruction.setTextFormat(Qt.TextFormat.PlainText)
        self.instruction.setWordWrap(True)
        self.instruction.setMinimumWidth(0)
        self.instruction.setContentsMargins(4, 2, 4, 2)
        layout.addWidget(self.instruction)
        self.dots = CarouselDots()
        layout.addWidget(self.dots)
        self.previous_button = CarouselArrow(-1, self)
        self.next_button = CarouselArrow(1, self)
        self.previous_button.clicked.connect(lambda: self.advance(-1))
        self.next_button.clicked.connect(lambda: self.advance(1))
        self.dots.activated.connect(self.select_slide)
        self.previous_button.hide()
        self.next_button.hide()
        self._fade = QVariantAnimation(self)
        self._fade.setDuration(230)
        self._fade.setStartValue(0.)
        self._fade.setEndValue(1.)
        self._fade.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._fade.valueChanged.connect(self._fade_changed)
        self._fade.finished.connect(self._fade_finished)
        self.frame.sequence_finished.connect(self._animation_finished)
        self.frame.changed.connect(self._sync_caption)
        # Only this lightweight check runs when the widget is clipped by its
        # scroll area. The animation clock itself stops until it is visible.
        self._visibility_watch = QTimer(self)
        self._visibility_watch.setInterval(200)
        self._visibility_watch.timeout.connect(self._sync_autoplay)
        QApplication.instance().focusChanged.connect(self._focus_changed)
        self.set_step(0)
        self._theme_binding = watch_theme(self, self._apply_theme)

    def _apply_theme(self):
        colors = theme_colors()
        tokens = surface_tokens(colors)
        self.setStyleSheet(
            f"#setupTutorialCarousel {{ background:{colors['surface']};"
            f" border:1px solid {tokens['card_border']}; border-radius:{CARD_RADIUS}px; }}"
        )
        self.instruction.setStyleSheet(
            f"color:{colors['text']}; font-size:14px; padding:0; border:0; background:transparent;"
        )
        self.frame.update()
        self.dots.update()
        self.previous_button.update()
        self.next_button.update()

    @property
    def current_slide(self):
        return self._index

    @property
    def has_content(self):
        return self.frame.action_count > 0

    def set_step(self, index):
        self._stop_transition()
        self._step = index
        self.frame.set_running(False)
        self.frame.set_step(index)
        self.dots.set_count(self.frame.action_count)
        self.dots.setVisible(self.frame.action_count > 1)
        self._apply_slide(0)
        self._sync_autoplay()

    def _apply_slide(self, index):
        self._index = int(index) % max(1, self.frame.action_count)
        self.frame.play_sequence(self._index)
        self._sync_caption()

    def _sync_caption(self):
        self._index = self.frame.current_action
        self.instruction.setText(self.frame.instruction)
        self.dots.set_current(self._index)
        self.setAccessibleDescription(self.frame.instruction)

    def select_slide(self, index):
        if not self.has_content:
            return
        index = int(index) % self.frame.action_count
        self._stop_transition()
        if index == self._index:
            self._apply_slide(index)
            self._sync_autoplay()
            return
        self.frame.set_running(False)
        if not self.isVisible():
            self._apply_slide(index)
        else:
            self._pending_index = index
            self._fade.start()
        self._sync_autoplay()

    def advance(self, direction):
        index = self._pending_index if self._pending_index is not None else self._index
        self.select_slide(index+direction)

    def _animation_finished(self):
        if not self.isVisible() or self.visibleRegion().isEmpty() or self.window().isMinimized():
            return
        # The workflow, not each click, is the unit of playback. The only
        # automatic fade is the end-to-start loop of the whole film.
        self.select_slide(0)

    def _fade_changed(self, value):
        if value >= .45 and self._pending_index is not None:
            index, self._pending_index = self._pending_index, None
            self._apply_slide(index)
        opacity = 1-value/.45 if value < .45 else (value-.45)/.55
        self.frame.set_slide_opacity(opacity)

    def _fade_finished(self):
        self.frame.set_slide_opacity(1.)
        self._sync_autoplay()

    def _stop_transition(self):
        self._fade.stop()
        self._pending_index = None
        self.frame.set_slide_opacity(1.)

    def _has_focus_inside(self):
        focused = QApplication.focusWidget()
        return focused is self or focused is not None and self.isAncestorOf(focused)

    def _sync_autoplay(self):
        if self.isVisible():
            if not self._visibility_watch.isActive():
                self._visibility_watch.start()
        else:
            self._visibility_watch.stop()
        visible = (self.isVisible() and not self.visibleRegion().isEmpty()
                   and not self.window().isMinimized())
        animating = visible and self.has_content and self._fade.state() != QAbstractAnimation.State.Running
        if animating and self.frame.sequence_complete:
            self._apply_slide(0)
        self.frame.set_running(animating)
        self._show_arrows()

    def _show_arrows(self):
        visible = self.isVisible() and self.frame.action_count > 1 and (self._hovered or self._has_focus_inside())
        self.previous_button.setVisible(visible)
        self.next_button.setVisible(visible)
        if visible:
            self.previous_button.raise_()
            self.next_button.raise_()

    def _focus_changed(self, _old, _new):
        self._sync_autoplay()

    def enterEvent(self, event):
        self._hovered = True
        self._sync_autoplay()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._sync_autoplay()
        super().leaveEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        y = self.frame.y()+self.frame.height()//2-20
        self.previous_button.setGeometry(18, y, 40, 40)
        self.next_button.setGeometry(self.width()-58, y, 40, 40)

    def hideEvent(self, event):
        self._visibility_watch.stop()
        self.frame.set_running(False)
        self._stop_transition()
        self._hovered = False
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_autoplay()
