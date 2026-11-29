"""Offline media analysis. This module never connects to OBS or saves its buffer."""

from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import asdict
from pathlib import Path

import cv2

from .vision import open_adapter


def build_candidates(events: list[dict], duration: float, *, window_seconds: float = 8,
                     min_kills: int = 2, clip_seconds: float = 15,
                     post_seconds: float = 2) -> list[dict]:
    """Media-time candidates, using a bounded first-to-last kill window.

    These are approximate intervals in the input file, not saved clips and not
    promises of an OBS replay window. If a sequence cannot fit clip_seconds, it
    is split into countable subsets; a label never includes a kill outside it.
    """
    if window_seconds <= 0 or min_kills < 2 or clip_seconds <= post_seconds or post_seconds < 0:
        raise ValueError("候选窗口、次数或片段时长无效")
    candidates: list[dict] = []
    kills: list[tuple[float, float, str]] = []
    match_id = 0
    active = False
    sequence = 0
    for event in events:
        kind = event["kind"]
        at = float(event["observed_at"])
        if event.get("uncertain") or not math.isfinite(at):
            continue
        if kind == "match_start" or (kind == "match_active" and not active):
            match_id += 1
            active = True
            kills = []
        elif kind == "match_end":
            active = False
            kills = []
        elif kind in ("kill", "death") and active:
            confidence = float(event.get("confidence", 0))
            if kind == "death":
                sequence += 1
                candidates.append({"id": f"offline-{sequence}", "match_id": f"offline-{match_id}",
                                   "kind": "death", "count": 1, "event_first": at, "event_last": at,
                                   "start_seconds": max(0, at + post_seconds - clip_seconds),
                                   "end_seconds": min(duration, at + post_seconds),
                                   "confidence": confidence, "time_domain": "media", "event_ids": []})
                kills = []
                continue
            count = int(event.get("count", 1))
            if count <= 0:
                continue
            for _ in range(count):
                sequence += 1
                kills.append((at, confidence, f"kill-{sequence}"))
            max_span = min(window_seconds, clip_seconds - post_seconds)
            kills = [k for k in kills if at - k[0] <= max_span + 1e-9]
            if len(kills) < min_kills:
                continue
            ids = [k[2] for k in kills]
            candidate = {"id": f"offline-{sequence}", "match_id": f"offline-{match_id}",
                         "kind": "multikill", "count": len(kills),
                         "event_first": kills[0][0], "event_last": at,
                         "start_seconds": max(0, at + post_seconds - clip_seconds),
                         "end_seconds": min(duration, at + post_seconds),
                         "confidence": min(k[1] for k in kills), "time_domain": "media", "event_ids": ids}
            # A growing double→triple replaces only candidates whose complete
            # event set remains represented; sliding chains cannot grow forever.
            replaced = [c for c in candidates if c["kind"] == "multikill" and c["match_id"] == candidate["match_id"]
                        and set(c["event_ids"]).issubset(ids)]
            candidates = [c for c in candidates if c not in replaced]
            candidates.append(candidate)
    return candidates


def analyze(video: str | Path, calibration: str | Path | None, output: str | Path,
            sample_fps: float = 5, *, window_seconds: float = 8, min_kills: int = 2,
            clip_seconds: float = 15, post_seconds: float = 2) -> dict:
    """Scan a local recording as fast as decoding allows, with media timestamps."""
    video, output = Path(video).expanduser().resolve(), Path(output).expanduser().resolve()
    if not video.is_file():
        raise ValueError("本地录像不存在")
    if output == video:
        raise ValueError("分析输出不能覆盖原录像")
    if not math.isfinite(sample_fps) or not 0.1 <= sample_fps <= 60:
        raise ValueError("离线采样率须在 0.1～60 fps")
    capture = cv2.VideoCapture(str(video))
    if not capture.isOpened():
        raise ValueError("无法打开录像；请使用本机 OpenCV 可解码的本地视频")
    adapter = open_adapter(calibration)
    events = []
    sampled = 0
    unknown = 0
    frame_index = 0
    next_sample = 0.0
    reasons: dict[str, int] = {}
    try:
        fps = float(capture.get(cv2.CAP_PROP_FPS))
        if not math.isfinite(fps) or fps <= 0 or fps > 1000:
            raise ValueError("录像没有有效帧率，无法建立媒体时间对应")
        # For low requested sampling rates, a legitimate interval must not be
        # mistaken for a live-input outage by the adapter.
        adapter.profile["max_frame_gap"] = max(1.0, 2.0 / sample_fps)
        while capture.grab():
            at = frame_index / fps
            if at + 1e-9 >= next_sample:
                ok, frame = capture.retrieve()
                if not ok:
                    raise ValueError(f"录像第 {frame_index} 帧解码失败；不能把缺帧当作正常识别")
                observation = adapter.process(frame, at)
                sampled += 1
                if observation.status == "unknown":
                    unknown += 1
                    reasons[observation.reason] = reasons.get(observation.reason, 0) + 1
                events.extend(asdict(event) for event in observation.events)
                next_sample = at + 1.0 / sample_fps
            frame_index += 1
        duration = frame_index / fps
    finally:
        capture.release()
    if frame_index == 0:
        raise ValueError("录像没有可解码画面")
    candidates = build_candidates(events, duration, window_seconds=window_seconds,
                                  min_kills=min_kills, clip_seconds=clip_seconds,
                                  post_seconds=post_seconds)
    report = {
        "schema_version": 1, "mode": "offline", "time_domain": "media",
        "input": str(video), "calibration": str(Path(calibration).resolve()) if calibration else None,
        "calibrated": adapter.ready, "readiness": adapter.reason,
        "frames": frame_index, "sampled_frames": sampled, "unknown_frames": unknown,
        "unknown_reasons": reasons, "video_fps": fps, "requested_sample_fps": sample_fps,
        "duration_seconds": duration, "events": events, "candidates": candidates,
        "limitations": ["此结果只验证离线媒体时间轴，不验证 OBS 保存或播出", 
                        "时间按解码帧序号/视频帧率估计；可变帧率源需另行核对",
                        "尚未进行真实中文代表性样本标注对比，不能据此宣称识别准确率",
                        "未生成裁剪文件；候选区间全部指向本地原录像"],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{output.name}.", dir=output.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
        os.replace(name, output)
    finally:
        if os.path.exists(name):
            os.unlink(name)
    return report
