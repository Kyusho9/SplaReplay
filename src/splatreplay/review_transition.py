from __future__ import annotations

import math
from time import monotonic
from typing import Callable

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import QColor, QHideEvent, QImage, QPainter, QPainterPath, QPaintEvent, QPixmap
from PySide6.QtWidgets import QWidget

try:
    from PySide6.QtMultimediaWidgets import QVideoWidget
except ImportError:  # pragma: no cover
    QVideoWidget = None  # type: ignore[assignment]

try:
    from PySide6.QtWebEngineWidgets import QWebEngineView
except ImportError:  # pragma: no cover
    QWebEngineView = None  # type: ignore[assignment]

try:
    from .room_chrome import _prefers_reduced_motion
except ImportError:  # pragma: no cover
    def _prefers_reduced_motion() -> bool:
        return False


def _lerp_rect(a: QRectF, b: QRectF, t: float) -> QRectF:
    return QRectF(
        a.x() + (b.x() - a.x()) * t,
        a.y() + (b.y() - a.y()) * t,
        a.width() + (b.width() - a.width()) * t,
        a.height() + (b.height() - a.height()) * t,
    )


def _fit_rect(bounds: QRectF, src_w: float, src_h: float, mode: Qt.AspectRatioMode) -> QRectF:
    if (
        mode == Qt.AspectRatioMode.IgnoreAspectRatio
        or src_w <= 0.0
        or src_h <= 0.0
        or bounds.width() <= 0.0
        or bounds.height() <= 0.0
    ):
        return QRectF(bounds)
    sx = bounds.width() / src_w
    sy = bounds.height() / src_h
    scale = max(sx, sy) if mode == Qt.AspectRatioMode.KeepAspectRatioByExpanding else min(sx, sy)
    w = src_w * scale
    h = src_h * scale
    return QRectF(bounds.x() + (bounds.width() - w) * 0.5, bounds.y() + (bounds.height() - h) * 0.5, w, h)


def _sample_surrounding_color(snapshot: QPixmap, rect: QRectF, fallback: QColor) -> QColor:
    sw, sh = snapshot.width(), snapshot.height()
    if sw <= 0 or sh <= 0:
        return fallback
    dpr = max(1.0, float(snapshot.devicePixelRatio()))
    vis = rect.intersected(QRectF(0.0, 0.0, sw / dpr, sh / dpr))
    if vis.isEmpty():
        return fallback

    x0 = max(0, min(sw - 1, round(vis.left() * dpr)))
    x1 = max(x0 + 1, min(sw, round(vis.right() * dpr)))
    y0 = max(0, min(sh - 1, round(vis.top() * dpr)))
    y1 = max(y0 + 1, min(sh, round(vis.bottom() * dpr)))
    pad = max(1, round(4.0 * dpr))

    strips: list[QRect] = []
    if y0 > 0:
        strips.append(QRect(x0, max(0, y0 - pad), x1 - x0, 1))
    if y1 < sh:
        strips.append(QRect(x0, min(sh - 1, y1 + pad - 1), x1 - x0, 1))
    if x0 > 0:
        strips.append(QRect(max(0, x0 - pad), y0, 1, y1 - y0))
    if x1 < sw:
        strips.append(QRect(min(sw - 1, x1 + pad - 1), y0, 1, y1 - y0))

    rs: list[int] = []
    gs: list[int] = []
    bs: list[int] = []
    for strip in strips:
        if strip.width() <= 0 or strip.height() <= 0:
            continue
        img = snapshot.copy(strip).toImage()
        if img.isNull():
            continue
        iw, ih = img.width(), img.height()
        horizontal = iw >= ih
        span = iw if horizontal else ih
        count = min(10, span)
        for i in range(count):
            pos = int((i + 0.5) * span / count)
            c = img.pixelColor(pos, 0) if horizontal else img.pixelColor(0, pos)
            if c.alpha() >= 200:
                rs.append(c.red())
                gs.append(c.green())
                bs.append(c.blue())

    if not rs:
        return fallback
    rs.sort()
    gs.sort()
    bs.sort()
    mid = len(rs) // 2
    r, g, b = rs[mid], gs[mid], bs[mid]
    if r + g + b < 12:
        return fallback
    return QColor(r, g, b)


def _patch_hole(snapshot: QPixmap, rect: QRectF, fallback: QColor) -> None:
    if snapshot.isNull():
        return
    dpr = max(1.0, float(snapshot.devicePixelRatio()))
    vis = rect.intersected(QRectF(0.0, 0.0, snapshot.width() / dpr, snapshot.height() / dpr))
    if vis.isEmpty():
        return
    fill = _sample_surrounding_color(snapshot, vis, fallback)
    painter = QPainter(snapshot)
    painter.fillRect(vis, fill)
    painter.end()


def _crop_region(snapshot: QPixmap, rect: QRectF, fallback: QColor) -> QPixmap:
    sw, sh = snapshot.width(), snapshot.height()
    if snapshot.isNull() or sw <= 0 or sh <= 0:
        return QPixmap()
    dpr = max(1.0, float(snapshot.devicePixelRatio()))
    vis = rect.intersected(QRectF(0.0, 0.0, sw / dpr, sh / dpr))
    if vis.width() < 1.0 or vis.height() < 1.0:
        return QPixmap()

    x0 = max(0, min(sw, round(vis.left() * dpr)))
    y0 = max(0, min(sh, round(vis.top() * dpr)))
    x1 = max(x0, min(sw, round(vis.right() * dpr)))
    y1 = max(y0, min(sh, round(vis.bottom() * dpr)))
    if x1 <= x0 or y1 <= y0:
        return QPixmap()

    crop = snapshot.copy(QRect(x0, y0, x1 - x0, y1 - y0))
    crop.setDevicePixelRatio(dpr)
    if abs(vis.width() - rect.width()) < 1.0 and abs(vis.height() - rect.height()) < 1.0:
        return crop

    pw = max(1, min(sw * 2, round(rect.width() * dpr)))
    ph = max(1, min(sh * 2, round(rect.height() * dpr)))
    padded = QPixmap(pw, ph)
    padded.setDevicePixelRatio(dpr)
    padded.fill(_sample_surrounding_color(snapshot, vis, fallback))
    painter = QPainter(padded)
    painter.drawPixmap(
        QRectF(vis.left() - rect.left(), vis.top() - rect.top(), vis.width(), vis.height()),
        crop,
        QRectF(0.0, 0.0, float(crop.width()), float(crop.height())),
    )
    painter.end()
    return padded


def _rounded_rect_path(rect: QRectF, top_r: float, bottom_r: float) -> QPainterPath:
    path = QPainterPath()
    w, h = rect.width(), rect.height()
    if w <= 0.0 or h <= 0.0:
        return path
    tr = max(0.0, min(top_r, w * 0.5, h * 0.5))
    br = max(0.0, min(bottom_r, w * 0.5, h * 0.5))
    if tr + br > h:
        scale = h / (tr + br)
        tr *= scale
        br *= scale
    if abs(tr - br) < 0.25:
        path.addRoundedRect(rect, tr, tr)
        return path

    x, y = rect.x(), rect.y()
    r, b = x + w, y + h
    path.moveTo(x + tr, y)
    path.lineTo(r - tr, y)
    if tr > 0.0:
        path.arcTo(QRectF(r - 2.0 * tr, y, 2.0 * tr, 2.0 * tr), 90.0, -90.0)
    path.lineTo(r, b - br)
    if br > 0.0:
        path.arcTo(QRectF(r - 2.0 * br, b - 2.0 * br, 2.0 * br, 2.0 * br), 0.0, -90.0)
    path.lineTo(x + br, b)
    if br > 0.0:
        path.arcTo(QRectF(x, b - 2.0 * br, 2.0 * br, 2.0 * br), 270.0, -90.0)
    path.lineTo(x, y + tr)
    if tr > 0.0:
        path.arcTo(QRectF(x, y, 2.0 * tr, 2.0 * tr), 180.0, -90.0)
    path.closeSubpath()
    return path


class ReviewTransition(QWidget):
    _DURATION_MS = 380
    _LEAD_IN_MS = 16
    _SETTLE_HOLD_MS = 48
    _WAIT_TARGET_MAX_MS = 150
    _CARD_TOP_RADIUS = 10.0
    _CARD_BOTTOM_RADIUS = 0.0
    _MONITOR_RADIUS = 6.0

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self._host = host
        self._suppressed_video_surfaces: list[QWidget] = []
        self._active = False
        self._has_valid_source = False
        self._capturing = False
        self._finishing = False
        self._phase = "idle"  # "idle" | "page-wait" | "page" | "armed" | "leading" | "running" | "holding"
        self._reverse = False
        self._dissolve = False
        self._wait_for_target = False
        self._target_ready = True
        self._hold_started_at = 0.0
        self._progress = 0.0
        self._generation = 0
        self._pending_generation = -1

        self._source_rect = QRectF()
        self._target_rect = QRectF()
        self._current_rect = QRectF()
        self._target_resolver: Callable[[], QRectF | QRect] | None = None

        self._old_backdrop = QPixmap()
        self._new_backdrop = QPixmap()
        self._hero_pixmap = QPixmap()
        self._hero_image = QImage()
        self._hero_aspect_mode = Qt.AspectRatioMode.KeepAspectRatio
        self._hero_matte_color = QColor(14, 16, 20)
        self._finished_callback: Callable[[], None] | None = None

        # Symmetric purposeful easing: ~20% at t=0.25, ~58% at t=0.50, ~87% at t=0.75.
        self._move_curve = QEasingCurve(QEasingCurve.Type.BezierSpline)
        self._move_curve.addCubicBezierSegment(QPointF(0.42, 0.0), QPointF(0.40, 1.0), QPointF(1.0, 1.0))
        self._fade_curve = QEasingCurve(QEasingCurve.Type.InOutCubic)

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(self._DURATION_MS)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setEasingCurve(QEasingCurve(QEasingCurve.Type.Linear))
        self._anim.valueChanged.connect(self._on_anim_value)
        self._anim.finished.connect(self._on_anim_finished)

        self._lead_timer = QTimer(self)
        self._lead_timer.setSingleShot(True)
        self._lead_timer.timeout.connect(self._on_lead_timeout)

        self._finish_timer = QTimer(self)
        self._finish_timer.setSingleShot(True)
        self._finish_timer.timeout.connect(self._on_finish_timeout)

        self.setObjectName("reviewTransitionOverlay")
        self.setAccessibleName("回放资料库与对战分析室之间的画面切换")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        if host is not None:
            self.setGeometry(host.rect())
            host.installEventFilter(self)
        self.hide()

    @property
    def active(self) -> bool:
        return self._active

    @property
    def crossfading_page(self) -> bool:
        return self._phase in ("page-wait", "page")

    @property
    def current_rect(self) -> QRect:
        return self._current_rect.toRect() if self._current_rect.isValid() else QRect()

    @property
    def progress(self) -> float:
        return self._progress

    @property
    def source_rect(self) -> QRect:
        return self._source_rect.toRect() if self._source_rect.isValid() else QRect()

    @property
    def target_rect(self) -> QRect:
        return self._target_rect.toRect() if self._target_rect.isValid() else QRect()

    @property
    def reverse(self) -> bool:
        return self._reverse

    def crossfade_to(self, switch: Callable[[], None], *, wait_for_page: Callable[[], bool] | None = None) -> None:
        """Dissolve the outgoing workspace over its destination, including native video."""
        # A second tab click can arrive mid-dissolve. Continue from the visible blend.
        outgoing = self.grab() if self.crossfading_page and self.isVisible() else QPixmap()
        self.cancel()
        if _prefers_reduced_motion() or not self._host.isVisible():
            switch()
            return
        if outgoing.isNull():
            outgoing = self._capture_host()[0]
        switch()
        if outgoing.isNull() or not self._host.isVisible():
            return
        self.setGeometry(self._host.rect())
        self._old_backdrop = outgoing
        self._phase = "page-wait"
        self._active = True
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        if wait_for_page is not None and wait_for_page():
            self.raise_()
            self.show()
            # A cold or unavailable archive still gets to show its native loading/empty state.
            self._lead_timer.start(1500)
        else:
            self.reveal_page()

    def reveal_page(self) -> None:
        if self._phase != "page-wait":
            return
        self._lead_timer.stop()
        self._new_backdrop = self._capture_host()[0]
        if self._new_backdrop.isNull():
            self.cancel()
            return
        self._phase = "page"
        if QVideoWidget is not None:
            for video in self._host.findChildren(QVideoWidget):
                if video.isVisibleTo(self._host):
                    self.cover_video_surface(video)
        self.raise_()
        self.show()
        self._anim.setDuration(180)
        self._anim.start()

    def begin(self, source: QRect | QRectF, frame: QImage | QPixmap | None = None) -> None:
        self.cancel()
        if self._host is None or _prefers_reduced_motion():
            return
        self.setGeometry(self._host.rect())
        source_rect = QRectF(source)
        if not source_rect.isValid() or source_rect.width() <= 0.5 or source_rect.height() <= 0.5:
            return

        supplied = self._store_hero(frame)
        snapshot, v_img, v_mode, v_bg = self._capture_host(None if supplied else source_rect)
        if not supplied:
            self._apply_captured_hero(snapshot, source_rect, v_img, v_mode, v_bg)
        elif v_bg.isValid() and v_bg.alpha() > 0:
            self._hero_matte_color = v_bg
        if not snapshot.isNull():
            if not v_img.isNull():
                painter = QPainter(snapshot)
                painter.fillRect(source_rect, self._hero_matte_color)
                painter.end()
            else:
                _patch_hole(snapshot, source_rect, self._fallback_surface_color())

        self._old_backdrop = snapshot
        self._new_backdrop = QPixmap()
        self._source_rect = source_rect
        self._target_rect = QRectF(source_rect)
        self._current_rect = QRectF(source_rect)
        self._progress = 0.0
        self._reverse = False
        self._dissolve = False
        self._has_valid_source = True
        self._active = True
        self._phase = "armed"
        self.raise_()
        self.show()
        self.update()

    def cover_video_surface(self, video: QWidget) -> None:
        """Keep the OS video plane behind the travelling picture without pausing its sink."""
        if not self._active:
            return
        for child in video.findChildren(QWidget):
            # QVideoWidget embeds a native QWindow. On macOS it can paint above
            # raised QWidget siblings even when a QWidget grab shows the correct scene.
            if child.inherits("QWindowContainer") and not child.isHidden():
                self._suppressed_video_surfaces.append(child)
                child.hide()

    def move_to(
        self,
        target: QRect | QRectF,
        finished: Callable[[], None] | None = None,
        *,
        reverse: bool = False,
        dissolve: bool = False,
        wait_for_target: bool = False,
        target_resolver: Callable[[], QRectF | QRect] | None = None,
    ) -> None:
        cb = finished if callable(finished) else None
        target_rect = QRectF(target)
        valid_target = target_rect.isValid() and target_rect.width() > 0.5 and target_rect.height() > 0.5

        if not self._active or not self._has_valid_source or not valid_target:
            self.cancel()
            if valid_target:
                self._current_rect = target_rect
            self._finished_callback = cb
            self._queue_finish(0)
            return

        if self._phase in ("leading", "running", "holding"):
            self._lead_timer.stop()
            self._anim.stop()
            self._finish_timer.stop()
            if self._current_rect.isValid():
                self._source_rect = QRectF(self._current_rect)

        self._generation += 1
        self._pending_generation = self._generation
        self._reverse = bool(reverse)
        self._dissolve = bool(dissolve)
        self._wait_for_target = bool(wait_for_target)
        self._target_ready = not self._wait_for_target
        self._target_resolver = target_resolver if callable(target_resolver) else None
        self._target_rect = target_rect

        if _prefers_reduced_motion():
            self._progress = 1.0
            self._current_rect = QRectF(target_rect)
            self._teardown_visuals()
            self._finished_callback = cb
            self._queue_finish(0)
            return

        self.setGeometry(self._host.rect())
        need_hero = not self._has_hero()
        new_snap, v_img, v_mode, v_bg = self._capture_host(target_rect if need_hero else None)
        if need_hero:
            self._apply_captured_hero(new_snap, target_rect, v_img, v_mode, v_bg)
        if not new_snap.isNull() and not self._dissolve:
            if not self._reverse:
                # Forward target is the dark video monitor bay; avoid flashing white panel border behind it.
                painter = QPainter(new_snap)
                painter.fillRect(target_rect, self._hero_matte_color)
                painter.end()
            else:
                _patch_hole(new_snap, target_rect, self._fallback_surface_color())

        self._new_backdrop = new_snap
        self._finished_callback = cb
        self._progress = 0.0
        self._current_rect = QRectF(self._source_rect)
        self._phase = "leading"
        self.raise_()
        self.show()
        self.update()
        # Commit frame t=0 before starting QVariantAnimation clock so grab/layout never skips early frames.
        self._lead_timer.start(self._LEAD_IN_MS)

    def mark_target_ready(self) -> None:
        if not self._active:
            return
        self._target_ready = True
        if self._phase == "holding" and self._pending_generation == self._generation:
            elapsed_ms = round((monotonic() - self._hold_started_at) * 1000.0)
            remaining = max(0, self._SETTLE_HOLD_MS - elapsed_ms)
            self._finish_timer.start(remaining)

    def set_frame(self, frame: QImage | QPixmap) -> None:
        if not self._active:
            return
        if self._store_hero(frame) and not self.isHidden():
            self.update(self._dirty_hero_rect())

    def cancel(self) -> None:
        self._generation += 1
        self._pending_generation = -1
        self._lead_timer.stop()
        self._finish_timer.stop()
        self._finished_callback = None
        self._target_resolver = None
        self._wait_for_target = False
        self._target_ready = True
        self._progress = 0.0
        self._current_rect = QRectF()
        self._teardown_visuals()

    def _on_lead_timeout(self) -> None:
        if self._phase == "page-wait":
            self.reveal_page()
            return
        if self._phase != "leading" or self._pending_generation != self._generation or not self._active:
            return
        self._phase = "running"
        self._anim.setDuration(self._DURATION_MS)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def _store_hero(self, frame: QImage | QPixmap | None) -> bool:
        if isinstance(frame, QImage) and not frame.isNull() and frame.width() > 0 and frame.height() > 0:
            self._hero_image = frame
            self._hero_pixmap = QPixmap()
            return True
        if isinstance(frame, QPixmap) and not frame.isNull() and frame.width() > 0 and frame.height() > 0:
            self._hero_pixmap = frame
            self._hero_image = QImage()
            return True
        return False

    def _has_hero(self) -> bool:
        return not self._hero_image.isNull() or not self._hero_pixmap.isNull()

    def _apply_captured_hero(
        self,
        snapshot: QPixmap,
        rect: QRectF,
        v_img: QImage,
        v_mode: Qt.AspectRatioMode,
        v_bg: QColor,
    ) -> None:
        if not v_img.isNull():
            self._hero_image = v_img
            self._hero_pixmap = QPixmap()
            self._hero_aspect_mode = v_mode
            if v_bg.isValid() and v_bg.alpha() > 0:
                self._hero_matte_color = v_bg
        elif not snapshot.isNull():
            self._hero_pixmap = _crop_region(snapshot, rect, self._fallback_surface_color())
            self._hero_image = QImage()
            self._hero_aspect_mode = Qt.AspectRatioMode.KeepAspectRatio

    def _fallback_surface_color(self) -> QColor:
        bg = self._host.palette().color(self._host.backgroundRole()) if self._host is not None else QColor()
        if not bg.isValid() or bg.alpha() == 0 or (bg.red() + bg.green() + bg.blue() < 12):
            return QColor(24, 26, 31)
        return bg

    def _dirty_hero_rect(self) -> QRect:
        if not self._current_rect.isValid():
            return self.rect()
        return self._current_rect.adjusted(-16.0, -16.0, 16.0, 16.0).toAlignedRect().intersected(self.rect())

    def _capture_host(
        self, match_video_for: QRectF | None = None
    ) -> tuple[QPixmap, QImage, Qt.AspectRatioMode, QColor]:
        empty = (QPixmap(), QImage(), Qt.AspectRatioMode.KeepAspectRatio, QColor())
        if self._capturing or self._host is None:
            return empty
        if self._host.width() <= 0 or self._host.height() <= 0:
            return empty

        self._capturing = True
        was_shown = not self.isHidden()
        try:
            if was_shown:
                self.hide()
            snapshot = self._host.grab()
            if snapshot.isNull():
                return empty
            v_img, v_mode, v_bg = self._patch_native_surfaces(snapshot, match_video_for)
            return snapshot, v_img, v_mode, v_bg
        finally:
            if was_shown:
                self.setGeometry(self._host.rect())
                self.show()
                self.raise_()
            self._capturing = False

    def _patch_native_surfaces(
        self,
        snapshot: QPixmap,
        match_video_for: QRectF | None,
    ) -> tuple[QImage, Qt.AspectRatioMode, QColor]:
        host = self._host
        host_bounds = QRect(0, 0, host.width(), host.height())
        matched_img = QImage()
        matched_mode = Qt.AspectRatioMode.KeepAspectRatio
        matched_bg = QColor()
        match_area = (
            match_video_for.width() * match_video_for.height()
            if match_video_for is not None and match_video_for.isValid()
            else 0.0
        )

        painter: QPainter | None = None
        try:
            # Searching native widget types avoids wrapping Chromium's internal objects.
            surfaces = []
            if QWebEngineView is not None:
                surfaces.extend(host.findChildren(QWebEngineView))
            if QVideoWidget is not None:
                surfaces.extend(host.findChildren(QVideoWidget))
            for child in surfaces:
                is_video = QVideoWidget is not None and isinstance(child, QVideoWidget)
                full_rect, clip = self._visible_child_rects(child, host_bounds)
                if clip.isEmpty():
                    continue
                if is_video:
                    img, mode = self._extract_video_frame(child)
                    if img.isNull():
                        continue
                    bg = child.palette().color(child.backgroundRole())
                    if not bg.isValid() or bg.alpha() == 0:
                        bg = QColor(14, 16, 20)
                    if painter is None:
                        painter = QPainter(snapshot)
                        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                    painter.save()
                    painter.setClipRect(clip)
                    if mode == Qt.AspectRatioMode.KeepAspectRatio:
                        painter.fillRect(full_rect, bg)
                    draw_rect = _fit_rect(QRectF(full_rect), float(img.width()), float(img.height()), mode)
                    painter.drawImage(draw_rect, img, QRectF(0.0, 0.0, float(img.width()), float(img.height())))
                    painter.restore()
                    if match_video_for is not None and match_area > 0.0 and matched_img.isNull():
                        inter = match_video_for.intersected(QRectF(full_rect))
                        inter_area = max(0.0, inter.width()) * max(0.0, inter.height())
                        full_area = float(full_rect.width() * full_rect.height())
                        if full_area > 0.0 and inter_area >= 0.70 * min(match_area, full_area):
                            matched_img, matched_mode, matched_bg = img, mode, bg
                else:
                    try:
                        web_pm = child.grab()
                    except RuntimeError:
                        continue
                    if web_pm.isNull() or web_pm.width() <= 0 or web_pm.height() <= 0:
                        continue
                    if painter is None:
                        painter = QPainter(snapshot)
                        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                    painter.save()
                    painter.setClipRect(clip)
                    painter.drawPixmap(
                        QRectF(full_rect),
                        web_pm,
                        QRectF(0.0, 0.0, float(web_pm.width()), float(web_pm.height())),
                    )
                    painter.restore()
        finally:
            if painter is not None:
                painter.end()
        return matched_img, matched_mode, matched_bg

    def _visible_child_rects(self, child: QWidget, host_bounds: QRect) -> tuple[QRect, QRect]:
        host = self._host
        if child.width() <= 0 or child.height() <= 0:
            return QRect(), QRect()
        if host.isVisible():
            if not child.isVisible():
                return QRect(), QRect()
        elif not child.isVisibleTo(host):
            return QRect(), QRect()

        clip = QRect(host_bounds)
        w: QWidget | None = child
        while w is not None and w is not host:
            if w.isHidden() or w.isWindow():
                return QRect(), QRect()
            clip = clip.intersected(QRect(w.mapTo(host, QPoint(0, 0)), w.size()))
            if clip.isEmpty():
                return QRect(), QRect()
            w = w.parentWidget()
        if w is not host:
            return QRect(), QRect()
        return QRect(child.mapTo(host, QPoint(0, 0)), child.size()), clip

    @staticmethod
    def _extract_video_frame(child: QWidget) -> tuple[QImage, Qt.AspectRatioMode]:
        try:
            sink_fn = getattr(child, "videoSink", None)
            sink = sink_fn() if callable(sink_fn) else None
            frame = sink.videoFrame() if sink is not None else None
            if frame is None or not frame.isValid():
                return QImage(), Qt.AspectRatioMode.KeepAspectRatio
            img = frame.toImage()
            if img.isNull() or img.width() <= 0 or img.height() <= 0:
                return QImage(), Qt.AspectRatioMode.KeepAspectRatio
            mode_fn = getattr(child, "aspectRatioMode", None)
            mode = mode_fn() if callable(mode_fn) else Qt.AspectRatioMode.KeepAspectRatio
            return img, mode
        except RuntimeError:
            return QImage(), Qt.AspectRatioMode.KeepAspectRatio

    def _on_anim_value(self, value: object) -> None:
        if self._phase not in ("running", "page"):
            return
        raw_t = max(0.0, min(1.0, float(value)))  # type: ignore[arg-type]
        self._progress = raw_t
        if self._phase == "running":
            self._current_rect = _lerp_rect(
                self._source_rect, self._target_rect, self._move_curve.valueForProgress(raw_t)
            )
        self.update()

    def _on_anim_finished(self) -> None:
        if self._phase == "page":
            self._teardown_visuals()
            return
        if self._phase != "running":
            return
        self._phase = "holding"
        self._progress = 1.0
        self._current_rect = QRectF(self._target_rect)
        self._hold_started_at = monotonic()
        self.update()
        hold_ms = self._SETTLE_HOLD_MS if self._target_ready else self._WAIT_TARGET_MAX_MS
        self._queue_finish(hold_ms)

    def _queue_finish(self, delay_ms: int = 0) -> None:
        self._generation += 1
        self._pending_generation = self._generation
        self._finish_timer.stop()
        self._finish_timer.start(max(0, int(delay_ms)))

    def _on_finish_timeout(self) -> None:
        if self._pending_generation != self._generation:
            return
        self._pending_generation = -1
        cb = self._finished_callback
        self._finished_callback = None
        self._teardown_visuals()
        if cb is not None:
            cb()

    def _teardown_visuals(self) -> None:
        self._phase = "idle"
        self._active = False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        for surface in self._suppressed_video_surfaces:
            surface.show()
        self._suppressed_video_surfaces.clear()
        self._has_valid_source = False
        self._lead_timer.stop()
        self._anim.stop()
        self._target_resolver = None
        self._old_backdrop = QPixmap()
        self._new_backdrop = QPixmap()
        self._hero_pixmap = QPixmap()
        self._hero_image = QImage()
        self._hero_aspect_mode = Qt.AspectRatioMode.KeepAspectRatio
        self._hero_matte_color = QColor(14, 16, 20)
        if not self.isHidden():
            self._finishing = True
            try:
                self.hide()
            finally:
                self._finishing = False

    def paintEvent(self, event: QPaintEvent) -> None:
        if self._capturing or not self._active:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        raw_t = max(0.0, min(1.0, self._progress))
        if self._phase in ("armed", "leading") or self._new_backdrop.isNull():
            fade_t = 0.0
        else:
            # Symmetric crossfade across the middle 80% of flight (10% outgoing hold, 10% incoming settle).
            fade_t = self._fade_curve.valueForProgress(max(0.0, min(1.0, (raw_t - 0.10) / 0.80)))

        has_old = not self._old_backdrop.isNull()
        has_new = not self._new_backdrop.isNull()
        if not has_old and not has_new:
            painter.fillRect(self.rect(), self._fallback_surface_color())
        elif has_old and (not has_new or fade_t <= 0.0):
            self._draw_backdrop(painter, self._old_backdrop)
        elif has_new and (not has_old or fade_t >= 1.0):
            self._draw_backdrop(painter, self._new_backdrop)
        else:
            self._draw_backdrop(painter, self._old_backdrop)
            painter.save()
            painter.setOpacity(fade_t)
            self._draw_backdrop(painter, self._new_backdrop)
            painter.restore()

        rect = self._current_rect
        if rect.isValid() and rect.width() > 0.5 and rect.height() > 0.5:
            painter.save()
            if self._dissolve:
                fade = min(1.0, max(0.0, (raw_t - 0.65) / 0.35))
                painter.setOpacity(1.0 - fade * fade * (3.0 - 2.0 * fade))
            self._paint_hero(painter, rect, raw_t)
            painter.restore()
        painter.end()

    def _draw_backdrop(self, painter: QPainter, image: QPixmap) -> None:
        if image.deviceIndependentSize().toSize() == self.size():
            painter.drawPixmap(QPointF(0.0, 0.0), image)
        else:
            painter.drawPixmap(QRectF(self.rect()), image, QRectF(image.rect()))

    def _paint_hero(self, painter: QPainter, rect: QRectF, raw_t: float) -> None:
        move_t = self._move_curve.valueForProgress(raw_t)
        top_start = self._MONITOR_RADIUS if self._reverse else self._CARD_TOP_RADIUS
        bot_start = self._MONITOR_RADIUS if self._reverse else self._CARD_BOTTOM_RADIUS
        if self._dissolve:
            top_end = bot_end = 4.0
        elif self._reverse:
            top_end, bot_end = self._CARD_TOP_RADIUS, self._CARD_BOTTOM_RADIUS
        else:
            top_end = bot_end = self._MONITOR_RADIUS
        top_r = top_start + (top_end - top_start) * move_t
        bot_r = bot_start + (bot_end - bot_start) * move_t
        lift = math.sin(math.pi * raw_t) if self._phase == "running" else 0.0

        if lift > 0.01:
            painter.save()
            painter.setPen(Qt.PenStyle.NoPen)
            for spread, y_off, alpha in ((10.0, 4.0, 14), (4.0, 1.5, 22)):
                sh_path = _rounded_rect_path(
                    rect.adjusted(-spread, -spread + y_off, spread, spread + y_off),
                    top_r + spread * 0.5,
                    bot_r + spread * 0.5,
                )
                painter.fillPath(sh_path, QColor(0, 0, 0, round(alpha * lift)))
            painter.restore()

        clip_path = _rounded_rect_path(rect, top_r, bot_r)
        painter.save()
        painter.setClipPath(clip_path)
        if not self._hero_image.isNull():
            self._draw_media(painter, rect, self._hero_image)
        elif not self._hero_pixmap.isNull():
            self._draw_media(painter, rect, self._hero_pixmap)
        else:
            alpha = round(235 * (1.0 - max(0.0, (raw_t - 0.65) / 0.35)))
            if alpha > 0:
                tint = QColor(self._fallback_surface_color())
                tint.setAlpha(alpha)
                painter.fillRect(rect, tint)
        painter.restore()

        if lift > 0.01:
            painter.save()
            luma = self._fallback_surface_color().lightness()
            edge = QColor(255, 255, 255, round(24 * lift)) if luma < 128 else QColor(0, 0, 0, round(18 * lift))
            painter.setPen(edge)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(clip_path)
            painter.restore()

    def _draw_media(self, painter: QPainter, rect: QRectF, media: QImage | QPixmap) -> None:
        mw, mh = float(media.width()), float(media.height())
        if mw <= 0.0 or mh <= 0.0:
            return
        media_ar = mw / mh
        rect_ar = rect.width() / rect.height()
        if abs(media_ar - rect_ar) / max(media_ar, rect_ar) <= 0.04:
            draw_rect = rect
        else:
            draw_rect = _fit_rect(rect, mw, mh, self._hero_aspect_mode)
            if self._hero_aspect_mode == Qt.AspectRatioMode.KeepAspectRatio:
                painter.fillRect(rect, self._hero_matte_color)
        src = QRectF(0.0, 0.0, mw, mh)
        if isinstance(media, QImage):
            painter.drawImage(draw_rect, media, src)
        else:
            painter.drawPixmap(draw_rect, media, src)

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        if getattr(self, "_active", False) and not self._capturing and not self._finishing:
            self.cancel()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        # The native host can still dispatch a final hide while PySide releases its wrapper.
        if getattr(self, "_active", False) and watched is self._host and not self._capturing:
            if event.type() == QEvent.Type.Resize:
                if self.crossfading_page:
                    self.cancel()
                    return False
                self.setGeometry(self._host.rect())
                if self._phase in ("leading", "running", "holding"):
                    if self._target_resolver is not None:
                        rebased = QRectF(self._target_resolver())
                        if rebased.isValid() and rebased.width() > 0.5 and rebased.height() > 0.5:
                            self._target_rect = rebased
                    else:
                        self._target_rect = self._target_rect.intersected(QRectF(self.rect()))
                    if self._phase == "holding":
                        self._current_rect = QRectF(self._target_rect)
                self.update()
            elif event.type() == QEvent.Type.Hide:
                self.cancel()
        return super().eventFilter(watched, event)

    def event(self, event: QEvent) -> bool:
        if getattr(self, "_active", False) and event.type() in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
            QEvent.Type.MouseButtonDblClick,
            QEvent.Type.MouseMove,
            QEvent.Type.Wheel,
        ):
            event.accept()
            return True
        return super().event(event)
