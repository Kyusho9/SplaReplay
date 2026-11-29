"""Compact, local Stinger movies derived from the shipped ink artwork.

All variants are prepared before replay control starts. Repeated plateau frames
reference the same PNG chunk, so the caption bank does not duplicate a full
movie per video frame. No font renderer or encoder runs during a transition.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import struct
import tempfile

import cv2
import numpy as np

from .image_files import read_image
from .native_transition_assets import _video_chunks, load_theme_assets, movie_samples, theme_directory
from .replay_phrases import PHRASES
from .visual_themes import THEMES
from .voice_bank import effective_sound_mode

SCHEMA = 1
SCENE_FPS = 30
SCENE_EDGE_FRAMES = 6
FRAMES = {"intro": 55, "return": 37, "return_short": 18}
POINTS = {"intro": 1000, "return": 600, "return_short": 300}


def _atom(kind, value):
    return struct.pack(">I4s", len(value)+8, kind.encode("ascii"))+value


def _ints(*values):
    return struct.pack(">"+"I"*len(values), *values)


def write_movie(path, samples, audio, width=1280, height=720, fps=SCENE_FPS):
    """Write independent RGBA PNG samples, sharing duplicate chunk offsets."""
    count = len(samples)
    if not count or audio.shape != (count*48000//fps, 2) or audio.dtype != np.dtype("<i2"):
        raise ValueError("原生转场画面与声音长度不匹配")
    matrix = _ints(0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
    ftyp = _atom("ftyp", b"qt  "+_ints(0)+b"qt  ")
    video_data, positions = _video_chunks(samples, len(ftyp) + 8)
    audio_data = audio.tobytes()
    mvhd = _atom("mvhd", _ints(0, 0, 0, fps, count, 0x10000)+struct.pack(">H", 0x100)
                 +b"\0"*10+matrix+b"\0"*24+_ints(3))
    dinf = _atom("dinf", _atom("dref", _ints(0, 1)+_atom("url ", _ints(1))))

    def track(track_id, handler, entry, scale, duration, sizes, offsets, fixed=0):
        sound = handler == "soun"
        tkhd = _atom("tkhd", _ints(7, 0, 0, track_id, 0, count)+b"\0"*12
                    +struct.pack(">HH", 0x100 if sound else 0, 0)+matrix
                    +_ints(0 if sound else width << 16, 0 if sound else height << 16))
        mdhd = _atom("mdhd", _ints(0, 0, 0, scale, duration)+struct.pack(">HH", 0x55c4, 0))
        hdlr = _atom("hdlr", _ints(0, 0)+handler.encode("ascii")+b"\0"*12+b"SplaReplay Stinger\0")
        header = _atom("smhd", _ints(0)+b"\0"*4) if sound else _atom("vmhd", _ints(1)+b"\0"*8)
        n = duration if sound else len(sizes)
        stbl = _atom("stbl", _atom("stsd", _ints(0, 1)+entry)
                     +_atom("stts", _ints(0, 1, n, 1))
                     +_atom("stsc", _ints(0, 1, 1, n if sound else 1, 1))
                     +_atom("stsz", _ints(0, fixed, n, *(sizes if not fixed else ())))
                     +_atom("stco", _ints(0, len(offsets), *offsets)))
        return _atom("trak", tkhd+_atom("mdia", mdhd+hdlr+_atom("minf", header+dinf+stbl)))

    name = b"SplaReplay RGBA PNG"
    entry = struct.pack(">6sHHH4sIIHHIIIH32sHh", b"\0"*6, 1, 0, 0, b"\0"*4, 0, 0,
                        width, height, 72 << 16, 72 << 16, 0, 1,
                        bytes([len(name)])+name+b"\0"*(31-len(name)), 32, -1)
    video = track(1, "vide", _atom("png ", entry), fps, count, [len(s) for s in samples], positions)
    entry = struct.pack(">6sHHHIHHHHI", b"\0"*6, 1, 0, 0, 0, 2, 16, 0, 0, 48000 << 16)
    sound = track(2, "soun", _atom("sowt", entry), 48000, len(audio), (), [len(ftyp)+8+len(video_data)], 4)
    path.write_bytes(ftyp+_atom("mdat", video_data+audio_data)+_atom("moov", mvhd+video+sound))


def _caption_sample(sample, path):
    base = cv2.imdecode(np.frombuffer(sample, np.uint8), cv2.IMREAD_UNCHANGED)
    caption = read_image(str(path), cv2.IMREAD_UNCHANGED)
    if base is None or caption is None or base.shape != (720, 1280, 4) or caption.shape != base.shape:
        raise ValueError("原生转场字幕或底图无效")
    if not np.all(base[:, :, 3] == 255):
        raise ValueError("原生转场标题底图没有完全遮住画面")
    alpha = caption[:, :, 3:4].astype(np.float32)/255
    base[:, :, :3] = np.rint(caption[:, :, :3]*alpha+base[:, :, :3]*(1-alpha)).astype(np.uint8)
    ok, result = cv2.imencode(".png", base, [cv2.IMWRITE_PNG_COMPRESSION, 6])
    if not ok:
        raise ValueError("原生转场字幕合成失败")
    return result.tobytes()


class StingerAssets:
    def __init__(self, cfg):
        self.cfg = cfg
        self.directory = cfg.path(cfg.data_dir).resolve()/"native-stingers"
        self.assets = {}

    def prepare(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        if self.directory.is_symlink():
            raise ValueError("原生转场缓存目录不能是链接")
        manifest_path = self.directory/"manifest.json"
        try:
            previous = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = {}
        if not isinstance(previous, dict) or not isinstance(previous.get("files", {}), dict):
            previous = {}
        gain = (max(0., min(1., float(self.cfg.transition_sound_volume)))
                if self.cfg.transition_sound_enabled and effective_sound_mode(self.cfg) == "builtin" else 0.)
        themes = THEMES if self.cfg.transition_color_mode == "random" else [self.cfg.transition_color_theme]
        records = {}
        phrases = tuple(text for values in PHRASES.values() for text in values)
        for theme in themes:
            clips = load_theme_assets(theme)
            root = theme_directory(theme)
            source_manifest = json.loads((root/"manifest.json").read_text(encoding="utf-8"))
            for kind in FRAMES:
                source_kind = "return" if kind == "return_short" else kind
                clip = clips[source_kind]
                contents = movie_samples(clip.path)
                original = contents["vide"]
                count = FRAMES[kind]
                sound = np.frombuffer(b"".join(contents["soun"]), dtype="<i2").reshape(-1, 2)
                sound = np.rint(sound[:count*48000//SCENE_FPS].astype(np.float32)*gain).astype("<i2")
                if kind == "return_short":
                    # The opening cue stays short too. Fade its final 20 ms
                    # instead of cutting a nonzero sample at the movie end.
                    tail = min(960, len(sound))
                    sound[-tail:] = np.rint(sound[-tail:].astype(np.float32)
                                            * np.linspace(1., 0., tail)[:, None]).astype("<i2")
                for phrase in phrases if kind == "intro" else (None,):
                    caption = source_manifest["captions"][phrase] if phrase else None
                    identity = {"schema": SCHEMA, "theme": theme, "kind": kind, "phrase": phrase,
                                "source": source_manifest["clips"][source_kind]["sha256"],
                                "caption": caption["sha256"] if caption else None, "gain": gain, "count": count}
                    key = hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
                    path = self.directory/(key+".mov")
                    record = previous.get("files", {}).get(path.name, {})
                    valid = (previous.get("schema") == SCHEMA and path.is_file() and not path.is_symlink()
                             and isinstance(record, dict)
                             and record.get("sha256") == hashlib.sha256(path.read_bytes()).hexdigest())
                    if not valid:
                        full = original[SCENE_EDGE_FRAMES]
                        if caption:
                            caption_path = root/caption["file"]
                            if caption_path.parent != root or hashlib.sha256(caption_path.read_bytes()).hexdigest() != caption["sha256"]:
                                raise ValueError("原生转场字幕缺失或损坏")
                            full = _caption_sample(full, caption_path)
                        samples = (original[:SCENE_EDGE_FRAMES] + [full] * (count - 2 * SCENE_EDGE_FRAMES)
                                   + original[-SCENE_EDGE_FRAMES:])
                        fd, temp_name = tempfile.mkstemp(prefix=".building-", suffix=".mov", dir=self.directory)
                        os.close(fd)
                        temp = Path(temp_name)
                        try:
                            write_movie(temp, samples, sound)
                            os.replace(temp, path)
                        finally:
                            temp.unlink(missing_ok=True)
                    entry = {"path": str(path), "duration_ms": count*1000/SCENE_FPS,
                             "transition_point_ms": POINTS[kind], "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
                    self.assets[theme, kind, phrase] = entry
                    records[path.name] = {k: v for k, v in entry.items() if k != "path"}
        # Only remove files named in our previous manifest, and only outside a
        # live guard session. Never scan/remove unrelated files from this dir.
        try:
            heartbeat = json.loads((self.directory.parent/"heartbeat.json").read_text(encoding="utf-8"))
            active = heartbeat.get("active") is not False
        except (OSError, ValueError, AttributeError):
            active = False
        if not active and previous.get("schema") == SCHEMA:
            for name in previous.get("files", {}):
                if name not in records and re.fullmatch(r"[0-9a-f]{64}\.mov", name):
                    path = self.directory/name
                    if not path.is_symlink():
                        path.unlink(missing_ok=True)
        else:
            records = {**previous.get("files", {}), **records}
        temp_manifest = self.directory/".manifest.tmp"
        temp_manifest.write_text(json.dumps({"schema": SCHEMA, "files": records}, ensure_ascii=False, indent=2), encoding="utf-8")
        temp_manifest.replace(manifest_path)
        return self.assets
