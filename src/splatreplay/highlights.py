"""Assemble verified continuous encounters and prepare bounded replay playlists.

Media work runs on a private worker. Runtime owns tick/commit so a completion
cannot write into a new match, and every source remains protected until work ends.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import copy
import hashlib
import math
from pathlib import Path
import tempfile
import threading
import time
import uuid

import cv2
import numpy as np

from .archive_worker import ArchiveWorker
from .clips import Clip, clip_priority, clips_overlap, eligible_for_playlist, is_trade, readable, select_clips
from .share_export import ExportCancelled, ExportError, _identity, _publish, _run, ffmpeg_binary, probe_media
from .storage import media_output_path


# Automatic post-match preparation must not queue behind a minutes-long manual
# share export. Each path still serializes its own two-thread encoders.
_HIGHLIGHT_SLOT = threading.BoundedSemaphore(1)


@dataclass(frozen=True)
class Segment:
    clip: Clip
    start: float
    end: float
    offset: float


def _thumb(frame):
    return cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (64, 36)).astype(np.float32)


def aligned_start(previous: Clip, following: Clip, *, cancel=None) -> float:
    """Find three overlapping moving frames; never invent continuity from clocks.

    A frame search around the capture-clock estimate compensates for the small
    request/encoder timestamp offset. Static/ambiguous or unmatched pictures are
    rejected and the independently saved source clips stay available.
    """
    estimate = following.estimated_start - previous.estimated_start
    if not 0 < estimate < previous.duration - 1.5:
        raise ExportError("缓冲片段没有足够的重叠画面，保留原片")
    a, b = cv2.VideoCapture(previous.path), cv2.VideoCapture(following.path)
    try:
        rate = float(a.get(cv2.CAP_PROP_FPS))
        next_rate = float(b.get(cv2.CAP_PROP_FPS))
        if not a.isOpened() or not b.isOpened() or not 1 <= rate <= 120 or abs(rate-next_rate) > .1:
            raise ExportError("无法确认相同帧率的重叠画面，保留原片")
        probes = (.25, .65, 1.05)
        expected = []
        for at in probes:
            b.set(cv2.CAP_PROP_POS_FRAMES, round(at*next_rate))
            ok, frame = b.read()
            if not ok:
                raise ExportError("重叠画面不可读，保留原片")
            expected.append(_thumb(frame))
        if max(float(np.mean(np.abs(expected[i]-expected[0]))) for i in (1, 2)) < 1.2:
            raise ExportError("重叠画面过于静止，无法可靠对齐；保留原片")
        low = max(0, math.floor((estimate-1.25)*rate))
        high = min(round((previous.duration-probes[-1]-.1)*rate), math.ceil((estimate+1.25)*rate))
        if high < low:
            raise ExportError("重叠画面长度不足，保留原片")
        first, last = low + round(probes[0]*rate), high + round(probes[-1]*rate)
        a.set(cv2.CAP_PROP_POS_FRAMES, first)
        frames = {}
        for index in range(first, last+1):
            if cancel is not None and cancel.is_set():
                raise ExportCancelled("已取消片段整合")
            ok, frame = a.read()
            if not ok:
                break
            frames[index] = _thumb(frame)
        scores = []
        for shift in range(low, high+1):
            indices = [shift+round(t*rate) for t in probes]
            if all(index in frames for index in indices):
                score = sum(float(np.mean(np.abs(frames[index]-wanted)))
                            for index, wanted in zip(indices, expected))/len(probes)
                scores.append((score, shift))
        if not scores:
            raise ExportError("无法读取交集，保留原片")
        scores.sort()
        best, shift = scores[0]
        other = next((score for score, index in scores if abs(index-shift) > max(2, rate*.12)), float("inf"))
        if best > 5.0 or other <= best+max(.35, best*.35):
            raise ExportError("片段重叠无法唯一确认，保留原片")
        return previous.estimated_start + shift/rate
    finally:
        a.release()
        b.release()


def source_segments(clips, start, end, *, cancel=None):
    """Choose one continuous original or align overlapping saved buffers."""
    candidates = sorted(clips, key=lambda c: (c.estimated_start, -c.estimated_end))
    complete = [c for c in candidates if c.estimated_start <= start+.04 and c.estimated_end >= end-.04]
    if complete:
        source = min(complete, key=lambda c: (c.kind != "full_match", c.duration))
        return [Segment(source, start, end, start-source.estimated_start)]
    starts = [c for c in candidates if c.estimated_start <= start+.04 < c.estimated_end]
    if not starts:
        raise ExportError("连杀开头未完整保存，保留原片")
    current = max(starts, key=lambda c: c.estimated_end)
    positioned = [current]
    used = {current.id}
    while current.estimated_end < end-.04:
        next_candidates = [c for c in candidates if c.id not in used
                           and c.estimated_start < current.estimated_end-1.5
                           and c.estimated_end > current.estimated_end+.1]
        if not next_candidates:
            raise ExportError("连杀录像中间有缺口，保留原片")
        following = max(next_candidates, key=lambda c: c.estimated_end)
        actual_start = aligned_start(current, following, cancel=cancel)
        following = replace(following, estimated_start=actual_start,
                            estimated_end=actual_start+following.duration)
        positioned.append(following)
        used.add(following.id)
        current = following
    segments = []
    cursor = start
    for index, clip in enumerate(positioned):
        if cursor >= end-.04:
            break
        # A middle point within a confirmed overlap avoids source edge artifacts.
        stop = min(end, (clip.estimated_end+positioned[index+1].estimated_start)/2
                   if index+1 < len(positioned) else clip.estimated_end)
        if cursor < clip.estimated_start-.04 or stop <= cursor:
            raise ExportError("连续片段的时间覆盖不完整，保留原片")
        segments.append(Segment(clip, cursor, stop, max(0., cursor-clip.estimated_start)))
        cursor = stop
    if cursor < end-.1:
        raise ExportError("连杀结尾未保存完整，保留原片")
    return segments


def _content_hash(path, cancel=None):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            if cancel is not None and cancel.is_set():
                raise ExportCancelled("已取消片段整合")
            block = stream.read(1024*1024)
            if not block:
                return digest.digest()
            digest.update(block)


def _source_hash(info, cancel=None):
    """Take a stable byte baseline before encoding, entirely on the worker."""
    if _identity(info.path) != info.identity:
        raise ExportError("制作前原片发生变化，保留原片")
    digest = _content_hash(info.path, cancel)
    if _identity(info.path) != info.identity:
        raise ExportError("读取期间原片发生变化，保留原片")
    return digest


def _verify_source(info, digest, cancel=None):
    current = _identity(info.path)
    if current == info.identity:
        return
    # macOS may update movie metadata shortly after the save completion event.
    # ctime alone is not proof of a changed video. Accept that narrow case only
    # after verifying every source byte; inode/size/mtime changes still reject.
    if current[:4] != info.identity[:4] or _content_hash(info.path, cancel) != digest:
        raise ExportError("制作期间原片发生变化，保留原片")
    if _identity(info.path)[:4] != info.identity[:4]:
        raise ExportError("校验期间原片发生变化，保留原片")


def render_segments(segments, destination: Path, cancel=None):
    """Create one new, verified audiovisual file. Never overwrite any source."""
    while not _HIGHLIGHT_SLOT.acquire(timeout=.1):
        if cancel is not None and cancel.is_set():
            raise ExportCancelled("已取消片段整合")
    try:
        infos = [probe_media(part.clip.path, cancel) for part in segments]
        fingerprints = {info.path: _source_hash(info, cancel) for info in infos}
        base = infos[0]
        if any((i.width, i.height, i.has_audio) != (base.width, base.height, base.has_audio)
               or abs(i.fps-base.fps) > .1 for i in infos):
            raise ExportError("片段格式或音轨不一致，保留原片")
        destination.parent.mkdir(parents=True, exist_ok=True)
        length = sum(part.end-part.start for part in segments)
        with tempfile.TemporaryDirectory(prefix=".highlight-", dir=destination.parent) as directory:
            output = Path(directory)/"complete.mp4"
            command = [ffmpeg_binary(), "-hide_banner", "-nostdin", "-y", "-filter_complex_threads", "1"]
            filters, outputs = [], []
            for index, (part, info) in enumerate(zip(segments, infos)):
                command += ["-threads", "1", "-ss", f"{part.offset:.7f}", "-i", str(info.path)]
                duration = part.end-part.start
                filters.append(f"[{index}:v:0]trim=duration={duration:.7f},setpts=PTS-STARTPTS,"
                               f"fps={base.fps:.8f},setsar=1[v{index}]")
                outputs.append(f"[v{index}]")
                if base.has_audio:
                    filters.append(f"[{index}:a:0]atrim=duration={duration:.7f},asetpts=PTS-STARTPTS[a{index}]")
                    outputs.append(f"[a{index}]")
            audio = 1 if base.has_audio else 0
            filters.append("".join(outputs)+f"concat=n={len(segments)}:v=1:a={audio}[v]"+("[a]" if audio else ""))
            command += ["-filter_complex", ";".join(filters), "-map", "[v]", "-c:v", "libx264",
                        "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p"]
            command += (["-map", "[a]", "-c:a", "aac", "-b:a", "160k"] if audio else ["-an"])
            command += ["-threads", "2", "-movflags", "+faststart", "-map_metadata", "-1",
                        "-t", f"{length:.7f}", "-progress", "pipe:1", "-nostats", str(output)]
            _run(command, cancel, seconds=length, timeout=max(60., length*8))
            actual = probe_media(output, cancel)
            if abs(actual.duration-length) > max(.15, 3/base.fps) or actual.has_audio != base.has_audio:
                raise ExportError("整合录像的时长或声音校验未通过，保留原片")
            for info in infos:
                _verify_source(info, fingerprints[info.path], cancel)
            _publish(output, destination, cancel)
            return actual.duration
    finally:
        _HIGHLIGHT_SLOT.release()


def assemble_encounter(clips, times, cfg, directory, *, full_sources=(), death_times=(), candidate_kind=None,
                       cancel=None, clock=time.monotonic):
    if not clips or not times:
        raise ExportError("没有可整合的事件")
    first = clips[0]
    identity = (first.match_id, first.source, first.source_epoch)
    if any((c.match_id, c.source, c.source_epoch) != identity for c in clips):
        raise ExportError("不同对局或输入不能合并")
    sources = [*clips, *(c for c in full_sources if
               (c.match_id, c.source, c.source_epoch) == identity and c.status == "saved")]
    kind = candidate_kind or first.kind
    before = getattr(cfg, "highlight_pre_roll", 3.) if kind == "multikill" else getattr(cfg, "death_pre_roll", 5.)
    death_times = sorted(set(death_times) | {at for c in clips for at in c.death_times})
    anchors = [*times, *death_times]
    start, end = min(anchors)-before, max(anchors)+cfg.post_roll
    available_start, available_end = min(c.estimated_start for c in sources), max(c.estimated_end for c in sources)
    start, end = max(start, available_start), min(end, available_end)
    if start > min(anchors)+.04 or end < max(anchors)-.04 or not .25 <= end-start <= 120.1:
        raise ExportError("事件画面没有完整保存，保留原片")
    parts = source_segments(sources, start, end, cancel=cancel)
    new_id = uuid.uuid4().hex
    if kind == "multikill":
        label = f"连杀后阵亡{len(times)}杀" if death_times else f"连续击倒{len(times)}杀"
    else:
        label = "一换一" if kind == "kill" and death_times else "击倒片段" if kind == "kill" else "阵亡复盘"
    destination = media_output_path(cfg, first.path, first.match_id, new_id, kind=label)
    duration = render_segments(parts, destination, cancel)
    # Tail position is anchored to the requested event end; encoding tolerance
    # changes only the amount of lead-in, never advances the last event away.
    return Clip(new_id, first.candidate_id, first.match_id, first.source, kind, len(times), list(times),
                min(c.confidence for c in clips), first.requested_at, clock(), end-duration, end,
                str(destination), duration, source_epoch=first.source_epoch, encounter_times=list(times),
                source_clip_ids=[c.id for c in clips], death_times=death_times, review_priority=first.review_priority)


def prepare_playlist(clips, cfg, directory, *, cancel=None, clock=time.monotonic):
    """Return the playlist and all completed cuts, including cuts made before cancellation."""
    eligible = [c for c in clips if eligible_for_playlist(c, cfg.play_death_fillers)
                and 0 < c.duration <= 120.1 and readable(c.path)]
    eligible.sort(key=clip_priority, reverse=True)
    selected, variants = [], []
    remaining = float(cfg.max_playback_seconds)
    for clip in eligible:
        if cancel is not None and cancel.is_set():
            return None, variants
        if len(selected) >= cfg.max_clips or remaining < 1:
            break
        if any(clips_overlap(clip, other) for other in selected):
            continue
        allowance = min(remaining, float(cfg.max_clip_seconds))
        if clip.duration <= allowance+.001:
            selected.append(clip)
            remaining -= clip.duration
            continue
        # A short leftover is not worth producing another isolated fragment.
        if allowance < 5:
            continue
        start = clip.estimated_end-allowance
        events = [at for at in clip.event_times if start <= at <= clip.estimated_end]
        if not events or max(clip.event_times, default=clip.estimated_end) > clip.estimated_end:
            continue
        if is_trade(clip) and not start <= clip.death_times[0] <= clip.estimated_end:
            continue
        new_id = uuid.uuid4().hex
        label = ("阵亡复盘" if clip.kind == "death" else
                 f"连续击倒{len(events)}杀" if clip.kind == "multikill" else
                 "一换一" if is_trade(clip) else "击倒片段")
        destination = media_output_path(cfg, clip.path, clip.match_id, new_id, kind=label, selection=True)
        try:
            duration = render_segments([Segment(clip, start, clip.estimated_end, clip.duration-allowance)],
                                       destination, cancel)
        except ExportCancelled:
            return None, variants
        except (ExportError, OSError):
            continue
        variant = replace(clip, id=new_id, path=str(destination), duration=duration,
                          estimated_start=clip.estimated_end-duration, event_times=events, count=len(events),
                          completed_at=clock(), source_clip_ids=[clip.id], selection_parent_id=clip.id,
                          death_times=[at for at in clip.death_times if start <= at <= clip.estimated_end],
                          reason="按本轮剩余时长裁去开头，保留末次事件与结尾")
        variants.append(variant)
        selected.append(variant)
        remaining -= duration
    return selected, variants


class HighlightProcessor:
    """One bounded background producer, committed only from Runtime's thread."""
    PREPARATION_SECONDS = 20.

    def __init__(self, cfg, journal, on_saved, *, worker=None, clock=time.monotonic):
        self.cfg, self.journal, self.on_saved, self.clock = cfg, journal, on_saved, clock
        self.worker = worker or ArchiveWorker()
        self.future = None
        self.cancel_event = None
        self.job = None
        self.sources = {}
        self.attempts = set()
        self.finished_contexts = set()
        self.deadlines = {}
        self.contexts = []
        self.message = "高光按事件长度整理"
        self.closed = False

    @property
    def busy(self):
        return self.future is not None

    @property
    def protected_clip_ids(self):
        return set(self.job["protected"]) if self.job else set()

    def add_source(self, clip):
        if clip.kind == "full_match" and clip.status == "saved":
            self.sources[(clip.match_id, clip.source, clip.source_epoch)] = copy.deepcopy(clip)
            if len(self.sources) > 8:
                self.sources.pop(next(iter(self.sources)))

    def _submit(self, role, context, clips, function, *args, **kwargs):
        self.cancel_event = threading.Event()
        self.job = {"role": role, "context": context, "clips": copy.deepcopy(clips),
                    "source_refs": list(clips),
                    "protected": {clip.id for clip in clips}}
        source = self.sources.get(context)
        if source:
            self.job["protected"].add(source.id)
        self.future = self.worker.submit(function, *args, cancel=self.cancel_event, clock=self.clock, **kwargs)

    def _commit(self, clip):
        self.journal.clip(clip)
        if self.on_saved is not None:
            self.on_saved(copy.deepcopy(clip))

    def _harvest(self, controller):
        if self.future is None or not self.future.done():
            return
        future, job = self.future, self.job
        self.future = self.job = self.cancel_event = None
        current = (controller.match_id, self.cfg.source_name, controller.source_epoch) if controller else None
        try:
            result = future.result()
            if job["role"] == "encounter":
                can_select = (controller is not None and current == job["context"]
                              and controller.mode == "auto" and not controller.playback_attempted)
                expired = self.clock() >= self.deadlines.get(current, float("inf"))
                fallback = (select_clips(controller.clips, controller.match_id, self.cfg.max_clips,
                                         self.cfg.max_playback_seconds, self.cfg.max_clip_seconds,
                                         play_death_fillers=self.cfg.play_death_fillers)
                            if can_select and expired else None)
                self._commit(result)
                for original in job["source_refs"]:
                    # Retain the live object's played flag and let any later
                    # media-ended journal update carry superseded metadata too.
                    # This changes no queued file, playback duration, or cursor.
                    original.status, original.superseded_by = "superseded", result.id
                    self.journal.clip(original)
                if can_select:
                    # A result already finished at the deadline needs no more
                    # waiting. Include it before releasing the fallback gate.
                    controller.clips.append(result)
                    if expired:
                        completed = select_clips(controller.clips, controller.match_id, self.cfg.max_clips,
                                                 self.cfg.max_playback_seconds, self.cfg.max_clip_seconds,
                                                 play_death_fillers=self.cfg.play_death_fillers)
                        controller.prepared_playlist = (completed if any(c.id == result.id for c in completed)
                                                        else fallback)
                        self.finished_contexts.add(current)
                self.message = f"已整合 {result.count} 次事件 · {result.duration:.1f} 秒"
            else:
                selected, variants = result
                for variant in variants:
                    self._commit(variant)
                self.finished_contexts.add(job["context"])
                if (selected is not None and controller is not None and current == job["context"]
                        and controller.mode == "auto" and not controller.playback_attempted):
                    controller.clips.extend(variants)
                    controller.prepared_playlist = selected
                self.message = "本局高光已按总时长整理"
        except Exception as exc:
            self.journal.event("highlight_failed", match_id=job["context"][0], source=job["context"][1],
                               source_epoch=job["context"][2], reason=str(exc)[:400])
            self.message = "部分高光未能整合，保留已保存原片"
            if job["role"] == "playlist":
                self.finished_contexts.add(job["context"])

    def tick(self, controller, *, recording_pending=False):
        self._harvest(controller)
        context = (controller.match_id, self.cfg.source_name, controller.source_epoch)
        controller.highlights_ready = True
        if self.job is not None and self.job["context"] != context:
            # Releasing the old encoder promptly keeps the next game's tasks
            # responsive; a just-completed old result is still safely archived.
            self.cancel_event.set()
        if self.closed or controller.mode != "auto" or not controller.match_id:
            return
        if context not in self.contexts:
            self.contexts.append(context)
            if len(self.contexts) > 16:
                retired = self.contexts.pop(0)
                self.deadlines.pop(retired, None)
                self.finished_contexts.discard(retired)
                self.attempts = {key for key in self.attempts if key[0] != retired}
        now = self.clock()
        controller.aggregate.expire(now)
        if controller.phase == "ended" and not controller.playback_attempted:
            deadline = self.deadlines.setdefault(context, now+self.PREPARATION_SECONDS)
            if now >= deadline:
                if self.job and self.job["context"] == context:
                    self.cancel_event.set()
                self.finished_contexts.add(context)
                self.message = "整理等待已结束，先播放已保存片段"
                return
            if context in self.finished_contexts:
                return
            controller.highlights_ready = False
        if self.future is not None or controller.pending or controller.inflight or controller.playback_attempted:
            return
        clips = [c for c in controller.clips if c.status == "saved" and not c.source_clip_ids
                 and (c.match_id, c.source, c.source_epoch) == context]
        for candidate in controller.aggregate.candidates:
            if not candidate.closed:
                continue
            chunks = [c for c in clips if c.candidate_id == candidate.id]
            if not chunks:
                continue
            full = self.sources.get(context)
            key = (context, candidate.id, tuple(c.id for c in chunks), full.id if full else "")
            if key in self.attempts:
                continue
            self.attempts.add(key)
            self.message = "正在整理完整连杀和事件片段"
            self._submit("encounter", context, chunks, assemble_encounter, copy.deepcopy(chunks),
                         list(candidate.times), self.cfg, self.journal.directory,
                         death_times=list(candidate.death_times), candidate_kind=candidate.kind,
                         full_sources=[full] if full else ())
            return
        if controller.phase == "ended" and context not in self.finished_contexts and not recording_pending:
            self._submit("playlist", context, controller.clips, prepare_playlist, copy.deepcopy(controller.clips),
                         self.cfg, self.journal.directory)

    def close(self, timeout=3.):
        self.closed = True
        if self.cancel_event is not None:
            self.cancel_event.set()
        complete = self.worker.close(timeout=timeout)
        if complete:
            self._harvest(None)
        return complete
