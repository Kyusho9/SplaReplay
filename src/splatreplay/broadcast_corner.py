"""Silent detached picture of the real output. Its only action is returning to the vault."""
from __future__ import annotations

import time

from PySide6.QtCore import QEvent, QObject, QSize, Qt
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QVideoSink

from .cast_preview import CastPreview
from .room_chrome import BroadcastCorner


class BroadcastMonitor(QObject):
    def __init__(self, host, window):
        super().__init__(host)
        self.host = host
        self.window = window
        self.tile = BroadcastCorner(host)
        self.tile.returnToVault.connect(self.follow)
        self.tile.hide()
        self.mirror = None
        self.sink = None
        self._key = None
        self._last_frame = 0.
        self._frame = None
        self._message = ""
        host.installEventFilter(self)
        self.tile.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Resize and not self.tile.isHidden():
            self._anchor()
        return False

    def _anchor(self):
        inset = 12 if self.host.width() < 680 else 20
        self.tile.move(max(0, self.host.width() - self.tile.width() - inset),
                       max(0, self.host.height() - self.tile.height() - inset))

    def follow(self):
        shell = self.window.desktop_shell
        shell.open_broadcast()

    def _receive_video(self, key, frame):
        now = time.monotonic()
        if self._key != key or self.tile.isHidden() or now - self._last_frame < .05 or not frame.isValid():
            return
        self._last_frame = now
        image = frame.toImage()
        if not image.isNull():
            self._display(image.scaled(QSize(480, 270), Qt.AspectRatioMode.KeepAspectRatio,
                                       Qt.TransformationMode.FastTransformation), "")

    def _display(self, image, message):
        if image is None and self._frame is None and message == self._message:
            return
        self._frame, self._message = image, message
        self.tile.set_preview(image, message)

    def _request_frames(self, enabled):
        if self.window._corner_needs_frames != enabled:
            self.window._corner_needs_frames = enabled
            self.window._monitor_visibility_changed()

    def sync(self, state):
        panel = self.window.replay_panel
        feed = panel.broadcast_preview(state)
        if not feed or self.window.workspace_tabs.currentWidget() is panel and panel._viewing_broadcast:
            self.clear()
            return
        if self.tile.isHidden():
            self.tile.adjustSize()
            self.tile.show()
            self._anchor()
            self.tile.raise_()
        media = feed.get("media")
        if media and media.get("path"):
            if self.mirror is None:
                self.mirror = CastPreview(self.tile)
                self.mirror.hide()
            key = media["clip_id"], media["path"]
            if self._key != key:
                self._key = None
                self.mirror.clear()
                self._display(None, "正在载入投放画面…")
                self._key = key
                if self.sink:
                    self.sink.deleteLater()
                self.sink = QVideoSink(self)
                self.sink.videoFrameChanged.connect(lambda frame, source=key: self._receive_video(source, frame))
                self.mirror.player.setVideoSink(self.sink)
            if self.mirror.follow(media):
                self._request_frames(False)
                return
        self._key = None
        if self.mirror:
            self.mirror.clear()
        self._request_frames(not bool(state.get("native_transition")))
        frame = feed.get("frame")
        if frame is not None and getattr(frame, "ndim", 0) == 3 and frame.shape[2] == 3:
            image = QImage(frame.data, frame.shape[1], frame.shape[0], frame.strides[0], QImage.Format.Format_BGR888).copy()
            self._display(image, "")
        else:
            self._display(None, feed["message"])

    def clear(self):
        self._request_frames(False)
        if self.tile.isHidden():
            return
        self._key = None
        self.tile.hide()
        if self.mirror:
            self.mirror.clear()
        self._display(None, "")
