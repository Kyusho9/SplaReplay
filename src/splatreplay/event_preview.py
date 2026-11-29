"""One local decoder for event loops and the analysis clock's picture-in-picture."""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoFrame, QVideoSink


class EventPreviewPlayer(QObject):
    frame_ready = Signal(QImage, int)
    failed = Signal()

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.path: Path | None = None
        self.position_ms = 0
        self.image = QImage()
        self._player: QMediaPlayer | None = None
        self._audio: QAudioOutput | None = None
        self._volume = 0
        self._following = self._playing = False
        self._rate = 1.
        self._clock_ms = 0
        self._start_ms = self._end_ms = self._target_ms = 0
        self._initial_pass = self._got_frame = self._loop_pending = self._started = False
        self._last_pts = -1
        self._last_image_at = self._pass_at = 0.0
        # Open descriptors may outlive an unmounted or unlinked recording.
        # Check independently of frames so a paused picture can also go offline.
        self._check_source = QTimer(self)
        self._check_source.setInterval(850)
        self._check_source.timeout.connect(self._check_source_available)
        self._watchdog = QTimer(self)
        self._watchdog.setSingleShot(True)
        self._watchdog.timeout.connect(self._fail)
        if parent is not None:
            parent.installEventFilter(self)

    @property
    def active(self) -> bool:
        return self._player is not None

    @property
    def holding_frame(self) -> bool:
        return self._following and not self._playing

    def start(self, path: Path, start_ms: int, end_ms: int, initial_ms: int | None = None, *,
              follow_clock=False, playing=True, rate=1.) -> None:
        self.stop()
        self.path = Path(path)
        self._start_ms = max(0, start_ms)
        self._end_ms = end_ms
        if self._end_ms <= self._start_ms or not self.path.is_file():
            self._fail()
            return
        self._check_source.start()
        self._target_ms = max(self._start_ms, min(initial_ms if initial_ms is not None else self._start_ms,
                                                  self._end_ms - 1))
        self._following, self._playing, self._rate = follow_clock, playing, rate
        self._clock_ms = self._target_ms
        self._started = False
        player = self._player = QMediaPlayer(self)
        sink = QVideoSink(player)
        # This is the only active decoder. The source identity guards callbacks queued before a quick switch.
        sink.videoFrameChanged.connect(lambda frame: self._frame(player, frame))
        player.mediaStatusChanged.connect(lambda status: self._status(player, status))
        player.errorOccurred.connect(lambda error, _: self._error(player, error))
        player.setVideoSink(sink)
        self._apply_audio()
        player.setPlaybackRate(rate)
        self._watchdog.start(8000)
        player.setSource(QUrl.fromLocalFile(str(self.path.absolute())))

    def set_volume(self, level: int) -> None:
        level = min(100, max(0, level))
        if level != self._volume:
            self._volume = level
            self._apply_audio()

    def _apply_audio(self):
        if self._audio is None:
            if not self._volume:
                return
            self._audio = QAudioOutput(self)
        self._audio.setVolume(self._volume / 100)
        self._audio.setMuted(not self._volume)
        if self._player:
            self._player.setAudioOutput(self._audio if self._volume else None)

    def follow_clock(self, position: int, playing: bool, rate: float) -> None:
        player = self._player
        if not player or not self._following:
            return
        position = min(max(self._start_ms, position), self._end_ms - 1)
        # A paused clock can be scrubbed a single frame. In playback, let the decoder
        # run between reports, correcting drift in real (not accelerated match) time.
        change = self._playing != playing
        tolerance = max(120, 80 * rate)
        seek = change or (position != self._clock_ms if not playing else abs(player.position() - position) > tolerance)
        self._clock_ms, self._playing = position, playing
        if abs(rate - self._rate) >= .025:
            self._rate = rate
            player.setPlaybackRate(rate)
        if not self._started:
            self._target_ms = position
        elif seek:
            self._seek(player, position)

    def stop(self) -> None:
        self.pause_for_transfer()
        self.path = None
        self.position_ms = 0
        self.image = QImage()

    def pause_for_transfer(self) -> None:
        """Keep the exact picture and file PTS last handed to the UI, releasing the decoder."""
        self._watchdog.stop()
        self._check_source.stop()
        player, self._player = self._player, None
        if player is not None:
            player.setAudioOutput(None)
            player.stop()
            player.setVideoSink(None)
            player.setSource(QUrl())
            player.deleteLater()

    def _check_source_available(self):
        if self.active and self.path and not self.path.is_file():
            self._fail()

    def eventFilter(self, watched, event):
        if watched is self.parent() and event.type() in (QEvent.Type.Hide, QEvent.Type.Close):
            self.stop()
        return super().eventFilter(watched, event)

    def _fail(self) -> None:
        self.stop()
        self.failed.emit()

    def _error(self, player: QMediaPlayer, error: QMediaPlayer.Error) -> None:
        if player is self._player and error != QMediaPlayer.Error.NoError:
            self._fail()

    def _status(self, player: QMediaPlayer, status: QMediaPlayer.MediaStatus) -> None:
        if player is not self._player:
            return
        if status == QMediaPlayer.MediaStatus.InvalidMedia:
            self._fail()
        elif status == QMediaPlayer.MediaStatus.LoadedMedia and not self._started:
            if player.duration() > 0:
                self._end_ms = min(player.duration(), self._end_ms)
            if self._end_ms <= self._start_ms or not player.hasVideo():
                self._fail()
                return
            self._started = True
            target = min(self._target_ms, self._end_ms - 1)
            self._initial_pass = target != self._start_ms
            self._seek(player, target)
        elif status == QMediaPlayer.MediaStatus.EndOfMedia and self._started and not self._following:
            self._queue_loop(player)

    def _seek(self, player: QMediaPlayer, target: int) -> None:
        if player is not self._player:
            return
        self._target_ms = target
        self._loop_pending = self._got_frame = False
        self._last_pts = -1
        self._pass_at = time.monotonic()
        self._watchdog.start(4000)
        if self._following and not self._playing:
            # Paused mode still asks the backend to decode a video sample when seeking.
            player.pause()
            player.setPosition(target)
        else:
            player.setPosition(target)
            player.play()

    def _queue_loop(self, player: QMediaPlayer) -> None:
        if self._loop_pending:
            return
        if not self._got_frame and not self._initial_pass:
            # There was no presentable sample inside the interval, even when read from its beginning.
            self._fail()
            return
        self._initial_pass = False
        self._loop_pending = True
        # Let the backend finish its end-of-stream notification before seeking on the same source.
        delay = max(0, round((self._pass_at + 0.04 - time.monotonic()) * 1000))
        QTimer.singleShot(delay, self, lambda: self._seek(player, self._start_ms))

    def _frame(self, player: QMediaPlayer, frame: QVideoFrame) -> None:
        if player is not self._player or not self._started or self._loop_pending or not frame.isValid():
            return
        if frame.startTime() < 0:
            return
        pts = frame.startTime() // 1000
        # A paused seek can return the actual frame straddling a non-frame-aligned target.
        if self._following:
            # FFmpeg returns the preceding sample on an exact paused-frame boundary.
            if frame.endTime() > 0 and frame.endTime() // 1000 < self._target_ms:
                return
            if not self._playing and pts > self._target_ms + 150:
                return
        elif pts < self._target_ms:
            return
        if pts <= self._last_pts:
            return
        if pts >= self._end_ms:
            if not self._following:
                self._queue_loop(player)
            return
        now = time.monotonic()
        self._last_pts = pts
        if self._got_frame and now - self._last_image_at < 1 / 30 - 0.002:
            return
        image = frame.toImage()
        if image.isNull():
            return
        self._got_frame = True
        self._last_image_at = now
        if self._following and not self._playing:
            self._watchdog.stop()
        else:
            self._watchdog.start(4000)
        self.image = image
        self.position_ms = pts
        self.frame_ready.emit(image, pts)
