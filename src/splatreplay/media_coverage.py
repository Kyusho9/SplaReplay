"""Conservative proof that a retained movie contains an entire cache movie.

Runs on the archive worker, never on the UI/OBS loop. Ambiguous alignment,
missing frames, a different audio mix, or changed files keeps the cache.
"""
from __future__ import annotations

import math
import re
from pathlib import Path
import subprocess
import time
import tempfile

import cv2
import numpy as np

from .share_export import BACKGROUND_PROCESS_FLAGS, ExportError, ffmpeg_binary, probe_media


def _small(frame):
    return cv2.resize(frame, (64, 36), interpolation=cv2.INTER_AREA).astype(np.float32)


def _cancelled(cancelled):
    if cancelled and cancelled():
        raise ExportError("覆盖校验已取消，保留原缓存")


def _audio(path, offset, duration, cancelled, *, rate=8000):
    _cancelled(cancelled)
    command = [ffmpeg_binary(), "-hide_banner", "-loglevel", "error", "-nostdin", "-threads", "1",
               "-ss", f"{offset:.8f}", "-i", str(path), "-t", f"{duration:.8f}", "-vn", "-ac", "2",
               "-ar", str(rate), "-f", "f32le", "pipe:1"]
    try:
        result = subprocess.run(command, capture_output=True, creationflags=BACKGROUND_PROCESS_FLAGS, timeout=max(15., duration*2), check=True)
    except (subprocess.SubprocessError, OSError) as exc:
        raise ExportError("原缓存音轨未能完整校验，保留原片") from exc
    _cancelled(cancelled)
    return np.frombuffer(result.stdout, dtype=np.float32).reshape((-1, 2))


def _audio_layout(path, cancelled):
    _cancelled(cancelled)
    command = [ffmpeg_binary(), "-hide_banner", "-nostdin", "-i", str(path)]
    try:
        result = subprocess.run(command, capture_output=True, creationflags=BACKGROUND_PROCESS_FLAGS, timeout=15, encoding="utf-8", errors="replace")
    except (subprocess.SubprocessError, OSError) as exc:
        raise ExportError("无法确认完整音轨列表，保留原缓存") from exc
    tracks = [line for line in result.stderr.splitlines() if "Stream #0:" in line and "Audio:" in line]
    if len(tracks) > 1:
        raise ExportError("原缓存或保留录像包含多音轨，暂不自动清理")
    if tracks:
        rate = re.search(r"(\d+) Hz", tracks[0])
        if not rate or int(rate[1]) > 48000 or not re.search(r", (?:mono|stereo),", tracks[0]):
            raise ExportError("高采样率或多声道音轨暂不自动清理")
    _cancelled(cancelled)
    return len(tracks)


def verify_containment(source, keeper, *, cancelled=None):
    """Align, decode every cache frame, and compare its complete audio window.

    Estimated timestamps only narrow the search. Deletion cannot be justified
    by an event interval or a filename: actual moving pictures establish offset.
    """
    _cancelled(cancelled)
    a, b = probe_media(source.path), probe_media(keeper.path)
    if ((a.width, a.height, a.has_audio) != (b.width, b.height, b.has_audio)
            or abs(a.fps-b.fps) > .1 or not 1 <= a.fps <= 120):
        raise ExportError("原缓存与保留录像的画面或音轨格式不同")
    if _audio_layout(a.path, cancelled) != _audio_layout(b.path, cancelled):
        raise ExportError("原缓存与保留录像的音轨数量不同")
    if abs(a.duration-source.duration) > max(.15, 3/a.fps):
        raise ExportError("原缓存时长与登记不一致")
    if a.duration < 1.5 or b.duration+.04 < a.duration:
        raise ExportError("保留录像未覆盖原缓存完整时长")
    estimate = source.estimated_start-keeper.estimated_start
    max_start = max(0, math.floor((b.duration-a.duration)*b.fps+.1))
    low = max(0, math.floor((estimate-1.25)*b.fps))
    high = min(max_start, math.ceil((estimate+1.25)*b.fps))
    if high < low:
        raise ExportError("保留录像未覆盖原缓存的开头或结尾")
    raw, kept = cv2.VideoCapture(str(a.path)), cv2.VideoCapture(str(b.path))
    began = time.monotonic()
    try:
        if not raw.isOpened() or not kept.isOpened():
            raise ExportError("覆盖校验无法打开录像")
        probes = [round(t*a.fps) for t in (.2, .65, 1.05)]
        expected = []
        for index in probes:
            raw.set(cv2.CAP_PROP_POS_FRAMES, index)
            ok, frame = raw.read()
            if not ok:
                raise ExportError("原缓存开头不可读")
            expected.append(_small(frame))
        if max(float(np.mean(np.abs(value-expected[0]))) for value in expected[1:]) < 1.2:
            raise ExportError("原缓存开头过于静止，无法唯一确认覆盖位置")
        first, last = low+probes[0], high+probes[-1]
        kept.set(cv2.CAP_PROP_POS_FRAMES, first)
        frames = {}
        for index in range(first, last+1):
            _cancelled(cancelled)
            ok, frame = kept.read()
            if not ok:
                break
            frames[index] = _small(frame)
        scores = []
        for shift in range(low, high+1):
            indices = [shift+p for p in probes]
            if all(index in frames for index in indices):
                score = sum(float(np.mean(np.abs(frames[index]-wanted)))
                            for index, wanted in zip(indices, expected))/3
                scores.append((score, shift))
        scores.sort()
        if not scores:
            raise ExportError("保留录像的对应画面不可读")
        best, shift = scores[0]
        rival = next((score for score, index in scores if abs(index-shift) > max(2, a.fps*.12)), float("inf"))
        if best > 5. or rival <= best+max(.35, best*.35):
            raise ExportError("原缓存与保留录像无法唯一对齐")
        raw.set(cv2.CAP_PROP_POS_FRAMES, 0)
        kept.set(cv2.CAP_PROP_POS_FRAMES, shift)
        count, max_error = 0, 0.
        while True:
            _cancelled(cancelled)
            if time.monotonic()-began > max(20., a.duration*2):
                raise ExportError("完整画面校验超时，保留原缓存")
            ok, frame = raw.read()
            if not ok:
                break
            keep_ok, keep_frame = kept.read()
            if not keep_ok:
                raise ExportError("保留录像缺少原缓存末尾画面")
            error = float(np.mean(np.abs(_small(frame)-_small(keep_frame))))
            max_error = max(max_error, error)
            if error > 6.:
                raise ExportError("保留录像与原缓存存在不一致画面")
            count += 1
        if count < math.floor(a.duration*a.fps)-1:
            raise ExportError("原缓存未能完整解码，保留原片")
        offset = shift/b.fps
        if offset+count/a.fps > b.duration+.04:
            raise ExportError("保留录像长度不足以覆盖全部帧")
    finally:
        raw.release()
        kept.release()
    audio_error = None
    if a.has_audio:
        original_audio = _audio(a.path, 0., a.duration, cancelled)
        audio_start = max(0., offset-.5)
        audio_end = min(b.duration, offset+a.duration+.5)
        kept_audio = _audio(b.path, audio_start, audio_end-audio_start, cancelled)
        length = len(original_audio)
        if length < (a.duration-.12)*8000 or len(kept_audio) < length:
            raise ExportError("保留录像未覆盖原缓存完整音轨")
        # OBS's independent muxers can have different audio/video priming.
        # Search a bounded audio offset independently, requiring the retained
        # file to contain EVERY source sample, not trimming away mismatched ends.
        fft_size = 1 << (len(kept_audio)+length-1).bit_length()
        correlations = np.zeros(len(kept_audio)-length+1, dtype=np.float64)
        for channel in range(2):
            product = np.fft.rfft(kept_audio[:, channel], fft_size)*np.fft.rfft(original_audio[::-1, channel], fft_size)
            correlations += np.fft.irfft(product, fft_size)[length-1:len(kept_audio)]
        power = np.concatenate(([0.], np.cumsum(np.sum(kept_audio.astype(np.float64)**2, axis=1))))
        source_power = float(np.sum(original_audio.astype(np.float64)**2))
        errors = np.maximum(0., (source_power+power[length:]-power[:-length]-2*correlations)/(length*2))
        lag = int(np.argmin(errors))
        # The low-rate pass only finds alignment. Verify at 48 kHz too, so
        # differences above 4 kHz cannot disappear through downsampling.
        original_full = _audio(a.path, 0., a.duration, cancelled, rate=48000)
        fine_start = max(0., audio_start+lag/8000-8/48000)
        kept_full = _audio(b.path, fine_start, a.duration+24/48000, cancelled, rate=48000)
        length_full = len(original_full)
        if len(kept_full) < length_full:
            raise ExportError("保留录像未覆盖原缓存完整音频采样")
        fine_errors = [float(np.sqrt(np.mean((original_full-kept_full[index:index+length_full])**2)))
                       for index in range(min(25, len(kept_full)-length_full+1))]
        audio_error = min(fine_errors)
        reference_full = float(np.sqrt(np.mean(original_full**2)))
        if audio_error > max(.0003, reference_full*.12):
            raise ExportError("保留录像的完整频段音轨与原缓存不一致")
    _cancelled(cancelled)
    return {"keeper_offset_seconds": offset, "verified_duration": count/a.fps,
            "frames_checked": count, "max_frame_error": max_error, "audio_checked": a.has_audio,
            "audio_rms_error": audio_error, "source_path": str(Path(source.path)),
            "keeper_path": str(Path(keeper.path))}


def verify_completed_render(clip, *, cancelled=None):
    """Decode the whole finished render before any original can be discarded."""
    info = probe_media(clip.path)
    if abs(info.duration-clip.duration) > max(.15, 3/info.fps):
        raise ExportError("合成片段时长与完成登记不一致")
    command = [ffmpeg_binary(), "-hide_banner", "-loglevel", "error", "-nostdin", "-xerror",
               "-threads", "1", "-i", str(info.path), "-f", "null", "-"]
    with tempfile.TemporaryFile() as errors, subprocess.Popen(
            command, stdout=subprocess.DEVNULL, stderr=errors, creationflags=BACKGROUND_PROCESS_FLAGS) as process:
        deadline = time.monotonic()+max(30., info.duration*2)
        try:
            while process.poll() is None:
                _cancelled(cancelled)
                if time.monotonic() > deadline:
                    raise ExportError("合成片段完整解码超时，保留原缓存")
                time.sleep(.025)
            if process.returncode:
                raise ExportError("合成片段存在不可解码内容，保留原缓存")
        except BaseException:
            process.kill()
            process.wait()
            raise
    return {"duration": info.duration, "has_audio": info.has_audio, "width": info.width,
            "height": info.height, "fps": info.fps, "full_decode": True}
