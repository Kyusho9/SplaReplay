"""Compact, local-only audience preview for appearance settings (no OBS/disk-write/audio I/O)."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import json
from pathlib import Path
import random
import threading
import time

from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from .native_scene_assets import FRAMES, POINTS, SCENE_EDGE_FRAMES, SCENE_FPS
from .native_transition_assets import movie_samples, theme_directory
from .replay_badge import replay_badge_bounds
from .ui_surfaces import INNER_CARD_PADDING, repolish, surface_tokens
from .ui_theme import CONTROL_GAP, CONTROL_RADIUS, theme_colors, watch_theme
from .visual_themes import DEFAULT_THEME, THEMES, choose_theme


_ASSETS_DIR = Path(__file__).parent / "assets"
_BADGE_LAYER_PATH = _ASSETS_DIR / "native_ink" / "badge.png"

# Shared OBS native intro stinger timing and frame structure (55 frames @ 30fps, cut at 1000ms).
INTRO_FPS = int(SCENE_FPS)
INTRO_FRAMES = int(FRAMES["intro"])
INTRO_EDGE_FRAMES = int(SCENE_EDGE_FRAMES)
INTRO_TRANSITION_POINT_MS = float(POINTS["intro"])
INTRO_DURATION_MS = INTRO_FRAMES * 1000.0 / INTRO_FPS

_SLOT_COUNT = INTRO_EDGE_FRAMES * 2 + 1
_TRANSPARENT_SLOTS = frozenset((0, INTRO_EDGE_FRAMES * 2))
_PREVIEW_FRAME_SIZE = QSize(480, 270)
_MAX_CACHED_THEMES = 3


def intro_sample_slot(frame_index: int) -> int:
    """Map an intro frame index [0, INTRO_FRAMES) to its unique sample slot [0, 2*edge]."""
    clamped = max(0, min(INTRO_FRAMES - 1, int(frame_index)))
    if clamped < INTRO_EDGE_FRAMES:
        return clamped
    exit_start = INTRO_FRAMES - INTRO_EDGE_FRAMES
    if clamped < exit_start:
        return INTRO_EDGE_FRAMES
    return INTRO_EDGE_FRAMES + 1 + (clamped - exit_start)


def intro_state_for_elapsed(elapsed_ms: float) -> tuple[int, bool]:
    """Return (frame_index, is_replay_scene) for monotonic elapsed time in ms."""
    ms = max(0.0, float(elapsed_ms))
    frame_index = min(INTRO_FRAMES - 1, int(ms * INTRO_FPS / 1000.0))
    return frame_index, ms >= INTRO_TRANSITION_POINT_MS


def _load_pixmap(path: Path) -> QPixmap | None:
    if not path.is_file():
        return None
    pixmap = QPixmap(str(path))
    return None if pixmap.isNull() else pixmap


def _decode_png_qimage(data: bytes, target_size: QSize | None = None) -> QImage | None:
    image = QImage()
    if not image.loadFromData(data, "PNG") or image.isNull():
        return None
    if target_size is not None and image.size() != target_size:
        image = image.scaled(
            target_size,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    return image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


def _find_preview_caption(theme_dir: Path) -> Path | None:
    manifest_path = theme_dir / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    captions = manifest.get("captions")
    if not isinstance(captions, dict) or not captions:
        return None
    ordered = []
    if "本局精选" in captions:
        ordered.append(captions["本局精选"])
    ordered.extend(entry for key, entry in captions.items() if key != "本局精选")
    for entry in ordered:
        if not isinstance(entry, dict):
            continue
        name = entry.get("file")
        if not isinstance(name, str) or not name:
            continue
        candidate = theme_dir / name
        if candidate.parent == theme_dir and candidate.is_file():
            return candidate
    return None


def _compose_plateau(image: QImage | None, caption_path: Path | None) -> QImage | None:
    if image is None or image.isNull():
        return None
    base = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    if caption_path is not None:
        caption = QImage(str(caption_path))
        if not caption.isNull():
            painter = QPainter(base)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            painter.drawImage(base.rect(), caption)
            painter.end()
    if base.size() != _PREVIEW_FRAME_SIZE:
        base = base.scaled(
            _PREVIEW_FRAME_SIZE,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    return base.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


@dataclass(frozen=True)
class _ThemeImages:
    """Thread-safe decoded RGBA QImage frames (slots 0..2*edge) and theme badge."""
    frames: tuple[QImage | None, ...]
    badge: QImage | None


def _load_theme_images(theme_id: str) -> _ThemeImages:
    """Decode only entry(1..5), plateau(6)+caption, exit(-6..-2), and badge off the GUI thread."""
    try:
        theme_dir = theme_directory(theme_id)
    except ValueError:
        theme_dir = theme_directory(DEFAULT_THEME)

    slots: list[QImage | None] = [None] * _SLOT_COUNT
    caption_path = _find_preview_caption(theme_dir)
    intro_path = theme_dir / "intro.mov"
    if intro_path.is_file():
        try:
            vide = movie_samples(intro_path, tracks={"vide"}).get("vide") or []
        except (OSError, ValueError, KeyError, StopIteration):
            vide = []
        if len(vide) >= _SLOT_COUNT:
            for slot in range(1, INTRO_EDGE_FRAMES):
                slots[slot] = _decode_png_qimage(vide[slot], _PREVIEW_FRAME_SIZE)
            slots[INTRO_EDGE_FRAMES] = _compose_plateau(_decode_png_qimage(vide[INTRO_EDGE_FRAMES]), caption_path)
            tail = vide[-INTRO_EDGE_FRAMES:]
            for idx in range(INTRO_EDGE_FRAMES - 1):
                slots[INTRO_EDGE_FRAMES + 1 + idx] = _decode_png_qimage(tail[idx], _PREVIEW_FRAME_SIZE)

    if slots[INTRO_EDGE_FRAMES] is None:
        opaque_path = theme_dir / "intro-opaque.png"
        if opaque_path.is_file():
            opaque = QImage(str(opaque_path))
            if not opaque.isNull():
                slots[INTRO_EDGE_FRAMES] = _compose_plateau(opaque, caption_path)

    badge_image: QImage | None = None
    badge_path = theme_dir / "badge.png"
    if badge_path.is_file():
        loaded_badge = QImage(str(badge_path))
        if not loaded_badge.isNull():
            badge_image = loaded_badge.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)

    return _ThemeImages(tuple(slots), badge_image)


_CACHE_LOCK = threading.Lock()
_IMAGE_CACHE: OrderedDict[str, _ThemeImages] = OrderedDict()
_ACTIVE_JOBS: set[_ThemeLoadJob] = set()


def _get_cached_images(theme_id: str) -> _ThemeImages | None:
    with _CACHE_LOCK:
        cached = _IMAGE_CACHE.get(theme_id)
        if cached is not None:
            _IMAGE_CACHE.move_to_end(theme_id)
        return cached


def _store_cached_images(theme_id: str, bundle: _ThemeImages) -> None:
    with _CACHE_LOCK:
        _IMAGE_CACHE[theme_id] = bundle
        _IMAGE_CACHE.move_to_end(theme_id)
        while len(_IMAGE_CACHE) > _MAX_CACHED_THEMES:
            _IMAGE_CACHE.popitem(last=False)


class _LoadSignals(QObject):
    loaded = Signal(str, object)


class _ThemeLoadJob(QRunnable):
    def __init__(self, theme_id: str):
        super().__init__()
        self.theme_id = theme_id
        self.signals = _LoadSignals()
        self.setAutoDelete(False)

    def run(self) -> None:
        bundle: _ThemeImages | None = None
        try:
            bundle = _load_theme_images(self.theme_id)
            _store_cached_images(self.theme_id, bundle)
            # Emit strictly outside _CACHE_LOCK; QueuedConnection copies args safely to GUI thread.
            self.signals.loaded.emit(self.theme_id, bundle)
        except Exception:
            self.signals.loaded.emit(self.theme_id, None)
        finally:
            with _CACHE_LOCK:
                _ACTIVE_JOBS.discard(self)


class _ThemeStrip(QWidget):
    """Shows the real visual_themes.THEMES palette(s): 5 rotating dots in random mode, 1 pill in fixed mode."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._theme_keys = list(THEMES.keys())
        self._active_key = DEFAULT_THEME
        self._mode = "random"
        self._transitions_enabled = True
        self.setFixedHeight(20)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_state(self, *, transitions_enabled: bool, mode: str, active_key: str) -> None:
        self._transitions_enabled = bool(transitions_enabled)
        self._mode = mode
        self._active_key = active_key if active_key in THEMES else DEFAULT_THEME
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:
        if not self._transitions_enabled:
            return QSize(0, 20)
        if self._mode == "random":
            return QSize(len(self._theme_keys) * 18 + 2, 20)
        return QSize(30, 20)

    def paintEvent(self, event):
        if not self._transitions_enabled:
            return
        c = theme_colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._mode != "random":
            theme = THEMES.get(self._active_key, THEMES[DEFAULT_THEME])
            rect = QRectF(1.0, 3.0, 28.0, 14.0)
            path = QPainterPath()
            path.addRoundedRect(rect, 7.0, 7.0)
            p.save()
            p.setClipPath(path)
            p.fillRect(QRectF(rect.left(), rect.top(), rect.width() / 2.0, rect.height()), QColor(theme["ink"]))
            p.fillRect(QRectF(rect.center().x(), rect.top(), rect.width() / 2.0, rect.height()), QColor(theme["accent"]))
            p.restore()
            p.setPen(QPen(QColor(c["border"]), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rect, 7.0, 7.0)
            return

        for idx, key in enumerate(self._theme_keys):
            theme = THEMES[key]
            active = key == self._active_key
            cx = 9.0 + idx * 18.0
            cy = 10.0
            r = 5.5 if active else 4.5
            circle = QRectF(cx - r, cy - r, r * 2.0, r * 2.0)
            clip = QPainterPath()
            clip.addEllipse(circle)
            p.save()
            p.setOpacity(1.0 if active else 0.55)
            p.setClipPath(clip)
            p.fillRect(QRectF(circle.left(), circle.top(), r, r * 2.0), QColor(theme["ink"]))
            p.fillRect(QRectF(cx, circle.top(), r, r * 2.0), QColor(theme["accent"]))
            p.restore()
            if active:
                p.setPen(QPen(QColor(c["accent"]), 1.6))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QPointF(cx, cy), r + 2.0, r + 2.0)


class _PreviewStage(QWidget):
    """16:9 audience preview canvas rendering backdrop, badge.png layer, and real OBS intro frames."""

    def __init__(self, on_click, parent: QWidget | None = None):
        super().__init__(parent)
        self._on_click = on_click
        self._badge_pixmap = _load_pixmap(_BADGE_LAYER_PATH)
        self._theme_pixmaps: OrderedDict[str, tuple[tuple[QPixmap | None, ...], QPixmap | None]] = OrderedDict()
        self._opaque_pixmaps: OrderedDict[str, QPixmap | None] = OrderedDict()
        self._badge_enabled = True
        self._transitions_enabled = True
        self._theme_key = DEFAULT_THEME
        self._elapsed_ms = INTRO_DURATION_MS
        self._progress = 1.0
        self._frame_index: int | None = None
        self._is_replay = True
        self._animating = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumSize(224, 126)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return max(126, min(216, round(width * 9 / 16)))

    def sizeHint(self) -> QSize:
        return QSize(256, 144)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        target_h = self.heightForWidth(self.width())
        if self.minimumHeight() != target_h or self.maximumHeight() != target_h:
            self.setFixedHeight(target_h)

    def set_theme_images(self, theme_key: str, bundle: _ThemeImages) -> None:
        """Convert decoded QImages to QPixmaps strictly on the GUI thread with bounded cache."""
        frames = tuple(QPixmap.fromImage(img) if img is not None else None for img in bundle.frames)
        badge = QPixmap.fromImage(bundle.badge) if bundle.badge is not None else self._badge_pixmap
        self._theme_pixmaps[theme_key] = (frames, badge)
        self._theme_pixmaps.move_to_end(theme_key)
        while len(self._theme_pixmaps) > _MAX_CACHED_THEMES:
            self._theme_pixmaps.popitem(last=False)
        if theme_key == self._theme_key:
            self.update()

    def clear_cached_pixmaps(self) -> None:
        self._theme_pixmaps.clear()
        self._opaque_pixmaps.clear()

    def _pixmaps_for_theme(self, theme_key: str) -> tuple[tuple[QPixmap | None, ...] | None, QPixmap | None]:
        cached = self._theme_pixmaps.get(theme_key)
        if cached is not None:
            self._theme_pixmaps.move_to_end(theme_key)
            return cached
        bundle = _get_cached_images(theme_key)
        if bundle is None:
            return None, self._badge_pixmap
        self.set_theme_images(theme_key, bundle)
        return self._theme_pixmaps[theme_key]

    def _opaque_fallback_pixmap(self, theme_key: str) -> QPixmap | None:
        if theme_key in self._opaque_pixmaps:
            self._opaque_pixmaps.move_to_end(theme_key)
            return self._opaque_pixmaps[theme_key]
        pixmap: QPixmap | None = None
        try:
            opaque_path = theme_directory(theme_key) / "intro-opaque.png"
        except ValueError:
            opaque_path = None
        if opaque_path is not None and opaque_path.is_file():
            loaded = QPixmap(str(opaque_path))
            if not loaded.isNull():
                pixmap = loaded.scaled(
                    _PREVIEW_FRAME_SIZE,
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
        self._opaque_pixmaps[theme_key] = pixmap
        self._opaque_pixmaps.move_to_end(theme_key)
        while len(self._opaque_pixmaps) > _MAX_CACHED_THEMES:
            self._opaque_pixmaps.popitem(last=False)
        return pixmap

    def set_visual_state(
        self,
        *,
        badge_enabled: bool,
        transitions_enabled: bool,
        theme_key: str,
        progress: float | None = None,
        animating: bool,
        elapsed_ms: float | None = None,
    ) -> None:
        badge_enabled = bool(badge_enabled)
        transitions_enabled = bool(transitions_enabled)
        theme_key = theme_key if theme_key in THEMES else DEFAULT_THEME
        if elapsed_ms is None:
            clamped_progress = max(0.0, min(1.0, float(1.0 if progress is None else progress)))
            elapsed_ms = clamped_progress * INTRO_DURATION_MS
            progress = clamped_progress
        else:
            elapsed_ms = max(0.0, float(elapsed_ms))
            progress = max(0.0, min(1.0, elapsed_ms / INTRO_DURATION_MS if progress is None else float(progress)))
        animating = bool(animating) and transitions_enabled

        if animating:
            frame_index, is_replay = intro_state_for_elapsed(elapsed_ms)
        else:
            frame_index = None
            is_replay = True

        visual_key = (badge_enabled, transitions_enabled, theme_key, animating, frame_index, is_replay)
        prev_key = (
            self._badge_enabled,
            self._transitions_enabled,
            self._theme_key,
            self._animating,
            self._frame_index,
            self._is_replay,
        )
        self._badge_enabled = badge_enabled
        self._transitions_enabled = transitions_enabled
        self._theme_key = theme_key
        self._elapsed_ms = elapsed_ms
        self._progress = progress
        self._animating = animating
        self._frame_index = frame_index
        self._is_replay = is_replay
        if visual_key != prev_key:
            self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and callable(self._on_click):
            self._on_click()
            event.accept()
            return
        super().mousePressEvent(event)

    def _is_replay_scene(self) -> bool:
        return self._is_replay

    def _draw_backdrop(self, p: QPainter, rect: QRectF, is_replay: bool) -> None:
        gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
        gradient.setColorAt(0.0, QColor("#263549" if is_replay else "#222d39"))
        gradient.setColorAt(1.0, QColor("#121924"))
        p.fillRect(rect, gradient)
        font = QFont(self.font())
        font.setPixelSize(max(15, round(rect.height() * .13)))
        font.setWeight(QFont.Weight.DemiBold)
        p.setFont(font)
        p.setPen(QColor("#e1e8f2"))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "精彩回放" if is_replay else "实时直播")

    def _draw_badge_layer(self, p: QPainter, rect: QRectF) -> None:
        dest = QRectF(*replay_badge_bounds(rect.width(), rect.height())).translated(rect.topLeft())
        _, badge_pixmap = self._pixmaps_for_theme(self._theme_key)
        if badge_pixmap is not None:
            p.drawPixmap(dest, badge_pixmap, QRectF(badge_pixmap.rect()))
            return
        font = QFont(self.font())
        font.setPixelSize(max(1, round(dest.height() * 0.36)))
        font.setWeight(QFont.Weight.Bold)
        p.setFont(font)
        p.setPen(QColor("#fffceb"))
        p.drawText(dest, Qt.AlignmentFlag.AlignCenter, "SPLA\nREPLAY")

    def _draw_scene_pill(self, p: QPainter, rect: QRectF, is_replay: bool) -> None:
        theme = THEMES.get(self._theme_key, THEMES[DEFAULT_THEME])
        if is_replay:
            text = "回放画面"
            dot_color = QColor(theme["accent"]) if self._transitions_enabled else QColor("#eef0fa")
        else:
            text = "实时画面"
            dot_color = QColor("#8ce99a")

        font = QFont(self.font())
        font.setPointSizeF(10.0)
        font.setWeight(QFont.Weight.DemiBold)
        p.setFont(font)
        fm = p.fontMetrics()
        pill_w = fm.horizontalAdvance(text) + 24.0
        pill_h = 20.0
        pill = QRectF(rect.right() - pill_w - 8.0, rect.bottom() - pill_h - 7.0, pill_w, pill_h)
        p.setPen(QPen(QColor(255, 255, 255, 45), 1.0))
        p.setBrush(QColor(15, 19, 28, 195))
        p.drawRoundedRect(pill, 10.0, 10.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(dot_color)
        p.drawEllipse(QPointF(pill.left() + 10.0, pill.center().y()), 3.2, 3.2)
        p.setPen(QColor("#eef0fa"))
        p.drawText(
            pill.adjusted(17.0, 0.0, -6.0, 0.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            text,
        )

    def _draw_native_transition_frame(self, p: QPainter, rect: QRectF, frame_index: int) -> None:
        slot = intro_sample_slot(frame_index)
        if slot in _TRANSPARENT_SLOTS:
            return
        frames, _ = self._pixmaps_for_theme(self._theme_key)
        if frames is not None and slot < len(frames) and frames[slot] is not None:
            pixmap = frames[slot]
            p.drawPixmap(rect, pixmap, QRectF(pixmap.rect()))
            return

        # While intro.mov decodes off-thread (or if missing), fade the theme's own intro-opaque.png.
        plateau = frames[INTRO_EDGE_FRAMES] if (frames is not None and len(frames) > INTRO_EDGE_FRAMES) else None
        if plateau is None:
            plateau = self._opaque_fallback_pixmap(self._theme_key)
        if slot == INTRO_EDGE_FRAMES:
            opacity = 1.0
        elif slot < INTRO_EDGE_FRAMES:
            t = slot / float(INTRO_EDGE_FRAMES)
            opacity = t * t * (3.0 - 2.0 * t)
        else:
            t = 1.0 - (slot - INTRO_EDGE_FRAMES) / float(INTRO_EDGE_FRAMES)
            opacity = t * t * (3.0 - 2.0 * t)
        if opacity <= 0.0:
            return
        p.save()
        p.setOpacity(max(0.0, min(1.0, opacity)))
        if plateau is not None:
            p.drawPixmap(rect, plateau, QRectF(plateau.rect()))
        else:
            theme = THEMES.get(self._theme_key, THEMES[DEFAULT_THEME])
            p.fillRect(rect, QColor(theme["ink"]))
        p.restore()

    def paintEvent(self, event):
        c = theme_colors()
        t = surface_tokens(c)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        clip = QPainterPath()
        clip.addRoundedRect(rect, CONTROL_RADIUS, CONTROL_RADIUS)

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        is_replay = self._is_replay_scene()
        p.save()
        p.setClipPath(clip)
        self._draw_backdrop(p, rect, is_replay)
        if is_replay and self._badge_enabled:
            self._draw_badge_layer(p, rect)
        # Render the scene pill with the underlying scene so full-cover stinger captions are never obstructed.
        self._draw_scene_pill(p, rect, is_replay)
        if self._transitions_enabled and self._animating and self._frame_index is not None:
            self._draw_native_transition_frame(p, rect, self._frame_index)

        if self._transitions_enabled and not self._animating and is_replay:
            theme = THEMES.get(self._theme_key, THEMES[DEFAULT_THEME])
            bar_h = 3.0
            p.fillRect(QRectF(rect.left(), rect.bottom() - bar_h, rect.width() * 0.55, bar_h), QColor(theme["ink"]))
            p.fillRect(
                QRectF(rect.left() + rect.width() * 0.55, rect.bottom() - bar_h, rect.width() * 0.45, bar_h),
                QColor(theme["accent"]),
            )
        p.restore()

        p.setPen(QPen(QColor(t["card_border"]), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, CONTROL_RADIUS, CONTROL_RADIUS)


class AppearancePreview(QWidget):
    """Live local preview bound to the existing badge/transition/color controls without modifying them."""

    def __init__(self, replay_badge, transitions_enabled, color_mode, color_theme, parent: QWidget | None = None):
        super().__init__(parent)
        self._replay_badge = replay_badge
        self._transitions_enabled = transitions_enabled
        self._color_mode = color_mode
        self._color_theme = color_theme

        self._clock = None
        self._random = random.Random()
        self._sample_theme = choose_theme("random", DEFAULT_THEME, rng=self._random)
        self._play_started_at: float | None = None
        self._elapsed_ms = INTRO_DURATION_MS
        self._progress = 1.0
        self._stacked = False
        self._pending_jobs: dict[str, _ThemeLoadJob] = {}

        self.setObjectName("appearancePreview")
        self.setProperty("role", "innerCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

        root = QVBoxLayout(self)
        root.setContentsMargins(*INNER_CARD_PADDING)
        root.setSpacing(CONTROL_GAP)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(CONTROL_GAP)
        title = QLabel("观众画面示例")
        title.setProperty("role", "cardTitle")
        header.addWidget(title)
        header.addStretch(1)
        self.mode_badge = QLabel()
        self.mode_badge.setProperty("role", "badge")
        header.addWidget(self.mode_badge)
        root.addLayout(header)

        self.stage = _PreviewStage(self._on_replay_clicked, self)
        self.stage.setAccessibleName("观众画面实时示例")
        self.stage.setToolTip("点击可重播观众画面切换示例；不会连接 OBS、播放声音或修改当前设置草稿。")
        root.addWidget(self.stage)

        palette_row = QHBoxLayout()
        palette_row.setContentsMargins(0, 0, 0, 0)
        palette_row.setSpacing(6)
        self.theme_strip = _ThemeStrip(self)
        palette_row.addWidget(self.theme_strip)
        self.theme_label = QLabel()
        self.theme_label.setProperty("role", "hint")
        self.theme_label.setWordWrap(True)
        palette_row.addWidget(self.theme_label, 1)
        root.addLayout(palette_row)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(CONTROL_GAP)
        self.badge_label = QLabel()
        self.badge_label.setProperty("role", "hint")
        footer.addWidget(self.badge_label, 1)
        self.replay_button = QPushButton("重播示例")
        self.replay_button.setObjectName("appearancePreviewReplay")
        self.replay_button.setProperty("compactPreview", True)
        self.replay_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.replay_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.replay_button.clicked.connect(self._on_replay_clicked)
        footer.addWidget(self.replay_button)
        root.addLayout(footer)

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._on_tick)

        self._theme_watch = watch_theme(self, self._apply_local_theme)

        self._replay_badge.toggled.connect(self._on_badge_changed)
        self._transitions_enabled.toggled.connect(self._on_transitions_changed)
        self._color_mode.currentIndexChanged.connect(self._on_color_mode_changed)
        self._color_theme.currentIndexChanged.connect(self._on_color_theme_changed)

        self.set_stacked(False)
        self.sync_from_controls(animate=False)

    def _now(self) -> float:
        clock = self._clock
        return float(clock()) if clock is not None else time.monotonic()

    def _ensure_theme_assets(self, theme_key: str) -> None:
        if theme_key not in THEMES:
            theme_key = DEFAULT_THEME
        cached = _get_cached_images(theme_key)
        if cached is not None:
            if theme_key not in self.stage._theme_pixmaps:
                self.stage.set_theme_images(theme_key, cached)
            return
        if theme_key in self._pending_jobs:
            return
        job = _ThemeLoadJob(theme_key)
        job.signals.loaded.connect(self._on_theme_assets_loaded, Qt.ConnectionType.QueuedConnection)
        self._pending_jobs[theme_key] = job
        with _CACHE_LOCK:
            _ACTIVE_JOBS.add(job)
        QThreadPool.globalInstance().start(job)

    def _on_theme_assets_loaded(self, theme_key: str, bundle) -> None:
        self._pending_jobs.pop(theme_key, None)
        if bundle is not None and self.isVisible():
            self.stage.set_theme_images(theme_key, bundle)

    def _release_queued_jobs(self) -> None:
        pool = QThreadPool.globalInstance()
        try_take = getattr(pool, "tryTake", None)
        if not callable(try_take):
            return
        for theme_key, job in list(self._pending_jobs.items()):
            if try_take(job):
                self._pending_jobs.pop(theme_key, None)
                with _CACHE_LOCK:
                    _ACTIVE_JOBS.discard(job)

    def _apply_local_theme(self) -> None:
        c = theme_colors()
        t = surface_tokens(c)
        self.replay_button.setStyleSheet(
            f"QPushButton#appearancePreviewReplay {{ padding: 5px 11px; font-size: 12px; min-height: 20px;"
            f" border-radius: {CONTROL_RADIUS}px; background: {c['surface']}; color: {c['text']};"
            f" border: 1px solid {t['input_border']}; }}"
            f"QPushButton#appearancePreviewReplay:hover {{ background: {c['hover']}; border-color: {c['border']}; }}"
            f"QPushButton#appearancePreviewReplay:pressed {{ background: {c['raised']}; border-color: {c['border']}; }}"
            f"QPushButton#appearancePreviewReplay:focus {{ border: 2px solid {c['accent']}; padding: 4px 10px; }}"
        )
        self.stage.update()
        self.theme_strip.update()

    def set_stacked(self, stacked: bool) -> None:
        self._stacked = bool(stacked)
        if stacked:
            self.setMinimumWidth(0)
            self.setMaximumWidth(420)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        else:
            self.setMinimumWidth(268)
            self.setMaximumWidth(316)
            self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def _current_mode(self) -> str:
        return str(self._color_mode.currentData() or "random")

    def current_theme_key(self) -> str:
        if self._current_mode() == "fixed":
            key = str(self._color_theme.currentData() or DEFAULT_THEME)
            return key if key in THEMES else DEFAULT_THEME
        return self._sample_theme

    def is_animating(self) -> bool:
        return self._timer.isActive()

    def stop(self) -> None:
        was_active = self._timer.isActive()
        if was_active:
            self._timer.stop()
        changed = (
            was_active
            or self._play_started_at is not None
            or self._progress < 1.0
            or self._elapsed_ms < INTRO_DURATION_MS
        )
        self._play_started_at = None
        self._elapsed_ms = INTRO_DURATION_MS
        self._progress = 1.0
        if changed:
            self._refresh_ui()

    def play(self, *, advance_random: bool = False) -> None:
        trans_on = self._transitions_enabled.isChecked()
        if advance_random and trans_on and self._current_mode() == "random":
            self._sample_theme = choose_theme("random", DEFAULT_THEME, self._sample_theme, self._random)

        # Direct cut presents the replay scene immediately with no synthetic transition delay.
        if not trans_on or not self.isVisible():
            if self._timer.isActive():
                self._timer.stop()
            self._play_started_at = None
            self._elapsed_ms = INTRO_DURATION_MS
            self._progress = 1.0
            self._refresh_ui()
            return

        self._ensure_theme_assets(self.current_theme_key())
        self._play_started_at = self._now()
        self._elapsed_ms = 0.0
        self._progress = 0.0
        if not self._timer.isActive():
            self._timer.start()
        self._refresh_ui()

    def sync_from_controls(self, *, animate: bool = False) -> None:
        if animate and self.isVisible() and self._transitions_enabled.isChecked():
            self.play(advance_random=False)
            return
        if self._timer.isActive():
            self._timer.stop()
        self._play_started_at = None
        self._elapsed_ms = INTRO_DURATION_MS
        self._progress = 1.0
        if self.isVisible() and self._transitions_enabled.isChecked():
            self._ensure_theme_assets(self.current_theme_key())
        self._refresh_ui()

    def _on_replay_clicked(self) -> None:
        self.play(advance_random=True)

    def _on_badge_changed(self, _checked: bool) -> None:
        # Show the corner badge change immediately on the Replay frame without forcing a wipe delay.
        if not self._timer.isActive():
            self._elapsed_ms = INTRO_DURATION_MS
            self._progress = 1.0
        self._refresh_ui()

    def _on_transitions_changed(self, _checked: bool) -> None:
        self.play(advance_random=False)

    def _on_color_mode_changed(self, _index: int) -> None:
        if self._current_mode() == "random":
            fixed_key = str(self._color_theme.currentData() or DEFAULT_THEME)
            self._sample_theme = choose_theme("random", DEFAULT_THEME, fixed_key, self._random)
        self.play(advance_random=False)

    def _on_color_theme_changed(self, _index: int) -> None:
        if self._current_mode() == "fixed":
            self.play(advance_random=False)
        else:
            self._refresh_ui()

    def _on_tick(self) -> None:
        if not self.isVisible() or not self._transitions_enabled.isChecked() or self._play_started_at is None:
            self.stop()
            return
        elapsed_ms = max(0.0, (self._now() - self._play_started_at) * 1000.0)
        if elapsed_ms >= INTRO_DURATION_MS:
            self.stop()
            return
        self._elapsed_ms = elapsed_ms
        self._progress = elapsed_ms / INTRO_DURATION_MS
        self._sync_stage()

    def _sync_stage(self) -> None:
        self.stage.set_visual_state(
            badge_enabled=self._replay_badge.isChecked(),
            transitions_enabled=self._transitions_enabled.isChecked(),
            theme_key=self.current_theme_key(),
            elapsed_ms=self._elapsed_ms,
            progress=self._progress,
            animating=self._timer.isActive(),
        )

    def _refresh_ui(self) -> None:
        badge_on = self._replay_badge.isChecked()
        trans_on = self._transitions_enabled.isChecked()
        mode = self._current_mode()
        theme_key = self.current_theme_key()
        theme = THEMES.get(theme_key, THEMES[DEFAULT_THEME])

        if not trans_on:
            self.mode_badge.setText("直接切换")
            self.mode_badge.setProperty("state", "info")
            self.theme_label.setText("转场已关闭，配色不生效；角标仍独立生效")
            self.replay_button.setText("演示切换")
            self.replay_button.setToolTip("转场已关闭：进入回放时会立即切到回放画面。")
        elif mode == "random":
            self.mode_badge.setText("随机轮换")
            self.mode_badge.setProperty("state", "")
            self.theme_label.setText(f"示例：{theme['name']}（按次轮换）")
            self.replay_button.setText("换配色重播")
            self.replay_button.setToolTip("仅在示例中切换下一套配色，不修改草稿。")
        else:
            self.mode_badge.setText("固定配色")
            self.mode_badge.setProperty("state", "ok")
            self.theme_label.setText(f"固定：{theme['name']}")
            self.replay_button.setText("重播转场")
            self.replay_button.setToolTip("重播当前固定配色的墨汁转场示例。")
        repolish(self.mode_badge)

        self.theme_strip.setVisible(trans_on)
        self.theme_strip.set_state(transitions_enabled=trans_on, mode=mode, active_key=theme_key)
        self.badge_label.setText("角标：回放时显示" if badge_on else "角标：已隐藏")
        self._sync_stage()

    def showEvent(self, event):
        super().showEvent(event)
        if self._transitions_enabled.isChecked():
            self._ensure_theme_assets(self.current_theme_key())
        self._refresh_ui()

    def hideEvent(self, event):
        self.stop()
        self._release_queued_jobs()
        self.stage.clear_cached_pixmaps()
        super().hideEvent(event)
