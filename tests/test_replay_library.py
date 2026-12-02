from dataclasses import asdict, replace
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from splatreplay.clips import Clip
from splatreplay.replay_library import ensure_thumbnail, load_library, referenced_media_paths


def make_clip(tmp_path, number=1, **updates):
    path = tmp_path / f"clip-{number}.avi"
    path.write_bytes(b"saved media")
    values = dict(id=f"c{number}", candidate_id=f"candidate{number}", match_id="m1", source="Game",
                  kind="death", count=1, event_times=[20.], confidence=.99, requested_at=22.,
                  completed_at=23., estimated_start=8., estimated_end=23., path=str(path), duration=15.)
    values.update(updates)
    return Clip(**values)


def journal(tmp_path, clips, events=()):
    (tmp_path / "clips.jsonl").write_text("\n".join(json.dumps(asdict(clip)) for clip in clips) + "\n")
    (tmp_path / "events.jsonl").write_text("\n".join(json.dumps(event) for event in events) + "\n")


def detection(kind, at, count=1, **extra):
    return dict(type="detection", match_id="m1", source="Game", kind=kind, observed_at=at,
                count=count, confidence=.99, **extra)


def test_filler_preference_changes_suggestions_but_keeps_saved_deaths_and_past_playlist(tmp_path):
    death = make_clip(tmp_path)
    journal(tmp_path, [death])
    assert load_library(tmp_path, play_death_fillers=True)[0].clips[0].selected_rank == 1
    [entry] = load_library(tmp_path, play_death_fillers=False)[0].clips
    assert entry.available and not entry.selected_rank
    journal(tmp_path, [death], [dict(type="playlist_selected", match_id="m1", clip_ids=[death.id])])
    [entry] = load_library(tmp_path, play_death_fillers=False)[0].clips
    assert entry.selected_rank == 1 and entry.selection_basis == "当局自动精选"


def test_trade_title_keeps_three_kill_burst_when_last_notification_follows_death(tmp_path):
    clip = make_clip(tmp_path, kind="multikill", count=3, event_times=[10., 10.2, 18.95],
                     encounter_times=[10., 10.2, 18.95], death_times=[17.7])
    events = [detection("kill", 10), detection("kill", 10.2), detection("death", 17.7),
              detection("kill", 18.95), detection("kill", 18.5, 0, uncertain=True)]
    journal(tmp_path, [clip], events)
    entry = load_library(tmp_path)[0].clips[0]
    assert entry.title == "连杀后阵亡 · 识别 3 杀 / 1 次阵亡"
    assert entry.event_summary["multikill_count"] == 3
    journal(tmp_path, [clip])  # Persisted metadata also describes it after restart.
    entry = load_library(tmp_path)[0].clips[0]
    assert entry.event_summary["death_count"] == 1 and entry.event_summary["multikill_count"] == 3


def test_timeline_classifies_confirmed_exchanges_independently_of_capture_trigger(tmp_path):
    death = make_clip(tmp_path)
    # The last hit can be reported after the player's death.
    journal(tmp_path, [death], [detection("death", 20.), detection("kill", 20.6)])
    [entry] = load_library(tmp_path)[0].clips
    assert entry.timeline_kind == "trade" and entry.clip.kind == "death"
    assert replace(entry, clip=replace(death, kind="kill")).timeline_kind == "trade"
    for kind in ("multikill", "full_match", "manual"):
        assert replace(entry, clip=replace(death, kind=kind)).timeline_kind == kind
    assert replace(entry, manual=True).timeline_kind == "manual"
    assert replace(entry, event_summary={"death_count": 1}).timeline_kind == "death"
    journal(tmp_path, [death], [detection("kill", 18., uncertain=True)])
    assert load_library(tmp_path)[0].clips[0].timeline_kind == "death"
    journal(tmp_path, [death], [detection("kill", 18.), detection("kill", 19.)])
    assert load_library(tmp_path)[0].clips[0].timeline_kind == "multikill"


def test_all_saved_clips_survive_restart_and_updates_do_not_reorder_matches(tmp_path):
    clips = [make_clip(tmp_path, number) for number in range(1, 6)]
    newest = make_clip(tmp_path, 6, match_id="m2")
    update = make_clip(tmp_path, 1, played=True)
    journal(tmp_path, [*clips, newest, update])
    (tmp_path / "clips.jsonl").open("a").write('{"partial":')
    groups = load_library(tmp_path)
    assert [group.match_id for group in groups] == ["m2", "m1"]
    assert len(groups[1].clips) == 5
    assert next(entry for entry in groups[1].clips if entry.clip_id == "c1").clip.played
    assert load_library(tmp_path) == groups


def test_duplicate_path_keeps_last_id_and_deleted_file_returns_when_restored(tmp_path):
    first = make_clip(tmp_path)
    duplicate = make_clip(tmp_path, 2, path=first.path)
    absent = make_clip(tmp_path, 3)
    Path(absent.path).unlink()
    journal(tmp_path, [first, duplicate, absent])
    history = (tmp_path / "clips.jsonl").read_bytes()
    entries = load_library(tmp_path)[0].clips
    assert {entry.clip_id for entry in entries} == {"c2"}
    assert absent.path in referenced_media_paths(tmp_path)
    Path(absent.path).write_bytes(b"restored media")
    entries = load_library(tmp_path)[0].clips
    assert {entry.clip_id for entry in entries} == {"c2", "c3"}
    assert next(entry for entry in entries if entry.clip_id == "c3").available
    assert (tmp_path / "clips.jsonl").read_bytes() == history


def test_empty_matches_disappear_but_existing_unplayable_files_are_visible(tmp_path):
    deleted = make_clip(tmp_path, 1, match_id="deleted-match")
    empty = make_clip(tmp_path, 2, match_id="kept-match")
    Path(deleted.path).unlink()
    Path(empty.path).write_bytes(b"")
    journal(tmp_path, [deleted, empty])
    groups = load_library(tmp_path)
    assert [group.match_id for group in groups] == ["kept-match"]
    assert [entry.clip_id for entry in groups[0].clips] == [empty.id]
    assert not groups[0].clips[0].available


def test_deleted_original_keeps_usable_favorite_until_both_copies_are_gone(tmp_path):
    from splatreplay.storage import set_favorite
    clip = make_clip(tmp_path)
    journal(tmp_path, [clip])
    original = load_library(tmp_path)[0].clips[0]
    favorite = set_favorite(tmp_path, original, tmp_path / "permanent")
    favorite_path = Path(favorite["path"])
    Path(clip.path).unlink()
    entries = load_library(tmp_path)[0].clips
    assert len(entries) == 1 and entries[0].clip_id == clip.id
    assert entries[0].favorite and entries[0].available
    assert entries[0].path == favorite_path
    assert referenced_media_paths(tmp_path) == {clip.path, str(favorite_path)}
    favorite_path.unlink()
    assert load_library(tmp_path) == []
    # Restoring the original is useful even if the favorite copy needs repair.
    Path(clip.path).write_bytes(b"restored original")
    restored = load_library(tmp_path)[0].clips[0]
    assert restored.clip_id == clip.id and restored.available and restored.path == Path(clip.path)


@pytest.mark.parametrize("duration,available", [(15., True), (121., True), (7200., True),
                                              (7200.1, True), (7260., True), (7260.1, False)])
def test_full_match_duration_and_recommendations_are_separate_from_short_clips(tmp_path, duration, available):
    full = make_clip(tmp_path, 1, kind="full_match", count=0, event_times=[], duration=duration,
                     estimated_start=0, estimated_end=duration)
    highlight = make_clip(tmp_path, 2)
    journal(tmp_path, [highlight, full], [detection("kill", 10, count=2), detection("death", 20)])
    group = load_library(tmp_path, max_seconds=8000, max_clip_seconds=8000)[0]
    assert [entry.clip_id for entry in group.clips] == [full.id, highlight.id]
    recording, snippet = group.clips
    assert recording.available is available
    assert recording.duration_ms == round(duration * 1000)
    assert recording.title.startswith("整局录像")
    assert recording.selected_rank is None
    assert snippet.selected_rank == 1
    assert "1 场整局 · 1 段回放" in group.label


def test_full_match_does_not_change_the_existing_short_clip_duration_limit(tmp_path):
    journal(tmp_path, [make_clip(tmp_path, duration=121)])
    assert not load_library(tmp_path)[0].clips[0].available


def test_interrupted_full_match_title_and_recorded_selection_remain_explicit(tmp_path):
    full = make_clip(tmp_path, 1, kind="full_match", count=0, event_times=[], duration=600,
                     estimated_start=0, estimated_end=600, reason="用户停止自动")
    highlight = make_clip(tmp_path, 2)
    journal(tmp_path, [full, highlight], [dict(type="playlist_selected", match_id="m1", clip_ids=[highlight.id])])
    entries = load_library(tmp_path)[0].clips
    assert entries[0].title == "整局录像（中途结束）"
    assert entries[0].selected_rank is None
    assert entries[1].selected_rank == 1 and entries[1].selection_basis == "当局自动精选"


def test_titles_only_count_certain_events_in_same_match_source_and_clip_window(tmp_path):
    clip = make_clip(tmp_path)
    kill = detection("kill", 16, count=2)
    events = [kill, kill, detection("death", 20), detection("kill", 18, uncertain=True),
              detection("kill", 2), {**detection("kill", 15), "match_id": "another"},
              {**detection("kill", 15), "source": "Other"}, detection("results_team", 21, 32)]
    journal(tmp_path, [clip], events)
    entry = load_library(tmp_path)[0].clips[0]
    assert entry.title == "连杀后阵亡 · 识别 2 杀 / 1 次阵亡"
    assert entry.event_summary["kill_count"] == 2
    assert entry.event_summary["uncertain_count"] == 1


@pytest.mark.parametrize("kind,kills,deaths,expected", [
    ("kill", [16.], [], "kill"),
    ("kill", [16.], [16.4], "trade"),
    ("death", [16.], [21.], "kill_death"),
    ("death", [22.], [17.], "kill"),
    ("multikill", [14., 16.], [], "multikill"),
    ("multikill", [14., 16.], [21.], "multikill_death"),
    ("death", [], [21.], "death"),
])
def test_section_matches_recorded_outcome_and_previous_favorite_titles(tmp_path, kind, kills, deaths, expected):
    clip = make_clip(tmp_path, kind=kind, count=len(kills) or 1,
                     event_times=deaths if kind == "death" else kills, death_times=deaths)
    records = [detection("kill", at) for at in kills] + [detection("death", at) for at in deaths]
    journal(tmp_path, [clip], records)
    [entry] = load_library(tmp_path)[0].clips
    assert entry.section_kind == expected
    legacy_summary = dict(entry.event_summary)
    del legacy_summary["result_kind"]
    assert replace(entry, favorite=True, event_summary=legacy_summary).section_kind == expected
    assert replace(entry, manual=True).section_kind == "manual"
    assert replace(entry, clip=replace(clip, kind="full_match")).section_kind == "full_match"


def test_spaced_kills_are_not_fabricated_into_multikill(tmp_path):
    journal(tmp_path, [make_clip(tmp_path)], [detection("kill", 8), detection("kill", 19), detection("death", 20)])
    entry = load_library(tmp_path)[0].clips[0]
    assert "连杀" not in entry.title
    assert entry.event_summary["multikill_count"] == 1


def test_saved_multikill_fallback_and_bad_numeric_rows(tmp_path):
    clip = make_clip(tmp_path, kind="multikill", count=2, event_times=[15., 17.])
    journal(tmp_path, [clip])
    bad = asdict(clip)
    bad.update(id="bad", duration=float("nan"))
    with (tmp_path / "clips.jsonl").open("a") as stream:
        stream.write(json.dumps(bad) + "\n")
    entry = load_library(tmp_path)[0].clips[0]
    assert entry.event_summary["kill_count"] == 2
    assert entry.title.startswith("连续击倒")


def test_thumbnail_generated_from_real_video_and_cached_without_touching_media(tmp_path):
    clip = make_clip(tmp_path, duration=1, estimated_start=19, estimated_end=20)
    writer = cv2.VideoWriter(clip.path, cv2.VideoWriter_fourcc(*"MJPG"), 10, (160, 90))
    assert writer.isOpened()
    for i in range(10):
        writer.write(np.full((90, 160, 3), (i * 20, 80, 120), np.uint8))
    writer.release()
    before = Path(clip.path).stat()
    journal(tmp_path, [clip])
    entry = load_library(tmp_path)[0].clips[0]
    thumbnail = ensure_thumbnail(entry, tmp_path / "cache")
    assert thumbnail and cv2.imread(str(thumbnail)).shape == (216, 384, 3)
    stamp = thumbnail.stat().st_mtime_ns
    assert ensure_thumbnail(entry, tmp_path / "cache") == thumbnail
    assert thumbnail.stat().st_mtime_ns == stamp
    assert Path(clip.path).stat().st_mtime_ns == before.st_mtime_ns


def test_full_match_thumbnail_and_manual_duration_probe_exceed_short_clip_cap(tmp_path):
    from dataclasses import replace
    from types import SimpleNamespace
    from splatreplay.clips import FULL_MATCH_MAX_DURATION, media_duration
    from splatreplay.review import ManualReview
    clip = make_clip(tmp_path, kind="full_match", count=0, event_times=[], duration=121,
                     estimated_start=0, estimated_end=121)
    writer = cv2.VideoWriter(clip.path, cv2.VideoWriter_fourcc(*"MJPG"), 1, (160, 90))
    assert writer.isOpened()
    for i in range(121):
        writer.write(np.full((90, 160, 3), (i, 80, 120), np.uint8))
    writer.release()
    journal(tmp_path, [clip])
    entry = load_library(tmp_path)[0].clips[0]
    assert entry.available and entry.selected_rank is None
    with pytest.raises(ValueError, match="时长异常"):
        media_duration(entry.path)
    assert media_duration(entry.path, max_seconds=FULL_MATCH_MAX_DURATION) == pytest.approx(121.)
    review = ManualReview(SimpleNamespace(cfg=SimpleNamespace(source_name="Game")))
    review._validate_entry(entry)
    with pytest.raises(ValueError, match="时长异常"):
        review._validate_entry(replace(entry, clip=replace(entry.clip, kind="death")))
    thumbnail = ensure_thumbnail(entry, tmp_path / "cache")
    assert thumbnail and cv2.imread(str(thumbnail)).shape == (216, 384, 3)


def test_merged_original_is_hidden_but_a_valid_favorite_copy_stays_playable(tmp_path):
    from dataclasses import replace
    from splatreplay.storage import set_favorite
    clip = make_clip(tmp_path)
    journal(tmp_path, [clip])
    original = load_library(tmp_path)[0].clips[0]
    favorite = set_favorite(tmp_path, original, tmp_path / "permanent")
    merged = make_clip(tmp_path, 2, kind="multikill", count=4, event_times=[10, 16, 22, 28],
                       estimated_start=7, estimated_end=30, duration=23)
    journal(tmp_path, [replace(clip, status="superseded", superseded_by=merged.id), merged])
    entries = load_library(tmp_path)[0].clips
    kept = next(entry for entry in entries if entry.clip_id == clip.id)
    assert kept.favorite and kept.available and kept.clip.status == "saved"
    Path(favorite["path"]).unlink()
    assert [entry.clip_id for entry in load_library(tmp_path)[0].clips] == [merged.id]


def test_internal_selection_files_are_hidden_and_chain_title_counts_every_kill(tmp_path):
    merged = make_clip(tmp_path, kind="multikill", count=4, event_times=[10, 16, 22, 28],
                       encounter_times=[10, 16, 22, 28], estimated_start=7, estimated_end=30, duration=23)
    trimmed = make_clip(tmp_path, 2, selection_parent_id=merged.id)
    journal(tmp_path, [merged, trimmed])
    entries = load_library(tmp_path)[0].clips
    assert len(entries) == 1
    assert entries[0].event_summary["multikill_count"] == 4
    assert "4 杀" in entries[0].title


@pytest.mark.parametrize("field,value", [("source_epoch", []), ("superseded_by", {}),
    ("selection_parent_id", 1), ("encounter_times", [float("nan")]), ("source_clip_ids", [None]),
    ("death_times", {}), ("death_times", [float("inf")]), ("death_times", [True])])
def test_bad_optional_timeline_metadata_does_not_break_library(tmp_path, field, value):
    clip = make_clip(tmp_path)
    journal(tmp_path, [clip])
    invalid = asdict(clip)
    invalid.update(id="broken", **{field: value})
    with (tmp_path / "clips.jsonl").open("a") as stream:
        stream.write(json.dumps(invalid)+"\n")
    assert [entry.clip_id for entry in load_library(tmp_path)[0].clips] == [clip.id]


def test_repair_and_new_selection_do_not_change_original_full_match_date_or_order(tmp_path):
    from dataclasses import replace
    from datetime import datetime
    import os
    full = make_clip(tmp_path, 1, kind="full_match", count=0, event_times=[])
    old = make_clip(tmp_path, 2)
    newer_match = make_clip(tmp_path, 3, match_id="m2")
    stamps = {full.path: 1_790_000_000., old.path: 1_790_000_050., newer_match.path: 1_790_000_200.}
    for path, stamp in stamps.items():
        os.utime(path, (stamp, stamp))
    journal(tmp_path, [full, old, newer_match])
    before = load_library(tmp_path)
    old_group = next(g for g in before if g.match_id == "m1")
    assert old_group.created_at == stamps[full.path]
    merged = make_clip(tmp_path, 4, source_clip_ids=[old.id])
    selected = make_clip(tmp_path, 5, source_clip_ids=[merged.id], selection_parent_id=merged.id)
    for clip in (merged, selected):
        os.utime(clip.path, (1_800_000_000., 1_800_000_000.))
    journal(tmp_path, [full, old, newer_match, merged, selected,
                       replace(old, status="superseded", superseded_by=merged.id)])
    after = load_library(tmp_path)
    assert [g.match_id for g in after] == [g.match_id for g in before] == ["m2", "m1"]
    repaired = next(g for g in after if g.match_id == "m1")
    assert repaired.created_at == old_group.created_at
    assert repaired.label.startswith(datetime.fromtimestamp(stamps[full.path]).strftime("%m月%d日 %H:%M"))
    assert {p: Path(p).stat().st_mtime for p in stamps} == stamps


def test_no_full_match_uses_original_capture_date_after_cache_cleanup_and_favoriting(tmp_path):
    from dataclasses import replace
    import os
    from splatreplay.storage import ArchiveStore, set_favorite
    original = make_clip(tmp_path, 1)
    stamp = 1_790_000_100.
    os.utime(original.path, (stamp, stamp))
    journal(tmp_path, [original])
    ArchiveStore(tmp_path).register_saved(original)
    favorite = set_favorite(tmp_path, load_library(tmp_path)[0].clips[0], tmp_path/"permanent")
    merged = make_clip(tmp_path, 2, source_clip_ids=[original.id])
    os.utime(merged.path, (1_800_000_000., 1_800_000_000.))
    journal(tmp_path, [original, merged, replace(original, status="superseded", superseded_by=merged.id)])
    Path(original.path).unlink()
    group = load_library(tmp_path)[0]
    assert group.created_at == stamp
    assert any(e.favorite and e.path == Path(favorite["path"]) for e in group.clips)
    # The ownership audit keeps the date even if the independent favorite also disappears.
    Path(favorite["path"]).unlink()
    group = load_library(tmp_path)[0]
    assert [e.clip_id for e in group.clips] == [merged.id]
    assert group.created_at == stamp
