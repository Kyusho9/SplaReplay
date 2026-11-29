"""Original ink artwork and build-time lossless PNG/PCM QuickTime muxer.

Runtime reads packaged movies only. Rebuild with --png-mov; no downloadable
encoder is needed. Audio is original deterministic procedural synthesis.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import wave
from dataclasses import dataclass
from pathlib import Path

from .visual_themes import DEFAULT_THEME, THEMES

ASSET_DIR = Path(__file__).parent / "assets" / "native_ink"
LABELS = {"intro": ("INK IT\nAGAIN!", "本局精选"), "next": ("ONE\nMORE!", "本局精选"),
          "return": ("GAME\nON!", "返回游戏"), "waiting": ("PICK A\nREPLAY", "选片中")}
KICKERS = {"intro": "REPLAY MODE", "next": "NEXT CLIP", "return": "BACK TO BATTLE",
           "waiting": "REPLAY SELECT"}


@dataclass(frozen=True)
class NativeClip:
    path: Path
    width: int
    height: int
    duration_ms: float
    frame_count: int
    fps: int
    cover_ready_ms: int
    opaque_start_ms: int
    opaque_last_ms: int


def load_assets(directory: Path = ASSET_DIR) -> dict[str, NativeClip]:
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if (manifest.get("schema") != 2 or manifest.get("codec") != "png"
            or manifest.get("pixel_format") != "rgba" or manifest.get("audio_codec") != "pcm_s16le"):
        raise ValueError("原生墨汁动画清单无效")
    result = {}
    for kind in LABELS:
        entry = manifest["clips"][kind]
        waiting = kind == "waiting"
        path = directory / ("waiting-silent.mov" if waiting else f"{kind}.mov")
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            raise ValueError(f"原生墨汁动画缺失或损坏：{path.name}")
        has_transition_cue = not waiting
        count = 120 if waiting else 79
        if (entry["width"] != 1280 or entry["height"] != 720 or entry["fps"] != 30
                or entry["frame_count"] != count
                or entry["cover_ready_ms"] != {"intro": 1200, "next": 1100, "return": 600, "waiting": 0}[kind]
                or entry["opaque_start_ms"] != (0 if waiting else 200)
                or entry["opaque_last_ms"] != (3966 if waiting else 2400)
                or entry["first_alpha_min_max"] != ([255, 255] if waiting else [0, 0])
                or entry["last_alpha_min_max"] != ([255, 255] if waiting else [0, 0])
                or entry["opaque_plateau_alpha_min_max"] != [255, 255]
                or entry["audio"] is not has_transition_cue):
            raise ValueError("原生墨汁动画尺寸、帧率或不透明区间无效")
        result[kind] = NativeClip(path.resolve(), 1280, 720, count * 1000 / 30, count, 30,
                                 entry["cover_ready_ms"], entry["opaque_start_ms"], entry["opaque_last_ms"])
    return result


def theme_directory(theme_id: str = DEFAULT_THEME, directory: Path = ASSET_DIR) -> Path:
    if theme_id not in THEMES:
        raise ValueError("未知墨汁配色")
    return directory if theme_id == DEFAULT_THEME else directory / theme_id


def _theme_manifest(theme_id: str, directory: Path) -> tuple[Path, dict]:
    location = theme_directory(theme_id, directory)
    manifest = json.loads((location / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("theme") != theme_id or manifest.get("palette") != THEMES[theme_id]:
        raise ValueError("原生墨汁动画配色清单无效")
    return location, manifest


def load_theme_assets(theme_id: str = DEFAULT_THEME, directory: Path = ASSET_DIR) -> dict[str, NativeClip]:
    location, _ = _theme_manifest(theme_id, directory)
    return load_assets(location)


def load_badge(theme_id: str = DEFAULT_THEME, directory: Path = ASSET_DIR) -> Path:
    location, manifest = _theme_manifest(theme_id, directory)
    entry = manifest.get("badge", {})
    path = location / "badge.png"
    if (entry.get("width") != 320 or entry.get("height") != 160
            or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != entry.get("sha256")):
        raise ValueError("回放角标缺失或损坏")
    return path.resolve()


def _atoms(blob, start=0, end=None):
    end = len(blob) if end is None else end
    while start < end:
        size, kind = struct.unpack_from(">I4s", blob, start)
        if size < 8 or start + size > end:
            raise ValueError("无效 QuickTime atom")
        yield kind, start + 8, start + size
        start += size


def movie_samples(path: Path, *, tracks=None) -> dict[str, list[bytes]]:
    """Read the packaged movie's sample tables, optionally skipping whole tracks."""
    blob = path.read_bytes()
    moov = next((a, b) for k, a, b in _atoms(blob) if k == b"moov")
    result = {}
    for kind, a, b in _atoms(blob, *moov):
        if kind != b"trak":
            continue
        mdia = next((a, b) for k, a, b in _atoms(blob, a, b) if k == b"mdia")
        children = {k: (a, b) for k, a, b in _atoms(blob, *mdia)}
        handler = blob[children[b"hdlr"][0] + 8:children[b"hdlr"][0] + 12].decode("ascii")
        if tracks is not None and handler not in tracks:
            continue
        stbl = next((a, b) for k, a, b in _atoms(blob, *children[b"minf"]) if k == b"stbl")
        table = {k: (a, b) for k, a, b in _atoms(blob, *stbl)}
        fixed, count = struct.unpack_from(">II", blob, table[b"stsz"][0] + 4)
        sizes = ([fixed] * count if fixed else
                 struct.unpack_from(">" + "I" * count, blob, table[b"stsz"][0] + 12))
        offsets = table[b"stco"][0] + 4
        chunk_count = struct.unpack_from(">I", blob, offsets)[0]
        mapping = table[b"stsc"][0] + 4
        mapping_count = struct.unpack_from(">I", blob, mapping)[0]
        runs = list(struct.iter_unpack(">III", blob[mapping + 4:mapping + 4 + 12 * mapping_count]))
        samples = []
        for (first, per_chunk, _), (end, _, _) in zip(runs, runs[1:] + [(chunk_count + 1, 0, 0)]):
            for chunk in range(first, end):
                offset = struct.unpack_from(">I", blob, offsets + 4 * chunk)[0]
                for size in sizes[len(samples):len(samples) + per_chunk]:
                    samples.append(blob[offset:offset + size])
                    offset += size
        if len(samples) != count:
            raise ValueError("QuickTime 样本数量不匹配")
        result[handler] = samples
    return result


def _video_chunks(samples, offset):
    """Give each frame its own chunk entry while sharing identical PNG bytes."""
    positions, chunks, known = [], [], {}
    for sample in samples:
        if sample not in known:
            known[sample] = offset
            offset += len(sample)
            chunks.append(sample)
        positions.append(known[sample])
    return b"".join(chunks), positions


def splash_audio(frame_count=79, fps=30, rate=48000):
    """Short wet impact: filtered noise, descending bubbles, then exact silence."""
    import numpy as np
    count = frame_count * rate // fps
    audio = np.zeros(count, np.float64)
    rng = np.random.default_rng(7303)
    duration = .30
    t = np.arange(round(duration * rate)) / rate
    noise = rng.normal(0, 1, len(t))
    soft = np.convolve(noise, np.ones(11) / 11, mode="same")
    hiss = noise - np.convolve(noise, np.ones(39) / 39, mode="same")
    envelope = (1 - np.exp(-t * 180)) * np.exp(-t * 19) * np.maximum(0, 1 - t / duration) ** 2
    impact = (.65 * soft + .09 * hiss + .20 * np.sin(2 * np.pi * (180 * t - 140 * t * t))) * envelope
    for delay, tone in ((.035, 870), (.073, 650), (.112, 1180), (.166, 790)):
        u = np.maximum(0, t - delay)
        impact += .09 * np.sin(2 * np.pi * (tone * u - 500 * u * u)) * np.exp(-u * 75) * (t >= delay)
    impact *= .56 / max(.001, np.max(np.abs(impact)))
    # Late enough for the first fresh native progress check to unmute; the
    # complete cue ends before every opaque seek/reveal target.
    offset = round(.40 * rate)
    audio[offset:offset + len(impact)] = impact
    stereo = np.column_stack((audio, np.roll(audio, 17) * .94))
    return np.rint(np.clip(stereo, -1, 1) * 32767).astype("<i2")


def _write_png_samples(path: Path, samples, width: int, height: int, fps: int, audio=None):
    """Original lossless PNG MOV muxer with optional one-chunk stereo PCM."""
    import numpy as np

    def atom(kind, body):
        return struct.pack(">I4s", len(body) + 8, kind.encode("ascii")) + body

    def ints(*values):
        return struct.pack(">" + "I" * len(values), *values)

    count = len(samples)
    matrix = ints(0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
    ftyp = atom("ftyp", b"qt  " + ints(0) + b"qt  ")
    mvhd = atom("mvhd", ints(0, 0, 0, fps, count, 0x10000)
                + struct.pack(">H", 0x100) + b"\0" * 10 + matrix + b"\0" * 24 + ints(3 if audio is not None else 2))
    dinf = atom("dinf", atom("dref", ints(0, 1) + atom("url ", ints(1))))

    def track(track_id, handler, sample_entry, scale, duration, sample_sizes, offsets, fixed_size=0):
        is_audio = handler == "soun"
        tkhd = atom("tkhd", ints(7, 0, 0, track_id, 0, count) + b"\0" * 12
                    + struct.pack(">HH", 0x100 if is_audio else 0, 0) + matrix
                    + ints(0 if is_audio else width << 16, 0 if is_audio else height << 16))
        mdhd = atom("mdhd", ints(0, 0, 0, scale, duration) + struct.pack(">HH", 0x55c4, 0))
        hdlr = atom("hdlr", ints(0, 0) + handler.encode("ascii") + b"\0" * 12 + b"SplaReplay Original\0")
        media_header = atom("smhd", ints(0) + b"\0" * 4) if is_audio else atom("vmhd", ints(1) + b"\0" * 8)
        n = duration if is_audio else len(sample_sizes)
        stsd = atom("stsd", ints(0, 1) + sample_entry)
        stts = atom("stts", ints(0, 1, n, 1))
        stsc = atom("stsc", ints(0, 1, 1, n if is_audio else 1, 1))
        stsz = atom("stsz", ints(0, fixed_size, n, *(sample_sizes if not fixed_size else ())))
        stco = atom("stco", ints(0, len(offsets), *offsets))
        stbl = atom("stbl", stsd + stts + stsc + stsz + stco)
        return atom("trak", tkhd + atom("mdia", mdhd + hdlr + atom("minf", media_header + dinf + stbl)))

    name = b"SplaReplay RGBA PNG"
    entry = struct.pack(">6sHHH4sIIHHIIIH32sHh", b"\0" * 6, 1, 0, 0, b"\0" * 4, 0, 0,
                        width, height, 72 << 16, 72 << 16, 0, 1,
                        bytes([len(name)]) + name + b"\0" * (31 - len(name)), 32, -1)
    video_data, positions = _video_chunks(samples, len(ftyp) + 8)
    video = track(1, "vide", atom("png ", entry), fps, count,
                  [len(s) for s in samples], positions)
    sound, audio_data = b"", b""
    if audio is not None:
        if audio.shape != (count * 48000 // fps, 2) or audio.dtype != np.dtype("<i2"):
            raise ValueError("原生转场画面与声音长度不匹配")
        audio_data = audio.tobytes()
        entry = struct.pack(">6sHHHIHHHHI", b"\0" * 6, 1, 0, 0, 0, 2, 16, 0, 0, 48000 << 16)
        sound = track(2, "soun", atom("sowt", entry), 48000, len(audio), (),
                      [len(ftyp) + 8 + len(video_data)], fixed_size=4)
    path.write_bytes(ftyp + atom("mdat", video_data + audio_data) + atom("moov", mvhd + video + sound))


def _png_mov(path: Path, frames, width: int, height: int, fps: int, audio=None):
    import cv2
    import numpy as np

    samples = []
    for frame in frames:
        ok, png = cv2.imencode(".png", frame[:, :, [2, 1, 0, 3]], [cv2.IMWRITE_PNG_COMPRESSION, 3])
        if not ok:
            raise ValueError("PNG 动画帧编码失败")
        samples.append(png.tobytes())
    _write_png_samples(path, samples, width, height, fps, audio)
    actual = movie_samples(path)
    assert len(actual["vide"]) == len(frames)
    count = len(samples)
    if audio is not None:
        assert b"".join(actual["soun"]) == audio.tobytes()
    decoded = []
    for sample in actual["vide"]:
        rgba = cv2.imdecode(np.frombuffer(sample, np.uint8), cv2.IMREAD_UNCHANGED)
        assert rgba is not None and rgba.shape == (height, width, 4)
        decoded.append(rgba[:, :, [2, 1, 0, 3]])
    capture = cv2.VideoCapture(str(path))
    assert capture.isOpened() and round(capture.get(cv2.CAP_PROP_FPS)) == fps
    assert round(capture.get(cv2.CAP_PROP_FRAME_COUNT)) == count
    for expected in frames:
        ok, bgr = capture.read()
        assert ok and np.array_equal(bgr, expected[:, :, [2, 1, 0]])
    assert not capture.read()[0]
    capture.release()
    return np.stack(decoded)


def draw_frame(kind, progress=1.0, *, loop_phase=0.0, departure=False, theme_id=DEFAULT_THEME):
    """The first concept: nine rounded ink drops, clean ink and italic sticker type.

    The final purple drop grows across the entire frame, exactly as the original
    CSS concept. Lime appears between the drops during entry/exit, not as extra
    decoration behind the fully readable title.
    """
    import numpy as np
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath

    width, height = 1280, 720
    picture = QImage(width, height, QImage.Format_RGBA8888)
    picture.fill(Qt.transparent)
    if progress <= 0:
        return np.frombuffer(picture.bits(), np.uint8).reshape(height, width, 4).copy()
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    palette = THEMES[theme_id]
    purple, lime, cream, shadow = (palette[key] for key in ("ink", "accent", "cream", "shadow"))
    loop_phase %= math.tau

    def drop():
        # CSS border-radius:42% 58% 66% 34% / 56% 40% 60% 44%.
        # Elliptical corner quarters make a smooth, asymmetric liquid silhouette.
        w = 512.
        k = .5522847498
        tl, tr, br, bl = (.42*w, .56*w), (.58*w, .40*w), (.66*w, .60*w), (.34*w, .44*w)
        path = QPainterPath()
        path.moveTo(tl[0], 0)
        path.lineTo(w-tr[0], 0)
        path.cubicTo(w-tr[0]+tr[0]*k, 0, w, tr[1]*(1-k), w, tr[1])
        path.lineTo(w, w-br[1])
        path.cubicTo(w, w-br[1]+br[1]*k, w-br[0]*(1-k), w, w-br[0], w)
        path.lineTo(bl[0], w)
        path.cubicTo(bl[0]*(1-k), w, 0, w-bl[1]*(1-k), 0, w-bl[1])
        path.lineTo(0, tl[1])
        path.cubicTo(0, tl[1]*(1-k), tl[0]*(1-k), 0, tl[0], 0)
        path.closeSubpath()
        return path

    if progress >= 1:
        painter.fillRect(picture.rect(), QColor(purple))
        if kind == "waiting":
            # Small floating ink flecks frame the title without competing with it.
            shape = drop()
            for x, y, scale, phase in ((196, 489, .065, 0), (223, 523, .031, .8),
                                       (1081, 173, .073, 2.1), (1116, 209, .033, 3.2)):
                painter.save()
                painter.translate(x + math.sin(loop_phase + phase)*4,
                                  y + math.cos(loop_phase + phase)*6)
                painter.rotate(math.sin(loop_phase + phase)*7)
                painter.scale(scale, scale)
                painter.translate(-256, -256)
                painter.setBrush(QColor(lime))
                painter.drawPath(shape)
                painter.restore()
            painter.setBrush(QColor(cream))
            for index in range(3):
                y = 660 + math.sin(loop_phase + index*.75)*3
                painter.drawEllipse(QRectF(620 + index*20 - 3, y - 3, 6, 6))
    else:
        shape = drop()
        blobs = [(-.18, -.26, purple, 0), (.14, .04, lime, .04), (.60, .38, purple, .08),
                 (0, .59, purple, .05), (.70, -.30, lime, .10), (.33, -.11, purple, 0),
                 (.46, .57, purple, .02), (-.20, .30, lime, .02), (.24, .10, purple, 0)]
        # Growing nine 512px drops with an ease-out curve previously covered
        # 98.8% of the screen at the very first 33ms frame. Start smaller so
        # the silhouette expands across the whole entrance interval.
        ease = progress**2.2
        for x, y, color, shift in blobs:
            painter.save()
            if departure:
                painter.translate(x*width + 256 + (1-progress)*2304,
                                  y*height + 256 - (1-progress)*409.6)
                painter.scale(4, 4)
            else:
                painter.translate(x*width + 256 - shift*512*(1-ease),
                                  y*height + 256 + 128*(1-ease))
                painter.scale(4*ease, 4*ease)
            painter.translate(-256, -256)
            painter.setBrush(QColor(color))
            painter.drawPath(shape)
            painter.restore()
    if progress > 0:
        painter.save()
        outgoing = 1-progress if departure else 0
        incoming = 0 if departure else 1-progress
        painter.setOpacity(max(0., 1-outgoing*1.8))
        painter.translate(640 + outgoing*1088,
                          352 + incoming*18 + (math.sin(loop_phase)*3 if kind == "waiting" else 0))
        painter.rotate(-5 + outgoing*12 - incoming*4)
        painter.scale(1-incoming*.04, 1-incoming*.04)
        size = 172 if kind == "waiting" else 186
        font = QFont("Helvetica Neue")
        font.setPixelSize(size)
        font.setWeight(QFont.Black)
        font.setItalic(True)
        font.setLetterSpacing(QFont.AbsoluteSpacing, -size*.07)
        for index, line in enumerate(LABELS[kind][0].split("\n")):
            text = QPainterPath()
            text.addText(0, 0, font, line)
            bounds = text.boundingRect()
            text.translate(-bounds.center().x(), -bounds.center().y() - 65 + index*152)
            painter.setBrush(QColor(shadow))
            painter.drawPath(text.translated(8, 10))
            painter.setBrush(QColor(cream))
            painter.drawPath(text)
        kicker = QFont("Helvetica Neue")
        kicker.setPixelSize(25)
        kicker.setWeight(QFont.Bold)
        kicker.setLetterSpacing(QFont.AbsoluteSpacing, 4.5)
        painter.setFont(kicker)
        painter.setPen(QColor(cream))
        painter.drawText(QRectF(-420, -183, 840, 38), Qt.AlignCenter, KICKERS[kind])
        painter.save()
        painter.translate(math.sin(loop_phase)*3 if kind == "waiting" else 0, 204)
        painter.rotate(10 + (math.sin(loop_phase)*1.6 if kind == "waiting" else 0))
        painter.setPen(Qt.NoPen)
        painter.fillRect(QRectF(-114+6, -25+8, 228, 50), QColor("#211828"))
        painter.fillRect(QRectF(-114, -25, 228, 50), QColor(lime))
        chinese = QFont("PingFang SC")
        chinese.setPixelSize(29)
        chinese.setWeight(QFont.Bold)
        painter.setFont(chinese)
        painter.setPen(QColor("#211828"))
        painter.drawText(QRectF(-114, -26, 228, 50), Qt.AlignCenter, ("" if kind in {"intro", "next"} else LABELS[kind][1]))
        painter.restore()
        painter.restore()
    painter.end()
    rgba = np.frombuffer(picture.bits(), np.uint8).reshape(height, width, 4).copy()
    if progress < 1:
        # Fade the completed layer once. Fading each overlapping drop while
        # painting would accumulate back to opaque and recreate the hard cut.
        opacity = progress*progress*(3-2*progress)
        rgba[:, :, 3] = np.rint(rgba[:, :, 3].astype(np.float32)*opacity).astype(np.uint8)
    return rgba


def draw_caption(text, theme_id=DEFAULT_THEME):
    import numpy as np
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter
    picture = QImage(1280, 720, QImage.Format_RGBA8888)
    picture.fill(Qt.transparent)
    p = QPainter(picture)
    p.setRenderHint(QPainter.Antialiasing)
    p.translate(640, 352)
    p.rotate(-5)
    p.translate(0, 204)
    p.rotate(10)
    font = QFont("PingFang SC")
    font.setPixelSize(29)
    font.setWeight(QFont.Bold)
    width = max(228., QFontMetricsF(font).horizontalAdvance(text) + 40)
    p.fillRect(QRectF(-width/2+6, -25+8, width, 50), QColor("#211828"))
    p.fillRect(QRectF(-width/2, -25, width, 50), QColor(THEMES[theme_id]["accent"]))
    p.setFont(font)
    p.setPen(QColor("#211828"))
    p.drawText(QRectF(-width/2, -26, width, 50), Qt.AlignCenter, text)
    p.end()
    return np.frombuffer(picture.bits(), np.uint8).reshape(720, 1280, 4).copy()


def draw_badge(theme_id=DEFAULT_THEME):
    """Transparent original italic wordmark, readable over either ink team."""
    import numpy as np
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath

    palette = THEMES[theme_id]
    picture = QImage(320, 160, QImage.Format_RGBA8888)
    picture.fill(Qt.transparent)
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    font = QFont("Helvetica Neue")
    font.setPixelSize(74)
    font.setWeight(QFont.Black)
    font.setItalic(True)
    font.setLetterSpacing(QFont.AbsoluteSpacing, -5.2)
    for index, line in enumerate(("SPLA", "REPLAY")):
        text = QPainterPath()
        text.addText(0, 0, font, line)
        bounds = text.boundingRect()
        text.translate(14-bounds.left(), 16 + index*64-bounds.top())
        painter.setBrush(QColor(palette["shadow"]))
        painter.drawPath(text.translated(5, 7))
        painter.setBrush(QColor(palette["cream"]))
        painter.drawPath(text)
    painter.end()
    return np.frombuffer(picture.bits(), np.uint8).reshape(160, 320, 4).copy()


def build_silent_waiting(target: Path, frames) -> None:
    """The waiting loop is opaque, so lossless RGB needs no alpha or audio track."""
    import subprocess
    from imageio_ffmpeg import get_ffmpeg_exe

    height, width = frames[0].shape[:2]
    command = [get_ffmpeg_exe(), "-nostdin", "-loglevel", "error", "-y",
               "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{width}x{height}", "-r", "30",
               "-i", "pipe:0", "-an", "-c:v", "libx264rgb", "-crf", "0", "-preset", "medium",
               "-pix_fmt", "bgr24", "-movflags", "+faststart", str(target)]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
        with encoder.stdin:
            for frame in frames:
                encoder.stdin.write(frame.tobytes())
        if encoder.wait():
            raise subprocess.CalledProcessError(encoder.returncode, command)


def generate(ffmpeg: str | None = None, directory: Path = ASSET_DIR, *, native_codec: str | None = None,
             png_mov: bool = True, theme_id: str = DEFAULT_THEME) -> dict:
    import numpy as np
    from PySide6.QtGui import QGuiApplication, QImage
    application = QGuiApplication.instance() or QGuiApplication([])
    assert application is not None
    if ffmpeg or native_codec or not png_mov:
        raise ValueError("新版带音效动画请使用 --png-mov 原创无外部编码器构建")
    root = directory
    directory = theme_directory(theme_id, root)
    directory.mkdir(parents=True, exist_ok=True)
    audio = splash_audio()
    with wave.open(str(directory / "splash.wav"), "wb") as output:
        output.setnchannels(2)
        output.setsampwidth(2)
        output.setframerate(48000)
        output.writeframes(audio.tobytes())
    manifest = {"schema": 2, "codec": "png", "fourcc": "png ", "pixel_format": "rgba",
                "theme": theme_id, "palette": THEMES[theme_id],
                "audio_codec": "pcm_s16le", "audio_rate": 48000, "audio_channels": 2,
                "artwork": "Original nine rounded ink blobs and tilted two-line lettering restored from the first SplaReplay ink concept",
                "audio_provenance": "Original filtered-noise impact and descending bubble synthesis for transition cues",
                "build_tool": "Original Python QuickTime muxer + OpenCV PNG; no runtime encoder dependency", "clips": {}}
    for kind in LABELS:
        full = draw_frame(kind, theme_id=theme_id)
        waiting = kind == "waiting"
        if waiting:
            frames = [draw_frame(kind, loop_phase=index / 119 * math.tau, theme_id=theme_id) for index in range(120)]
            path = directory / "waiting-silent.mov"
            build_silent_waiting(path, frames)
            values = np.stack(frames)
        else:
            frames = [draw_frame(kind, index / 6, theme_id=theme_id) for index in range(6)] + [full] * 67
            for index in range(1, 7):
                # The first concept sweeps the same nine enlarged drops toward
                # the upper right; the final sample is entirely transparent.
                frames.append(draw_frame(kind, 1-index/6, departure=True, theme_id=theme_id))
            path = directory / f"{kind}.mov"
            values = _png_mov(path, frames, 1280, 720, 30, audio)
        assert np.all(values[:, :, :, 3] == 255) if waiting else np.all(values[6:73, :, :, 3] == 255)
        if not waiting:
            assert not values[0].any() and not values[-1].any()
            assert np.array_equal(values[6], values[72])
        else:
            assert np.array_equal(values[0], values[-1])
        hold = {"intro": 1000, "next": 900, "return": 400, "waiting": 0}[kind]
        manifest["clips"][kind] = {"width": 1280, "height": 720, "fps": 30, "frame_count": len(frames),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "audio": not waiting,
            "audio_cue_start_ms": 400 if not waiting else None, "audio_cue_end_ms": 701 if not waiting else None,
            "first_alpha_min_max": [int(values[0, :, :, 3].min()), int(values[0, :, :, 3].max())],
            "last_alpha_min_max": [int(values[-1, :, :, 3].min()), int(values[-1, :, :, 3].max())],
            "cover_ready_ms": 0 if waiting else 200 + hold, "opaque_start_ms": 0 if waiting else 200,
            "opaque_last_ms": 3966 if waiting else 2400, "opaque_plateau_alpha_min_max": [255, 255],
            "full_title_hold_ms": hold, "opaque_seam_rgba_sha256": hashlib.sha256(full.tobytes()).hexdigest()}
        QImage(full.data, 1280, 720, 1280 * 4, QImage.Format_RGBA8888).save(str(directory / f"{kind}-opaque.png"))
        del values, frames
    entrance = [draw_frame("waiting", index/9, theme_id=theme_id) for index in range(9)]
    entrance += [draw_frame("waiting", theme_id=theme_id)] * 51
    entrance_path = directory / "waiting-entry.mov"
    _png_mov(entrance_path, entrance, 1280, 720, 30, splash_audio(60))
    manifest["waiting_entrance"] = {"file": entrance_path.name,
        "sha256": hashlib.sha256(entrance_path.read_bytes()).hexdigest(), "duration_ms": 2000,
        "opaque_start_ms": 300, "ready_ms": 800}
    del entrance
    from .replay_phrases import PHRASES
    captions = {}
    for group, phrases in PHRASES.items():
        for index, phrase in enumerate(phrases):
            frame = draw_caption(phrase, theme_id)
            name = f"caption-{group}-{index}.png"
            caption_path = directory / name
            assert QImage(frame.data, 1280, 720, 1280 * 4, QImage.Format_RGBA8888).save(str(caption_path))
            captions[phrase] = {"file": name, "sha256": hashlib.sha256(caption_path.read_bytes()).hexdigest()}
    manifest["captions"] = captions
    badge = draw_badge(theme_id)
    badge_path = directory / "badge.png"
    assert QImage(badge.data, 320, 160, 320 * 4, QImage.Format_RGBA8888).save(str(badge_path))
    manifest["badge"] = {"width": 320, "height": 160,
                         "sha256": hashlib.sha256(badge_path.read_bytes()).hexdigest()}
    (directory / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    load_theme_assets(theme_id, root)
    load_badge(theme_id, root)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Rebuild packaged original alpha ink movies with optional PCM sound")
    parser.add_argument("--png-mov", action="store_true")
    parser.add_argument("--output", type=Path, default=ASSET_DIR)
    parser.add_argument("--theme", choices=list(THEMES), default=DEFAULT_THEME)
    parser.add_argument("--all-themes", action="store_true")
    args = parser.parse_args()
    for theme_id in THEMES if args.all_themes else [args.theme]:
        result = generate(directory=args.output, theme_id=theme_id)
        print(json.dumps({"theme": theme_id, "frames": {kind: clip["frame_count"]
                         for kind, clip in result["clips"].items()}}), flush=True)
