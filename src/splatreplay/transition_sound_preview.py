"""Play a single local sample of the selected transition cue."""
from io import BytesIO
import tempfile
import wave

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QPushButton

from .native_scene_assets import FRAMES, SCENE_FPS
from .native_transition_assets import movie_samples, theme_directory
from .player_icons import icon
from .ui_theme import theme_colors, watch_theme
from .voice_bank import choose_voice, prepare_voice_bank


class TransitionSoundPreview(QPushButton):
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.setAccessibleName("试听转场音效")
        self.setToolTip("用当前音量在本机试听一次")
        self.setAutoDefault(False)
        self._player = None
        self._buffer = None
        self._voice_cache = None
        self._theme = watch_theme(self, self._update_icon)

    def _update_icon(self):
        colors = theme_colors()
        self.setIcon(icon("volume", color=colors["text"], disabled_color=colors["disabled"]))

    def stop(self):
        if self._player is not None:
            self._player.stop()
            self._player.setSource(QUrl())
        if self._buffer is not None:
            self._buffer.deleteLater()
            self._buffer = None
        if self._voice_cache is not None:
            self._voice_cache.cleanup()
            self._voice_cache = None

    def hideEvent(self, event):
        self.stop()
        super().hideEvent(event)

    def _player_error(self, _error, _message):
        self.failed.emit("无法试听这个音效，请检查本机音频输出或重新导入素材。")

    def play(self, mode, volume, theme, *, pack_clips, voice_folder):
        self.stop()
        if not self._player:
            self._audio = QAudioOutput(self)
            self._player = QMediaPlayer(self)
            self._player.setAudioOutput(self._audio)
            self._player.setLoops(1)
            self._player.errorOccurred.connect(self._player_error)
        self._audio.setVolume(volume)
        try:
            if mode == "builtin":
                intro = theme_directory(theme) / "intro.mov"
                samples = b"".join(movie_samples(intro, tracks={"soun"})["soun"])
                if not samples:
                    raise ValueError("内置转场缺少音轨")
                wav = BytesIO()
                with wave.open(wav, "wb") as out:
                    out.setparams((2, 2, 48000, 0, "NONE", ""))
                    out.writeframes(samples[:FRAMES["intro"] * 48000 // SCENE_FPS * 4])
                self._buffer = QBuffer(self)
                self._buffer.setData(QByteArray(wav.getvalue()))
                self._buffer.open(QIODevice.OpenModeFlag.ReadOnly)
                self._player.setSourceDevice(self._buffer, QUrl("transition-preview.wav"))
            else:
                clips = pack_clips
                if mode == "voices":
                    self._voice_cache = tempfile.TemporaryDirectory(prefix="splareplay-sound-preview-")
                    clips = prepare_voice_bank(voice_folder, self._voice_cache.name)
                self._player.setSource(QUrl.fromLocalFile(str(choose_voice(clips).path)))
        except (OSError, ValueError, KeyError, EOFError, StopIteration, wave.Error):
            self.stop()
            self.failed.emit("无法读取这个音效，请重新导入素材。")
            return
        self._player.play()
