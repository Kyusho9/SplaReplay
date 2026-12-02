"""Local picture and clock handoff between a battle event and the vault monitor."""
from __future__ import annotations

import json
from collections import deque
from math import isfinite
from pathlib import Path
from time import monotonic

from PySide6.QtCore import (
    QBuffer,
    QIODevice,
    QObject,
    QPoint,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QUrl,
)
from PySide6.QtGui import QCursor, QImage
from PySide6.QtMultimedia import QMediaPlayer

from .event_preview import EventPreviewPlayer
from .match_history import MediaTarget
from .review_transition import ReviewTransition, _fit_rect


class ReviewHandoff(QObject):
    _FORWARD_SETTLE_MS = 16
    _RETURN_SETTLE_MS = 36
    _RETURN_TIMEOUT_MS = 1500

    def __init__(self, shell):
        super().__init__(shell)
        self.shell = shell
        self.tabs = shell.window.workspace_tabs
        self.room = shell.window.analysis_room
        self.panel = shell.window.replay_panel
        self.room.handoff = self.panel._review_handoff = self
        self.motion = ReviewTransition(self.tabs)
        self.loop = EventPreviewPlayer(self)
        self.loop.frame_ready.connect(self._hover_frame)
        self.loop.failed.connect(self._decoder_failed)
        self.panel.analyze_moment.connect(self.to_analysis)
        self.panel.video.videoSink().videoFrameChanged.connect(self._monitor_frame)
        self.panel.player.sourceChanged.connect(self._finish_pending_fade)
        self.panel.player.errorOccurred.connect(self._on_player_error)
        self._fade_from = None
        self._hover = None
        self._dock_origin = 0
        self._dock_preferred = None
        self._dock_id = None
        self._failed_sources = set()
        self._failed_generation = None
        self._seed = None
        self._sent = deque(maxlen=5)
        self._last_sent_at = 0.0
        self._direction = None
        self._destination = None
        self._return_stage = None
        self._return_frame = None
        self._pending_play = False
        self._serial = 0
        self._closed = False

        self._tail = QTimer(self)
        self._tail.setSingleShot(True)
        self._tail.timeout.connect(self._end_tail)

        self._expand_timer = QTimer(self)
        self._expand_timer.setSingleShot(True)
        self._expand_timer.timeout.connect(self._run_forward_expand)

        self._settle_timer = QTimer(self)
        self._settle_timer.setSingleShot(True)
        self._settle_timer.timeout.connect(self._run_return_settle)

        self._return_timer = QTimer(self)
        self._return_timer.setSingleShot(True)
        self._return_timer.timeout.connect(self._on_return_timeout)

        self._pending_return_payload = None

    def _valid_room(self, mid, generation):
        room = self.room
        return (not self._closed and room.active and room._ready and room.mid == mid
                and generation == str(room._generation) and mid != room._locked_id)

    def _entry(self, mid, media_id):
        entry = self.panel.entries.get(media_id)
        if (entry is None or entry.match_id != mid or not entry.available or self.panel._storage_busy
                or (entry.clip.superseded_by and not entry.favorite)
                or self.panel._trash_reserved(entry) or not entry.path.is_file()):
            return None
        return entry

    def _event(self, mid, generation, index):
        events = (self.room._data or {}).get("events", ())
        if not self._valid_room(mid, generation) or not 0 <= index < len(events):
            return None
        event = events[index]
        entry = self._entry(mid, event.get("mediaId"))
        if not entry:
            return None
        return event, entry

    def _dock_media(self, mid, position):
        ranges = (self.room._data or {}).get("mediaRanges", ())
        choices = (r for r in ranges if r["startMs"] <= position < r["endMs"])
        for span in sorted(choices, key=lambda r: ((mid, r["mediaId"]) != self._dock_preferred, not r["fullMatch"])):
            if self._failed_generation == self.room._generation and span["mediaId"] in self._failed_sources:
                continue
            entry = self._entry(mid, span["mediaId"])
            if entry:
                return span, entry
        return None

    def _source_lost(self, mid, generation, token, media_id):
        if self._failed_generation != self.room._generation:
            self._failed_generation = self.room._generation
            self._failed_sources.clear()
        if media_id not in self._failed_sources:
            self._failed_sources.add(media_id)
            self.room.bridge.previewSourceLost.emit(mid, generation, token, media_id)

    def _decoder_failed(self):
        if self._hover and self._hover[2] == -1 and self._dock_id:
            mid, generation, _, token = self._hover
            if self._valid_room(mid, generation):
                self._source_lost(mid, generation, token, self._dock_id)

    def sync_dock(self, mid, generation, token, position, playing, rate, active, volume):
        identity = mid, generation, -1, token
        if not self._valid_room(mid, generation):
            return
        media = self._dock_media(mid, position) if active else None
        if not media:
            if active and not self.panel._storage_busy:
                for span in (self.room._data or {}).get("mediaRanges", ()):
                    if span["startMs"] <= position < span["endMs"]:
                        self._source_lost(mid, generation, token, span["mediaId"])
            if self._hover == identity:
                self.stop_loop()
            return
        if not isfinite(rate) or not 0 < rate <= 16:
            return
        span, entry = media
        offset = position - span["startMs"]
        self.loop.set_volume(volume)
        if self._hover == identity and self.loop.path == entry.path:
            self.loop.follow_clock(offset, playing, rate)
            return
        self.stop_loop()
        self._hover, self._dock_origin = identity, span["startMs"]
        self._dock_id = entry.clip_id
        self.loop.start(entry.path, 0, entry.duration_ms, offset, follow_clock=True, playing=playing, rate=rate)

    def request_loop(self, mid, generation, index, token, active, offset):
        identity = mid, generation, index, token
        if not active:
            if self._hover == identity:
                self.stop_loop()
            return
        found = self._event(mid, generation, index)
        if not found or self._hover == identity:
            return
        event, entry = found
        seed = self._seed if self._seed and self._seed[0] == identity else None
        self.stop_loop()
        self._seed = seed
        self._hover = identity
        start, end = event["previewStartMs"], event["previewEndMs"]
        self.loop.start(entry.path, start, end, offset if start <= offset < end else None)

    def stop_loop(self):
        self._hover = None
        self._dock_id = None
        self._seed = None
        self._sent.clear()
        self._last_sent_at = 0.0
        self.loop.stop()

    def _hover_frame(self, image, pts):
        if not self._hover:
            return
        mid, generation, index, token = self._hover
        if not self.room.active or self.room.mid != mid or str(self.room._generation) != generation:
            self.stop_loop()
            return
        now = monotonic()
        if index == -1:
            pts += self._dock_origin
        if self._sent and now - self._last_sent_at < 0.064 and not self.loop.holding_frame:
            return
        self._sent.append((pts, image))
        self._last_sent_at = now
        self._send_card_frame(token, index, image, pts)

    def _send_card_frame(self, token, index, image, pts):
        # Only the card-sized view crosses WebChannel. The expanding picture uses the original resolution.
        thumb = image.scaledToWidth(min(480, image.width()), Qt.TransformationMode.SmoothTransformation)
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not thumb.save(buffer, "JPEG", 79):
            return
        url = "data:image/jpeg;base64," + bytes(buffer.data().toBase64()).decode("ascii")
        self.room.bridge.hoverFrame.emit(token, index, url, pts)

    def _snap_rect_f(self, rect: QRectF) -> QRectF:
        if not rect.isValid() or rect.width() <= 0.5 or rect.height() <= 0.5:
            return QRectF()
        dpr = max(1.0, float(self.tabs.devicePixelRatioF()))
        left = round(rect.left() * dpr) / dpr
        top = round(rect.top() * dpr) / dpr
        right = round(rect.right() * dpr) / dpr
        bottom = round(rect.bottom() * dpr) / dpr
        if right <= left or bottom <= top:
            return QRectF()
        return QRectF(left, top, right - left, bottom - top)

    def _web_rect(self, rect) -> QRectF:
        web = self.room.web
        if not web or not isinstance(rect, dict):
            return QRectF()
        coords = [rect.get(key) for key in ("x", "y", "width", "height")]
        if not all(isinstance(v, (float, int)) and isfinite(v) and abs(v) < 1e6 for v in coords):
            return QRectF()
        x, y, w, h = (float(v) for v in coords)
        if w <= 0.5 or h <= 0.5:
            return QRectF()
        scale = float(web.zoomFactor() or 1.0)
        local = QRectF(x * scale, y * scale, w * scale, h * scale).intersected(QRectF(web.rect()))
        if not local.isValid() or local.width() <= 0.5 or local.height() <= 0.5:
            return QRectF()
        mapped = local.translated(QPointF(web.mapTo(self.tabs, QPoint(0, 0)))).intersected(QRectF(self.tabs.rect()))
        return self._snap_rect_f(mapped)

    def _monitor_surface(self):
        video = getattr(self.panel, "video", None)
        if video is not None and video.isVisibleTo(self.panel) and video.width() > 0 and video.height() > 0:
            return video
        return self.panel.local_view

    def _monitor_rect(self, size: QSize | None = None) -> QRectF:
        view = self._monitor_surface()
        if view is None or view.width() <= 0 or view.height() <= 0:
            return QRectF()
        if size is None or not size.isValid() or size.isEmpty():
            sink = self.panel.video.videoSink()
            size = sink.videoSize() if sink is not None else QSize()
            if not size.isValid() or size.isEmpty():
                vframe = sink.videoFrame() if sink is not None else None
                size = vframe.size() if vframe is not None and vframe.isValid() else QSize()
        if not size.isValid() or size.isEmpty():
            size = QSize(16, 9)
        mode_fn = getattr(view, "aspectRatioMode", None)
        mode = mode_fn() if callable(mode_fn) else Qt.AspectRatioMode.KeepAspectRatio
        origin = QPointF(view.mapTo(self.tabs, QPoint(0, 0)))
        bounds = QRectF(origin, view.size())
        fitted = _fit_rect(bounds, float(size.width()), float(size.height()), mode)
        return self._snap_rect_f(fitted.intersected(QRectF(self.tabs.rect())))

    @staticmethod
    def _settle_widget_layout(widget) -> None:
        if widget is None:
            return
        widget.ensurePolished()
        layout = widget.layout()
        if layout is not None:
            layout.activate()

    @staticmethod
    def _load_event_image(event: dict) -> QImage:
        for key in ("frame", "cover"):
            raw = event.get(key)
            if not isinstance(raw, str) or not raw.strip():
                continue
            src = raw.strip()
            if src.lower().startswith("file:"):
                local = QUrl(src).toLocalFile()
            else:
                local = src
            if not local:
                continue
            try:
                path = Path(local)
                if not path.is_file():
                    continue
                img = QImage(str(path))
                if not img.isNull() and img.width() > 0 and img.height() > 0:
                    return img
            except OSError:
                continue
        return QImage()

    def open_card(self, mid, generation, index, token, offset, rect, *, still_kind=None):
        if not self._valid_room(mid, generation):
            return False
        source = self._web_rect(rect)
        identity = mid, generation, index, token
        current = self._hover == identity
        seeded = self._seed and self._seed[:2] == (identity, offset)
        frame = next((img for pts, img in reversed(self._sent) if current and pts == offset), None)
        if frame is None and seeded:
            frame = self._seed[2]
        if index == -1:
            position = offset if offset >= 0 else self.room.position_ms
            found = self._dock_media(mid, position)
            if not found:
                return False
            span, entry = found
            offset = position - span["startMs"]
        else:
            found = self._event(mid, generation, index)
            if not found:
                return False
            event, entry = found
            # Use the offset of the picture actually painted, including after loop wraparound.
            if still_kind is not None:
                offset = event["mediaOffsetMs"]
                frame = self.room.stills.image_for(event, still_kind)
            elif not (current or seeded) or not event["previewStartMs"] <= offset < event["previewEndMs"]:
                offset = event["mediaOffsetMs"]
                if frame is None and source.isValid():
                    poster = self._load_event_image(event)
                    if not poster.isNull():
                        frame = poster

        self._cancel()
        animate = source.isValid()
        if animate:
            self.motion.begin(source, frame)
            self.motion.cover_video_surface(self.panel.video)
        self.stop_loop()
        self._direction = "vault"
        self._destination = (entry, offset, frame.size() if frame is not None else QSize())

        panel = self.panel
        if not panel.locate_overview_media(MediaTarget(mid, entry.clip_id, offset), in_monitor=True):
            self._cancel()
            return False
        self.room.position_ms = panel.timeline.global_position(entry, offset)

        first, last = panel._local_bounds()
        should_play = still_kind is None and panel.preview_clip_id == entry.clip_id and first <= self.room.position_ms < last
        self._pending_play = should_play
        if should_play:
            panel.local_sound.set_transition_gain(0.0)
            self._fade_from = (entry.clip_id, offset)
        else:
            panel.local_sound.set_transition_gain(1.0)

        self.shell.show_located_media()
        if self.tabs.currentWidget() is not panel:
            self._cancel()
            return False

        self._settle_widget_layout(self.tabs)
        self._settle_widget_layout(panel)

        if not animate or not self.motion.active:
            if should_play:
                self._pending_play = False
                panel.player.play()
            self._direction = self._destination = None
            return True

        self._expand_timer.start(self._FORWARD_SETTLE_MS)
        return True

    def _run_forward_expand(self):
        if self._closed or self._direction != "vault" or not self._destination:
            return
        panel = self.panel
        if self.tabs.currentWidget() is not panel:
            self._cancel()
            return
        self._settle_widget_layout(self.tabs)
        self._settle_widget_layout(panel)
        entry, offset, frame_size = self._destination
        target = self._monitor_rect(frame_size)

        def resolve_target() -> QRectF:
            return self._monitor_rect(frame_size)

        self._move(target, wait_for_target=True, target_resolver=resolve_target)
        # Start decoding/playback right after new_backdrop is captured so warmup doesn't stall frame 0.
        if self._pending_play and self._direction == "vault":
            self._pending_play = False
            panel.player.play()
        elif not self._pending_play and self.motion.active:
            sink = panel.video.videoSink()
            vframe = sink.videoFrame() if sink is not None else None
            if vframe is not None and vframe.isValid():
                pts = vframe.startTime() // 1000
                if panel.preview_clip_id == entry.clip_id and (pts < 0 or abs(pts - offset) < 300):
                    self.motion.mark_target_ready()

    def _monitor_frame(self, frame):
        if not frame.isValid():
            return
        pts = frame.startTime() // 1000
        if self._fade_from:
            clip_id, start = self._fade_from
            if self.panel.preview_clip_id == clip_id and (pts < 0 or pts >= start - 100):
                self._fade_from = None
                self.panel.local_sound.fade_transition_gain(1.0, 340)
        if self._direction != "vault" or not self.motion.active or not self._destination:
            return
        entry, offset, _ = self._destination
        if (self.panel.preview_clip_id == entry.clip_id
                and (pts < 0 or (pts >= max(0, offset - 100) and abs(pts - self.panel.player.position()) < 450))):
            image = frame.toImage()
            if not image.isNull():
                self.motion.set_frame(image)
                self.motion.mark_target_ready()

    def _on_player_error(self, *_):
        self._finish_pending_fade()
        if self._direction == "vault" and self.motion.active:
            self.motion.mark_target_ready()

    def _finish_pending_fade(self, *_):
        if self._fade_from:
            self._fade_from = None
            self.panel.local_sound.set_transition_gain(1.0)

    def to_analysis(self):
        panel = self.panel
        moment = panel.analysis_moment()
        if self._closed or not moment or self.tabs.currentWidget() is not panel:
            return
        entry, offset, position = moment
        self._cancel()
        frame = panel.video.videoSink().videoFrame()
        image = QImage()
        seed_ok = False
        if frame.isValid():
            img = frame.toImage()
            if not img.isNull() and img.width() > 0 and img.height() > 0:
                image = img
                pts = frame.startTime() // 1000
                seed_ok = pts >= 0 and abs(pts - offset) < 200
        self._direction = "analysis"
        self._destination = (entry, position)
        self._dock_preferred = entry.match_id, entry.clip_id
        if seed_ok and not image.isNull():
            self._return_frame = image
        source = self._monitor_rect(image.size() if not image.isNull() else None)
        if source.isValid():
            self.motion.begin(source, None if image.isNull() else image)
            self.motion.cover_video_surface(self.panel.video)
        playing = panel.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        self._start_tail()
        self.shell._analysis_target = (entry.match_id, position, playing)
        self.tabs.setCurrentWidget(self.room)
        self._settle_widget_layout(self.tabs)
        self._settle_widget_layout(self.room)
        # A cold WebEngine page can finish after the page switch. Release the snapshot even if it fails.
        serial = self._serial
        QTimer.singleShot(0, self, lambda: self.room_ready() if self._serial == serial else None)
        self._return_timer.start(self._RETURN_TIMEOUT_MS)

    def room_ready(self):
        if self._closed or self._direction != "analysis" or self._return_stage or not self.room._ready:
            return
        entry, position = self._destination
        room = self.room
        if room._loaded_id != entry.match_id or room.mid != entry.match_id or not room.active:
            return
        self._return_stage = "locating"
        serial, generation = self._serial, room._generation
        source = json.dumps(entry.clip_id)
        full = json.dumps(entry.clip.kind == "full_match")
        local_pointer = room.web.mapFromGlobal(QCursor.pos())
        zoom = room.web.zoomFactor()
        pointer = json.dumps({"x": local_pointer.x() / zoom, "y": local_pointer.y() / zoom})
        script = f"JSON.stringify(window.CometUI?.prepareMediaReturn?.({source},{full},{pointer}) ?? null)"

        def prepared(value):
            if self._closed or self._serial != serial or self._direction != "analysis":
                return
            if not room.active or room.mid != entry.match_id or room._generation != generation:
                self._return_stage = None
                return
            try:
                result = json.loads(value) if isinstance(value, str) else {}
            except ValueError:
                result = {}
            result = result if isinstance(result, dict) else {}
            rect = self._web_rect(result.get("rect"))
            index, token = result.get("sourceIndex", -1), result.get("token", -1)
            found = self._event(room.mid, str(generation), index) if isinstance(index, int) else None
            dock = index == -1 and token >= 0 and self._dock_media(room.mid, position)
            if dock and self._return_frame is not None:
                self._seed = (room.mid, str(generation), -1, token), position, self._return_frame
                self._send_card_frame(token, -1, self._return_frame, position)
            if found and token >= 0 and self._return_frame is not None:
                event, linked = found
                offset = event["mediaOffsetMs"] + position - round(event["at"] * 1000)
                aligned = (entry.clip_id == linked.clip_id or (
                    entry.clip.kind == "full_match"
                    and event["previewMatchStartMs"] <= position < event["previewMatchEndMs"]
                ))
                if aligned and event["previewStartMs"] <= offset < event["previewEndMs"]:
                    self._seed = (room.mid, str(generation), index, token), offset, self._return_frame
                    self._send_card_frame(token, index, self._return_frame, offset)

            if not self.motion.active:
                self._return_timer.stop()
                self._direction = self._destination = None
                self._return_stage = self._return_frame = None
                return

            self._return_stage = "settling"
            self._pending_return_payload = (serial, generation, entry.match_id, rect, index if found else -1, token)
            self._settle_timer.start(self._RETURN_SETTLE_MS)

        room.web.page().runJavaScript(script, 0, prepared)

    def _run_return_settle(self):
        payload = self._pending_return_payload
        self._pending_return_payload = None
        if not payload or self._closed or self._direction != "analysis":
            return
        serial, generation, match_id, initial_rect, index, token = payload
        room = self.room
        if (self._serial != serial or not room.active
                or room.mid != match_id or room._generation != generation):
            return
        self._settle_widget_layout(self.tabs)
        self._settle_widget_layout(room)
        script = "JSON.stringify(window.CometUI?.syncMediaReturn?.() ?? null)"

        def settled(value):
            if self._closed or self._serial != serial or self._direction != "analysis":
                return
            if not room.active or room.mid != match_id or room._generation != generation:
                self._cancel()
                return
            rect = initial_rect
            returning_to_card = token >= 0
            if isinstance(value, str):
                try:
                    parsed = json.loads(value)
                except ValueError:
                    parsed = None
                if isinstance(parsed, dict):
                    same_card = parsed.get("sourceIndex") == index and parsed.get("token") == token
                    if not same_card and parsed.get("sourceIndex") != -1:
                        self._cancel()
                        return
                    returning_to_card = returning_to_card and same_card
                    synced_rect = self._web_rect(parsed.get("rect"))
                    if synced_rect.isValid():
                        rect = synced_rect
            self._move(rect, reverse=True, dissolve=not returning_to_card)

        room.web.page().runJavaScript(script, 0, settled)

    def _on_return_timeout(self):
        if self._direction == "analysis" and self._return_stage != "moving":
            if self.room.active and not self.room._ready and not self._return_stage:
                # The initial archive scan can outlive the visual snapshot. Still
                # position and pin the correct preview when that match finishes loading.
                self.motion.cancel()
            else:
                self._cancel()

    def _move(self, target: QRectF, *, reverse=False, dissolve=False, wait_for_target=False, target_resolver=None):
        serial = self._serial
        self._return_timer.stop()

        def finished():
            if self._serial == serial:
                self._direction = self._destination = None
                self._return_stage = self._return_frame = None
                self._pending_play = False

        if not target.isValid() or not self.motion.active:
            self.motion.cancel()
            finished()
            return
        if reverse:
            self._return_stage = "moving"
        self.motion.move_to(
            target,
            finished,
            reverse=reverse,
            dissolve=dissolve,
            wait_for_target=wait_for_target,
            target_resolver=target_resolver,
        )

    def _start_tail(self):
        panel = self.panel
        if panel.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState and panel.local_sound.volume_value:
            panel._handoff_audio_tail = True
            panel.local_sound.fade_transition_gain(0.0, 290)
            self._tail.start(300)
        else:
            panel.player.pause()
            panel.local_sound.set_transition_gain(0.0)

    def defer_audible_hide(self):
        """Qt hides the old page before reporting the new tab. Allow that same turn to start its fade."""
        panel = self.panel
        if (self._closed or panel._viewing_broadcast or not panel.local_sound.volume_value
                or panel.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState):
            return False
        self._start_tail()
        QTimer.singleShot(0, self, self._check_hidden_page)
        return True

    def _check_hidden_page(self):
        if self._closed or self.tabs.currentWidget() is not self.room or not self.tabs.isVisible():
            self._end_tail()

    def _end_tail(self):
        self._tail.stop()
        if self.panel._handoff_audio_tail:
            self.panel.player.pause()
            self.panel._handoff_audio_tail = False
            self.panel.local_sound.set_transition_gain(1.0 if self.tabs.currentWidget() is self.panel else 0.0)

    def page_changed(self, index):
        if self._closed:
            return
        if self.motion.crossfading_page:
            self.motion.cancel()
        if index != 2:
            self.stop_loop()
            self._end_tail()
            if index == 1 and self._direction != "vault":
                self.panel.local_sound.set_transition_gain(1.0)
        elif not self.panel._handoff_audio_tail:
            self.panel.local_sound.set_transition_gain(0.0)
        if index == 2 and self._direction != "analysis":
            entry = self.panel._preview_entry
            self._dock_preferred = (entry.match_id, entry.clip_id) if entry else None
        expected = {"vault": 1, "analysis": 2}.get(self._direction)
        if expected is not None and expected != index:
            self._cancel()

    def _cancel(self):
        self._serial += 1
        self._expand_timer.stop()
        self._settle_timer.stop()
        self._return_timer.stop()
        self._pending_return_payload = None
        self._pending_play = False
        self._direction = self._destination = None
        self._return_stage = self._return_frame = None
        self.motion.cancel()
        self._finish_pending_fade()
        self._end_tail()

    def shutdown(self):
        self._closed = True
        self._cancel()
        self.stop_loop()
