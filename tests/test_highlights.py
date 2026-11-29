"""Continuous capture, real media stitching, and async ownership boundaries."""
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import json
import os
import shutil
import subprocess
import threading

import cv2
import numpy as np
import pytest

from splatreplay.clips import Aggregator, Clip, Journal, select_clips
from splatreplay.config import Config
from splatreplay.highlights import (HighlightProcessor, assemble_encounter, prepare_playlist,
                                   source_segments)
from splatreplay.share_export import ExportError, ffmpeg_binary, probe_media
from test_controller import Rig


def item(path, *, start=99., duration=15., candidate="chain", times=(105., 112.), **extra):
    return Clip(path.stem, candidate, "match", "game", "multikill", len(times), list(times), .99,
                start+duration, start+duration+.1, start, start+duration, str(path), duration,
                source_epoch="epoch", encounter_times=list(times), **extra)


@pytest.fixture(scope="module")
def movies(tmp_path_factory):
    directory = tmp_path_factory.mktemp("continuous-encounter")
    binary = ffmpeg_binary()
    original = directory/"original.mp4"
    subprocess.run([binary, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-threads", "1",
                    "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=36",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=36",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16", "-threads", "2",
                    "-c:a", "aac", "-shortest", str(original)], check=True, timeout=40)
    clips = []
    for index, at in enumerate((0, 7, 14)):
        target = directory/f"buffer{index}.mp4"
        subprocess.run([binary, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-threads", "1",
                        "-ss", str(at), "-i", str(original), "-t", "15", "-c:v", "libx264", "-crf", "18",
                        "-preset", "ultrafast", "-threads", "2", "-c:a", "aac", str(target)],
                       check=True, timeout=40)
        clips.append(item(target, start=99+at, times=tuple(105+7*j for j in range(index+2))))
    return original, clips


def frame(path, at):
    reader = cv2.VideoCapture(str(path))
    try:
        reader.set(cv2.CAP_PROP_POS_MSEC, at*1000)
        ok, result = reader.read()
        assert ok
        return cv2.resize(result, (64, 36)).astype(float)
    finally:
        reader.release()


def test_chain_longer_than_buffer_saves_progressive_snapshots(tmp_path):
    rig = Rig(tmp_path)
    rig.auto_match()
    origin = rig.clock()
    rig.observe("kill")
    for index in (1, 2, 3):
        rig.tick(7 if index == 1 else 5)
        rig.observe("kill")
        rig.tick(2)
        rig.saved(f"chunk{index}.mkv")
    clips = rig.controller.clips
    assert len(clips) == 3 and rig.obs.count("SaveReplayBuffer") == 3
    assert len({c.candidate_id for c in clips}) == 1
    assert clips[-1].encounter_times == [origin, origin+7, origin+14, origin+21]
    assert clips[-1].event_times == [origin+14, origin+21]
    assert all(c.status == "saved" and c.source_epoch == rig.controller.source_epoch for c in clips)
    rig.observe("match_end")
    assert rig.controller.aggregate.candidates[-1].closed


def test_continuous_real_buffers_merge_to_one_26_second_clip_with_audio(movies, tmp_path):
    original, chunks = movies
    # The incoming request timestamp is slightly late; image overlap must fix it.
    jittered = [chunks[0], replace(chunks[1], estimated_start=106.2, estimated_end=121.2),
                replace(chunks[2], estimated_start=113.15, estimated_end=128.15)]
    before = {c.path: Path(c.path).stat().st_mtime_ns for c in chunks}
    result = assemble_encounter(jittered, [105, 112, 119, 126], Config(), tmp_path)
    info = probe_media(result.path)
    assert info.duration == pytest.approx(26, abs=.08)
    assert info.has_audio and result.count == 4
    assert result.estimated_start == pytest.approx(102, abs=.08)
    assert result.estimated_end == 128 and result.source_clip_ids == [c.id for c in chunks]
    for at in (1, 10, 19, 24):
        assert np.mean(np.abs(frame(result.path, at)-frame(original, at+3))) < 6
    assert all(Path(path).stat().st_mtime_ns == stamp for path, stamp in before.items())


def test_trade_capture_uses_one_identity_and_saves_through_final_confirmed_kill(tmp_path):
    rig = Rig(tmp_path)
    rig.auto_match()
    origin = rig.clock()
    rig.observe("kill")
    rig.tick(.2)
    rig.observe("kill")
    rig.tick(2)
    rig.saved("double.mkv")
    rig.tick(5.5)
    rig.observe("death")
    rig.tick(1.2)
    rig.observe("kill")
    rig.tick(.8)
    rig.saved("death-tail.mkv")
    rig.tick(1.2)
    rig.saved("trade-tail.mkv")
    clips = rig.controller.clips
    assert {c.candidate_id for c in clips} == {clips[0].candidate_id}
    assert clips[-1].count == 3 and clips[-1].kind == "multikill"
    assert clips[-1].death_times == [origin+7.7]
    assert clips[-1].encounter_times == pytest.approx([origin, origin+.2, origin+8.9])
    assert clips[-1].estimated_end >= origin+10.9
    rig.observe("player_alive")
    rig.observe("kill")
    assert rig.controller.aggregate.active is None


def test_real_trade_merge_retains_death_tail_without_counting_it_as_kill(movies, tmp_path):
    _, clips = movies
    result = assemble_encounter(clips[:2], [105, 112], Config(), tmp_path,
                                death_times=[114.5], candidate_kind="multikill")
    assert result.kind == "multikill" and result.count == 2
    assert result.death_times == [114.5]
    assert result.estimated_end == 116.5
    assert probe_media(result.path).duration == pytest.approx(14.5, abs=.08)


def test_missing_middle_rejects_false_continuous_video(movies):
    _, chunks = movies
    with pytest.raises(ExportError, match="缺口"):
        source_segments([chunks[0], replace(chunks[-1], estimated_start=120, estimated_end=135)], 102, 128)


def test_static_overlap_does_not_claim_alignment(tmp_path):
    binary = ffmpeg_binary()
    still = tmp_path/"static.mp4"
    subprocess.run([binary, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-f", "lavfi",
                    "-i", "color=c=black:size=160x90:rate=20:duration=5", "-c:v", "libx264", "-threads", "2",
                    str(still)], check=True, timeout=20)
    clips = [item(still, start=0, duration=5, times=(1, 3)),
             replace(item(still, start=2, duration=5, times=(3, 5)), id="next")]
    with pytest.raises(ExportError, match="静止"):
        source_segments(clips, 1, 6)


def test_full_match_source_can_fill_missing_buffer_overlap(movies, tmp_path):
    original, chunks = movies
    full = item(original, start=99, duration=36, times=())
    full = replace(full, kind="full_match")
    result = assemble_encounter([chunks[0], chunks[-1]], [105, 112, 119, 126], Config(), tmp_path,
                                full_sources=[full])
    assert result.duration == pytest.approx(26, abs=.08)
    assert result.event_times == [105, 112, 119, 126]
    bad = replace(full, source_epoch="different-session")
    with pytest.raises(ExportError):
        assemble_encounter([chunks[0]], [105, 112, 119, 126], Config(), tmp_path, full_sources=[bad])


def test_flexible_playlist_uses_full_strong_clip_then_trims_only_leading_part(movies, tmp_path):
    _, chunks = movies
    strongest = replace(chunks[0], id="strong", candidate_id="strong", duration=15,
                         event_times=[105, 106, 107, 112], count=4)
    next_clip = replace(chunks[1], id="second", candidate_id="second", estimated_start=200,
                        estimated_end=215, event_times=[213], kind="death", count=1, review_priority=1)
    last = replace(chunks[2], id="last", candidate_id="last", estimated_start=300,
                   estimated_end=315, event_times=[313], kind="death", count=1, confidence=.5)
    selected, variants = prepare_playlist([last, next_clip, strongest], Config(max_playback_seconds=40), tmp_path)
    assert [c.id for c in selected[:2]] == ["strong", "second"]
    assert len(selected) == 3 and len(variants) == 1
    tail = variants[0]
    assert tail.selection_parent_id == "last" and tail.duration == pytest.approx(10, abs=.08)
    assert tail.estimated_start == pytest.approx(305, abs=.08) and tail.estimated_end == 315
    assert tail.event_times == [313] and tail.source_clip_ids == ["last"]
    assert sum(c.duration for c in selected) <= 40.1
    assert np.mean(np.abs(frame(tail.path, 2)-frame(last.path, 7))) < 6
    selected, variants = prepare_playlist([last, next_clip, strongest], Config(max_playback_seconds=34), tmp_path)
    assert len(selected) == 2 and not variants


def test_cancelled_playlist_returns_completed_cuts_for_cleanup(tmp_path, monkeypatch):
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"original")
    clips = [item(path, start=t, candidate=str(t), times=(t + 12,)) for t in (100, 200)]
    cancelled = threading.Event()

    def render(_segments, destination, _cancel):
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"temporary cut")
        cancelled.set()
        return 8.

    monkeypatch.setattr("splatreplay.highlights.render_segments", render)
    selected, variants = prepare_playlist(clips, Config(max_clip_seconds=8), tmp_path, cancel=cancelled)
    assert selected is None
    variant, = variants
    assert Path(variant.path).is_file() and variant.selection_parent_id in {c.id for c in clips}
    assert path.read_bytes() == b"original"


@pytest.mark.parametrize("count,seconds,fill,expected", [
    (3, 45, True, ["trade", "death"]), (3, 45, False, ["trade"]),
    (2, 45, True, ["trade", "death"]), (3, 30, True, ["trade", "death"]),
    (3, 33, True, ["trade", "death"]),
])
def test_both_selectors_spend_only_residual_slots_and_time_on_ordinary_deaths(
        tmp_path, count, seconds, fill, expected):
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"fixture for whole-file selection")
    trade = replace(item(path), id="trade", death_times=[113.])
    kill = replace(item(path, start=200, candidate="single", times=(210.,)), id="kill",
                   kind="kill", confidence=.6)
    death = replace(item(path, start=300, candidate="death", times=(310.,)), id="death", kind="death")
    manual = replace(death, id="manual", kind="manual")
    clips = [manual, death, kill, trade]
    cfg = Config(max_clips=count, max_playback_seconds=seconds, play_death_fillers=fill)
    ready, variants = prepare_playlist(clips, cfg, tmp_path)
    fallback = select_clips(clips, "match", count, seconds, play_death_fillers=fill)
    assert [c.id for c in ready] == [c.id for c in fallback] == expected
    assert not variants


def test_confirmed_one_for_one_outranks_death_and_keeps_both_events_in_clipped_output(tmp_path):
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"readable selection fixture")
    burst = replace(item(path), id="burst", candidate_id="burst")
    trade = replace(item(path, start=200, candidate="trade", times=(210.,)), id="trade",
                    kind="kill", death_times=[208.], confidence=.65)
    death = replace(item(path, start=300, candidate="death", times=(310.,)), id="death", kind="death")
    clips = [death, trade, burst]
    cfg = Config(max_clips=2, max_playback_seconds=45, play_death_fillers=False)
    expected = ["burst", "trade"]
    assert [c.id for c in select_clips(clips, "match", 2, play_death_fillers=False)] == expected
    assert [c.id for c in prepare_playlist(clips, cfg, tmp_path)[0]] == expected
    cfg.max_playback_seconds = burst.duration + 6
    # The tail has the kill but cuts off the death.
    assert [c.id for c in prepare_playlist(clips, cfg, tmp_path)[0]] == ["burst"]


class ManualWorker:
    def __init__(self):
        self.future = None
        self.function = None
    def submit(self, function, *args, **kwargs):
        self.future = Future()
        self.function = lambda: function(*args, **kwargs)
        return self.future
    def close(self, timeout=0):
        return True


def controller_for(clips):
    aggregate = Aggregator()
    aggregate.add("match", "game", "kill", 105, .99)
    candidate = aggregate.add("match", "game", "kill", 112, .99)
    candidate.id = "chain"
    aggregate.close()
    return SimpleNamespace(match_id="match", source_epoch="epoch", mode="auto", phase="ended",
                           clips=clips, pending=[], inflight=None, playback_attempted=False,
                           aggregate=aggregate, highlights_ready=True, prepared_playlist=None)


def test_async_commit_supersedes_only_after_success_and_protects_sources(tmp_path):
    path = tmp_path/"source.mov"
    path.write_bytes(b"source")
    clip = item(path)
    c = controller_for([clip])
    worker, saved = ManualWorker(), []
    processor = HighlightProcessor(Config(source_name="game"), Journal(tmp_path/"journal"), saved.append,
                                   worker=worker, clock=lambda: 130.)
    processor.tick(c)
    assert processor.busy and processor.protected_clip_ids == {clip.id}
    assert clip.status == "saved" and not c.highlights_ready
    merged = replace(clip, id="merged", source_clip_ids=[clip.id], duration=12)
    worker.future.set_result(merged)
    processor.tick(c)
    assert c.clips[0].status == "superseded" and c.clips[0].superseded_by == "merged"
    assert c.clips[1].id == "merged" and saved == [merged]
    assert path.read_bytes() == b"source"
    rows = [json.loads(line) for line in processor.journal.clips_path.read_text().splitlines()]
    assert rows[0]["id"] == "merged" and rows[1]["status"] == "superseded"


def test_failed_merge_preserves_raws_and_new_match_completion_never_changes_new_queue(tmp_path):
    path = tmp_path/"source.mov"
    path.write_bytes(b"source")
    clip = item(path)
    c = controller_for([clip])
    worker = ManualWorker()
    processor = HighlightProcessor(Config(source_name="game"), Journal(tmp_path/"journal"), None,
                                   worker=worker, clock=lambda: 130.)
    processor.tick(c)
    worker.future.set_exception(ExportError("missing overlap"))
    processor.tick(c)
    assert c.clips[0].status == "saved" and not c.clips[0].superseded_by
    assert processor.job["role"] == "playlist"
    selected = [replace(clip, id="tail", selection_parent_id=clip.id)]
    c.match_id, c.clips, c.prepared_playlist = "new", [], None
    c.mode = "observe"
    worker.future.set_result((selected, selected))
    processor.tick(c)
    assert c.clips == [] and c.prepared_playlist is None


def test_timeout_releases_current_playback_without_discarding_originals(tmp_path):
    path = tmp_path/"source.mov"
    path.write_bytes(b"source")
    c = controller_for([item(path)])
    worker = ManualWorker()
    now = [130.]
    processor = HighlightProcessor(Config(source_name="game"), Journal(tmp_path/"journal"), None,
                                   worker=worker, clock=lambda: now[0])
    processor.tick(c)
    now[0] += 21
    processor.tick(c)
    assert processor.cancel_event.is_set() and c.highlights_ready
    assert c.clips[0].status == "saved"
    assert select_clips(c.clips, "match")


def test_cancelled_render_never_publishes_output(movies, tmp_path):
    _, chunks = movies
    cancel = threading.Event()
    cancel.set()
    from splatreplay.share_export import ExportCancelled
    with pytest.raises(ExportCancelled):
        assemble_encounter(chunks, [105, 112, 119, 126], Config(), tmp_path, cancel=cancel)
    assert not list(tmp_path.rglob("*.mp4"))


def test_cross_epoch_or_missing_first_kill_cannot_be_presented_as_complete(movies, tmp_path):
    _, chunks = movies
    with pytest.raises(ExportError, match="不同对局"):
        assemble_encounter([chunks[0], replace(chunks[1], source_epoch="other")],
                           [105, 112, 119], Config(), tmp_path)
    with pytest.raises(ExportError, match="完整保存"):
        assemble_encounter(chunks[1:], [105, 112, 119, 126], Config(), tmp_path)


def test_full_recording_pending_delays_final_selection_then_retries_failed_chain(tmp_path):
    path = tmp_path/"source.mov"
    path.write_bytes(b"source")
    clip = item(path)
    c = controller_for([clip])
    worker = ManualWorker()
    processor = HighlightProcessor(Config(source_name="game"), Journal(tmp_path/"journal"), None,
                                   worker=worker, clock=lambda: 130.)
    processor.tick(c, recording_pending=True)
    worker.future.set_exception(ExportError("unmatched overlap"))
    processor.tick(c, recording_pending=True)
    assert not processor.busy and not c.highlights_ready
    full = replace(clip, id="full", kind="full_match", duration=120, estimated_start=10)
    processor.add_source(full)
    processor.tick(c)
    assert processor.busy and processor.job["role"] == "encounter"
    assert processor.protected_clip_ids == {clip.id, "full"}


def test_controller_uses_materialized_tail_and_logs_the_parent_for_library(tmp_path):
    rig = Rig(tmp_path)
    rig.auto_match()
    path = tmp_path/"cut.mp4"
    path.write_bytes(b"media")
    c = rig.controller
    clip = replace(item(path), match_id=c.match_id, source=c.cfg.source_name,
                   source_epoch=c.source_epoch, duration=20, selection_parent_id="full-encounter")
    c.clips = [clip]
    c.prepared_playlist = [clip]
    c.highlights_ready = False
    rig.observe("match_end")
    c.tick()
    assert not c.playback_attempted
    c.highlights_ready = True
    c.tick()
    assert c.playback_attempted and c.selected_pool == [clip]
    selected = next(event for event in c.events if event["type"] == "playlist_selected")
    assert selected["clip_ids"] == ["full-encounter"]
    assert selected["ranges"] == [{"clip_id": "full-encounter", "start": clip.estimated_start,
                                    "end": clip.estimated_end}]


def test_configured_encounter_cap_includes_lead_in_and_tail(tmp_path):
    rig = Rig(tmp_path)
    rig.cfg.multikill_max_span = 20
    rig.cfg.highlight_pre_roll = 3
    rig.cfg.post_roll = 2
    rig.auto_match()
    assert rig.controller.aggregate.maximum_span == 15
    c = rig.controller.aggregate
    c.add("m", "game", "kill", 0, .99)
    first = c.add("m", "game", "kill", 7, .99)
    c.add("m", "game", "kill", 14, .99)
    assert c.add("m", "game", "kill", 21, .99) is None and first.closed


def test_late_merge_does_not_change_playout_or_resurrect_superseded_fragment(tmp_path):
    rig = Rig(tmp_path)
    rig.auto_match()
    rig.observe("kill")
    rig.tick(7)
    rig.observe("kill")
    rig.tick(2)
    rig.saved("raw.mkv")
    rig.observe("match_end")
    c, worker = rig.controller, ManualWorker()
    processor = HighlightProcessor(rig.cfg, c.journal, None, worker=worker, clock=rig.clock)
    processor.tick(c)
    original = c.clips[0]
    rig.clock.advance(21)
    rig.observe()
    processor.tick(c)
    c.tick()
    rig.tick()
    assert c.mode == "replay" and c.playing is original
    old_path = c.playing.path
    merged = replace(original, id="late-merged", path=str(rig.file("merged.mp4")),
                     source_clip_ids=[original.id])
    worker.future.set_result(merged)
    processor.tick(c)
    assert c.playing is original and c.playing.path == old_path
    assert all(clip.id != "late-merged" for clip in c.clips)
    assert original.status == "superseded" and original.superseded_by == "late-merged"
    c.play_confirmed = True
    rig.clock.advance(15)
    rig.observe()
    rig.obs.media_state = "OBS_MEDIA_STATE_ENDED"
    rig.event("MediaInputPlaybackEnded", inputName=rig.cfg.media_input)
    rows = [json.loads(line) for line in c.journal.clips_path.read_text().splitlines()]
    latest = next(row for row in reversed(rows) if row["id"] == original.id)
    assert latest["status"] == "superseded" and latest["played"]


def test_late_merge_preserves_played_flag_and_never_adds_clip_to_manual_review(tmp_path):
    path = tmp_path/"source.mov"
    path.write_bytes(b"source")
    original = item(path)
    c, worker = controller_for([original]), ManualWorker()
    processor = HighlightProcessor(Config(source_name="game"), Journal(tmp_path/"journal"), None,
                                   worker=worker, clock=lambda: 130.)
    processor.tick(c)
    original.played = True
    c.mode, c.playback_attempted = "replay", True
    merged = replace(original, id="merged", played=False, source_clip_ids=[original.id])
    worker.future.set_result(merged)
    processor.tick(c)
    assert c.clips == [original] and c.prepared_playlist is None
    latest = json.loads(processor.journal.clips_path.read_text().splitlines()[-1])
    assert latest["status"] == "superseded" and latest["played"]


def test_automatic_encoder_does_not_wait_for_manual_share_slot(movies, tmp_path):
    from splatreplay.share_export import _ENCODE_SLOT
    _, chunks = movies
    assert _ENCODE_SLOT.acquire(timeout=1)
    try:
        result = assemble_encounter([chunks[0]], [105, 112], Config(), tmp_path)
        assert result.duration == pytest.approx(12, abs=.08)
    finally:
        _ENCODE_SLOT.release()


def test_waiting_for_automatic_slot_can_be_cancelled(movies, tmp_path):
    from splatreplay.highlights import _HIGHLIGHT_SLOT
    from splatreplay.share_export import ExportCancelled
    _, chunks = movies
    cancel = threading.Event()
    cancel.set()
    assert _HIGHLIGHT_SLOT.acquire(timeout=1)
    try:
        with pytest.raises(ExportCancelled):
            assemble_encounter([chunks[0]], [105, 112], Config(), tmp_path, cancel=cancel)
        assert not list(tmp_path.rglob("*.mp4"))
    finally:
        _HIGHLIGHT_SLOT.release()


def test_next_match_cancels_old_encoder_without_blocking_new_control(tmp_path):
    path = tmp_path/"source.mov"
    path.write_bytes(b"source")
    c, worker = controller_for([item(path)]), ManualWorker()
    processor = HighlightProcessor(Config(source_name="game"), Journal(tmp_path/"journal"), None,
                                   worker=worker, clock=lambda: 130.)
    processor.tick(c)
    c.match_id = "next-match"
    c.phase = "in_match"
    processor.tick(c)
    assert processor.cancel_event.is_set() and c.highlights_ready


@pytest.mark.parametrize("merged_duration,expected", [(26., "merged"), (60., "source")])
def test_completion_exactly_after_deadline_keeps_a_playable_fallback(tmp_path, merged_duration, expected):
    path = tmp_path/"source.mov"
    path.write_bytes(b"source")
    original = item(path)
    c, worker = controller_for([original]), ManualWorker()
    now = [130.]
    processor = HighlightProcessor(Config(source_name="game"), Journal(tmp_path/"journal"), None,
                                   worker=worker, clock=lambda: now[0])
    processor.tick(c)
    now[0] = 151.
    merged = replace(original, id="merged", duration=merged_duration, source_clip_ids=[original.id])
    worker.future.set_result(merged)
    processor.tick(c)
    assert c.highlights_ready and c.prepared_playlist
    assert c.prepared_playlist[0].id == expected
    assert original.status == "superseded"
    if expected == "source":
        assert c.prepared_playlist[0] is original
        assert c.prepared_playlist[0].superseded_by == "merged"


def test_finished_budget_variant_at_deadline_can_be_selected_without_more_waiting(tmp_path):
    path = tmp_path/"source.mov"
    path.write_bytes(b"source")
    original = item(path)
    c, worker = controller_for([original]), ManualWorker()
    c.aggregate.candidates.clear()
    now = [130.]
    processor = HighlightProcessor(Config(source_name="game"), Journal(tmp_path/"journal"), None,
                                   worker=worker, clock=lambda: now[0])
    processor.tick(c)
    assert processor.job["role"] == "playlist"
    variant = replace(original, id="tail", selection_parent_id=original.id, duration=10)
    now[0] = 151.
    worker.future.set_result(([variant], [variant]))
    processor.tick(c)
    assert c.highlights_ready and c.prepared_playlist == [variant]


@pytest.mark.parametrize("change,accepted", [("metadata", True), ("bytes", False), ("replacement", False)])
def test_real_encode_allows_only_ctime_changes_with_identical_content(movies, tmp_path, monkeypatch,
                                                                    change, accepted):
    import splatreplay.highlights as highlights
    source = tmp_path/"source.mp4"
    shutil.copyfile(movies[1][0].path, source)
    clip = replace(movies[1][0], path=str(source))
    baseline = source.stat()
    original_bytes = source.read_bytes()
    original_run = highlights._run
    def encode_then_change(*args, **kwargs):
        result = original_run(*args, **kwargs)
        if change == "metadata":
            source.chmod(0o400)
            source.chmod(0o600)
        elif change == "bytes":
            # Same inode, size and restored mtime. Only content hashing can
            # distinguish this actual mutation from benign metadata changes.
            changed = bytearray(original_bytes)
            changed[len(changed)//2] ^= 1
            source.write_bytes(changed)
            os.utime(source, ns=(baseline.st_atime_ns, baseline.st_mtime_ns))
        else:
            replacement = tmp_path/"replacement.mp4"
            replacement.write_bytes(original_bytes)
            os.utime(replacement, ns=(baseline.st_atime_ns, baseline.st_mtime_ns))
            replacement.replace(source)
        assert source.stat().st_ctime_ns != baseline.st_ctime_ns
        return result
    monkeypatch.setattr(highlights, "_run", encode_then_change)
    if accepted:
        result = assemble_encounter([clip], [105, 112], Config(), tmp_path/"rendered")
        assert probe_media(result.path).duration == pytest.approx(12, abs=.08)
        assert source.read_bytes() == original_bytes
    else:
        with pytest.raises(ExportError, match="原片发生变化"):
            assemble_encounter([clip], [105, 112], Config(), tmp_path/"rendered")
        assert not list((tmp_path/"rendered").rglob("*.mp4"))


def test_relative_data_directory_outputs_register_with_strict_archive_identity(movies, tmp_path):
    from splatreplay.storage import ArchiveStore, read_archive_index
    base = tmp_path/"config"
    base.mkdir()
    cfg = Config(data_dir="../data", _base_dir=base, max_playback_seconds=8)
    directory = cfg.path(cfg.data_dir)
    journal, archive = Journal(directory), ArchiveStore(directory)
    original = movies[1][0]
    combined = assemble_encounter([original], [105, 112], cfg, directory)
    journal.clip(combined)
    assert Path(combined.path) == Path(combined.path).resolve()
    assert archive.register_saved(combined)
    selected, variants = prepare_playlist([combined], cfg, directory)
    assert len(selected) == len(variants) == 1
    tail = variants[0]
    assert tail.duration == pytest.approx(8, abs=.08) and tail.selection_parent_id == combined.id
    assert Path(tail.path) == Path(tail.path).resolve()
    journal.clip(tail)
    assert archive.register_saved(tail)
    owned = read_archive_index(directory)["owned"]
    assert set(owned) == {combined.id, tail.id}
    assert Path(owned[combined.id]["path"]).is_file() and Path(owned[tail.id]["path"]).is_file()
