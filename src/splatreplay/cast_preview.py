"""Silent local picture for the file currently playing on OBS."""
from __future__ import annotations

import time

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget


class CastPreview(QVideoWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.player = QMediaPlayer(self)
        # Deliberately attach only a video output, independent of both local
        # audition players and of the audio already routed to OBS.
        self.player.setVideoOutput(self)
        self.key = None
        self.media = None
        self.scrub_ms = None
        self._last_scrub_at = 0.
        self._last_scrub_ms = None
        self.pending_seek = None
        self._watchdog = QTimer(self)
        self._watchdog.setSingleShot(True)
        self._watchdog.setInterval(1500)
        self._watchdog.timeout.connect(self.player.pause)
        self._scrub_timer = QTimer(self)
        self._scrub_timer.setSingleShot(True)
        self._scrub_timer.setInterval(16)
        self._scrub_timer.timeout.connect(self._apply_scrub)
        self.player.seekableChanged.connect(self._seekability_changed)

    def _seekability_changed(self, ready):
        if ready and self.scrub_ms is not None:
            self._apply_scrub()
        else:
            self._sync()

    def clear(self):
        self.media = self.key = self.pending_seek = self.scrub_ms = None
        self._scrub_timer.stop()
        self._watchdog.stop()
        self._last_scrub_ms = None
        if not self.player.source().isEmpty():
            self.player.stop()
            self.player.setSource(QUrl())

    def follow(self, media):
        key = (media["clip_id"], media["path"])
        if self.key != key:
            self.clear()
            self.key = key
            self.media = media
            self.player.setSource(QUrl.fromLocalFile(media["path"]))
        self.media = media
        status = self.player.mediaStatus()
        if (status == QMediaPlayer.MediaStatus.InvalidMedia or
                status == QMediaPlayer.MediaStatus.LoadedMedia and not self.player.hasVideo()):
            return False
        self._watchdog.start()
        self._sync()
        return True

    def scrub(self, position):
        if self.key is None:
            return
        self.player.pause()
        self.scrub_ms = position
        if time.monotonic()-self._last_scrub_at >= .016:
            self._scrub_timer.stop()
            self._apply_scrub()
        elif not self._scrub_timer.isActive():
            self._scrub_timer.start()

    def _apply_scrub(self):
        if self.scrub_ms is not None and self.scrub_ms != self._last_scrub_ms and self.player.isSeekable():
            self.player.setPosition(self.scrub_ms)
            self._last_scrub_at = time.monotonic()
            self._last_scrub_ms = self.scrub_ms

    def release(self, seek_serial):
        self._scrub_timer.stop()
        self._apply_scrub()
        self._last_scrub_ms = None
        target = self.scrub_ms
        self.scrub_ms = None
        # Older queued snapshots can still say "playing". Wait for this seek
        # to be accepted and finish, including a snap to a distant keyframe.
        self.pending_seek = (seek_serial, time.monotonic(), target) if seek_serial is not None else None
        self._sync()

    def _sync(self):
        media = self.media
        if not media or not self.player.isSeekable() or self.scrub_ms is not None:
            return
        if media["stage"] == "transport":
            self.player.pause()
            return
        reconcile_seek = self.pending_seek is not None
        if reconcile_seek:
            serial, started, _ = self.pending_seek
            if media["seek_serial"] == serial and time.monotonic()-started < 2.8:
                return
            self.pending_seek = None
        speed = media["speed"]
        paused = media["stage"] == "paused"
        position = media["position_ms"]
        if not paused:
            age = max(0., time.monotonic()-media["position_at"])
            if age > 1.5:
                self.player.pause()
                return
            position += age * 1000 * speed
        position = max(0, min(round(position), max(0, self.player.duration()-1)))
        if speed != self.player.playbackRate():
            self.player.setPlaybackRate(speed)
        if paused:
            self.player.pause()
        if abs(self.player.position()-position) > (0 if paused or reconcile_seek else 100):
            self.player.setPosition(position)
        if not paused and self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            self.player.play()
