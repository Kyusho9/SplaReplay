"""Resolve packaged cues and optionally import a previously configured voice bank."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import hashlib
import io
import json
import math
import os
from pathlib import Path
import random
import stat
import tempfile
import wave

import numpy as np

CHARACTERS = ("SquidBoy", "SquidGirl", "OctoBoy", "OctoGirl")
CATEGORIES = ("Booyah", "ThisWay", "Special")
MAX_DURATION_MS = 1050
MAX_WAV_BYTES = 2 * 1024 * 1024
MAX_ENTRIES = 10000
PER_CHARACTER = 6


@dataclass(frozen=True)
class VoiceClip:
    path: Path
    source_path: Path
    duration_ms: float
    label: str
    category: str
    character: str


@dataclass(frozen=True)
class _Candidate:
    source: Path
    character: str
    category: str
    rate: int
    channels: int
    frames: bytes
    duration_ms: float
    audio_hash: str
    source_hash: str
    peak: float
    rms: float


def _read_candidate(path: Path, root: Path, character: str, category: str) -> _Candidate:
    # Reject symlink escapes and special files before opening any user audio.
    if path.is_symlink() or not path.resolve().is_relative_to(root):
        raise ValueError("语音文件不在所选目录内")
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not os.path.samestat(info, path.lstat()) or not stat.S_ISREG(info.st_mode) or not 44 <= info.st_size <= MAX_WAV_BYTES:
            raise ValueError("语音文件大小或类型不合适")
        raw = stream.read(MAX_WAV_BYTES + 1)
    if len(raw) > MAX_WAV_BYTES:
        raise ValueError("语音文件过大")
    # The source bank consists of ordinary WAV PCM. Do not load a general codec
    # or invoke a shell for files that happen to have a .wav suffix.
    with wave.open(io.BytesIO(raw), "rb") as reader:
        channels, width, rate = reader.getnchannels(), reader.getsampwidth(), reader.getframerate()
        count = reader.getnframes()
        if reader.getcomptype() != "NONE" or width != 2 or channels not in (1, 2) or not 8000 <= rate <= 96000:
            raise ValueError("需要单声道或双声道的 16 位 PCM WAV 语音")
        duration = count * 1000 / rate
        if not 150 <= duration <= MAX_DURATION_MS:
            raise ValueError("仅使用 0.15 至 1.05 秒的完整短语音")
        frames = reader.readframes(count)
        if len(frames) != count * channels * width:
            raise ValueError("语音 WAV 数据不完整")
    values = np.frombuffer(frames, dtype="<i2").astype(np.float64) / 32768
    peak = float(np.max(np.abs(values)))
    rms = float(math.sqrt(np.mean(values * values)))
    if peak < .02 or rms < .003:
        raise ValueError("语音没有足够的有效声音")
    # Include format in the deduplication key: equal bytes at different sample
    # rates would otherwise be treated as the same audible recording.
    digest = hashlib.sha256(f"{rate}:{channels}:".encode() + frames).hexdigest()
    return _Candidate(path.resolve(), character, category, rate, channels, frames, duration,
                      digest, hashlib.sha256(raw).hexdigest(), peak, rms)


def _select(candidates: list[_Candidate]) -> list[_Candidate]:
    groups = defaultdict(list)
    for item in candidates:
        groups[item.character, item.category].append(item)
    for items in groups.values():
        items.sort(key=lambda item: (abs(item.duration_ms - 600), str(item.source)))
    selected, hashes = [], set()
    for character in CHARACTERS:
        chosen = []
        # Aim for two Booyah / ThisWay / Special cues each. If one category has
        # too few short whole phrases, fill from the other approved categories.
        for category in CATEGORIES:
            for item in groups[character, category]:
                if item.audio_hash in hashes:
                    continue
                chosen.append(item)
                hashes.add(item.audio_hash)
                if sum(clip.category == category for clip in chosen) == 2:
                    break
        remaining = sorted((item for category in CATEGORIES for item in groups[character, category]),
                           key=lambda item: (abs(item.duration_ms - 600), str(item.source)))
        for item in remaining:
            if len(chosen) >= PER_CHARACTER:
                break
            if item.audio_hash not in hashes:
                chosen.append(item)
                hashes.add(item.audio_hash)
        selected.extend(chosen)
    return selected


def _atomic_write(path: Path, payload: bytes) -> None:
    if path.is_symlink():
        raise ValueError("语音缓存文件不能是符号链接")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".voice-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
        temporary.chmod(0o600)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def prepare_voice_bank(directory: str | Path, cache_dir: Path) -> list[VoiceClip]:
    """Validate and cache up to 24 whole short cues, evenly across characters.

    Missing/invalid audio is skipped, but at least two distinct usable cues are
    required. The manifest records sample duration, measured level and hashes;
    cached WAV samples are bit-for-bit identical to their source PCM.
    """
    if not str(directory).strip():
        raise ValueError("请先选择角色语音素材目录")
    root = Path(directory).expanduser().resolve()
    if not root.is_dir():
        raise ValueError("角色语音素材目录不存在")
    cache_dir = Path(cache_dir).expanduser()
    if cache_dir.is_symlink():
        raise ValueError("语音缓存目录不能是符号链接")
    cache_dir = cache_dir.resolve()
    if cache_dir.is_relative_to(root):
        raise ValueError("语音缓存必须放在素材目录之外，避免修改原素材")
    candidates, rejected, scanned = [], 0, 0
    for folder, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(name for name in dirs if not (Path(folder) / name).is_symlink())
        for name in sorted(files):
            scanned += 1
            if scanned > MAX_ENTRIES:
                raise ValueError("素材目录文件过多，请选择包含角色语音的子目录")
            path = Path(folder) / name
            if path.suffix.lower() != ".wav":
                continue
            parts = path.relative_to(root).parts
            character = next((value for value in CHARACTERS if value in parts), None)
            category = next((value for value in CATEGORIES if value in parts), None)
            if character is None or category is None:
                continue
            try:
                candidates.append(_read_candidate(path, root, character, category))
            except (OSError, ValueError, wave.Error, EOFError):
                rejected += 1
    selected = _select(candidates)
    if len(selected) < 2:
        raise ValueError("没有足够的短语音：请选择包含角色 Booyah、ThisWay、Special 文件夹的素材目录")
    cache_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    cache_dir.chmod(0o700)
    clips, manifest = [], []
    for item in selected:
        destination = cache_dir / f"{item.character}-{item.category}-{item.audio_hash[:20]}.wav"
        output = io.BytesIO()
        with wave.open(output, "wb") as writer:
            writer.setnchannels(item.channels)
            writer.setsampwidth(2)
            writer.setframerate(item.rate)
            writer.writeframes(item.frames)
        payload = output.getvalue()
        if destination.is_symlink():
            raise ValueError("语音缓存文件不能是符号链接")
        if (not destination.is_file() or destination.stat().st_size != len(payload)
                or destination.read_bytes() != payload):
            _atomic_write(destination, payload)
        clip = VoiceClip(destination, item.source, item.duration_ms,
                         f"{item.character} / {item.category}", item.category, item.character)
        clips.append(clip)
        manifest.append({"file": destination.name, "source": str(item.source), "label": clip.label,
                         "character": item.character, "category": item.category, "duration_ms": item.duration_ms,
                         "sample_rate": item.rate, "channels": item.channels, "peak": item.peak,
                         "rms": item.rms, "source_sha256": item.source_hash,
                         "pcm_sha256": item.audio_hash, "cache_sha256": hashlib.sha256(payload).hexdigest()})
    _atomic_write(cache_dir / "manifest.json", (json.dumps({"schema": 1, "source_directory": str(root),
        "processing": "Complete original PCM samples, no trimming or pitch/speed changes; local cache only",
        "max_duration_ms": MAX_DURATION_MS, "selected_count": len(clips), "rejected_count": rejected,
        "clips": manifest}, ensure_ascii=False, indent=2) + "\n").encode())
    return clips


def bundled_voice_bank() -> list[VoiceClip]:
    root = Path(__file__).resolve().parent / "assets" / "transition_voices"
    clips = []
    for path in sorted(root.glob("*.wav")):
        character, category, _number = path.stem.split("-")
        sample = _read_candidate(path, root, character, category)
        clips.append(VoiceClip(path, path, sample.duration_ms, f"{character} / {category}", category, character))
    if len(clips) < 2:
        raise ValueError("回放助手缺少随应用安装的转场语音")
    return clips


def pack_sound_folder(cfg):
    path = getattr(cfg, "artwork_pack_path", "")
    return cfg.path(path) / "sounds" if path else None


def effective_sound_mode(cfg):
    mode = getattr(cfg, "transition_sound_mode", "builtin")
    if mode == "pack":
        folder = pack_sound_folder(cfg)
        if folder is None or not any(folder.glob("*.wav")):
            return "builtin"
    return mode


def copy_pack_sound(source, target):
    """Store only PCM audio from an imported cue, using the existing duration and size bounds."""
    try:
        sound = _read_candidate(source, source.parent.resolve(), "美化包", source.stem)
    except (ValueError, EOFError, wave.Error) as exc:
        raise ValueError(f"音效「{source.name}」需是 0.15～1.05 秒的 16 位 PCM WAV") from exc
    with wave.open(str(target), "wb") as output:
        output.setnchannels(sound.channels)
        output.setsampwidth(2)
        output.setframerate(sound.rate)
        output.writeframes(sound.frames)


def pack_sound_bank(folder) -> list[VoiceClip]:
    clips = []
    for path in sorted(folder.glob("*.wav")):
        try:
            sound = _read_candidate(path, folder.resolve(), "美化包", path.stem)
        except (ValueError, OSError, EOFError, wave.Error):
            continue
        clips.append(VoiceClip(path, path, sound.duration_ms, path.stem, "转场音效", "美化包"))
    return clips


def choose_voice(clips: list[VoiceClip], previous_path: str | Path | None = None, rng=None) -> VoiceClip:
    """Choose a checked path without immediately repeating the last recording."""
    if not clips:
        raise ValueError("角色语音库尚未准备")
    previous = str(previous_path) if previous_path is not None else None
    choices = [clip for clip in clips if str(clip.path) != previous]
    return (rng or random).choice(choices or list(clips))
