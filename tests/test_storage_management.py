from datetime import date, datetime, time
from dataclasses import replace
import json
from pathlib import Path

import pytest

from splatreplay.clips import Journal
from splatreplay.library_actions import prepare_trash, trash_prepared
from splatreplay.replay_library import load_library
from splatreplay.storage import ArchiveStore, managed_cache_bytes, set_favorite
from splatreplay.storage_management import filter_managed_recordings, list_managed_recordings
from test_storage import clip_at


def save(directory, number, kind, day, match):
    clip = clip_at(directory, number, match)
    clip.kind = kind
    Journal(directory).clip(clip)
    assert ArchiveStore(directory).register_saved(clip, now=datetime.combine(day, time(12)).timestamp())
    return clip


def test_filters_and_moves_only_registered_selected_originals(tmp_path):
    first, second, last = (date(2026, 10, n) for n in (1, 2, 3))
    short = save(tmp_path, 1, "death", first, "a")
    full = save(tmp_path, 2, "full_match", second, "a")
    save(tmp_path, 3, "manual", last, "b")
    extra = tmp_path / "手动直播录制.mov"
    extra.write_bytes(b"manual")
    entry = next(e for g in load_library(tmp_path) for e in g.clips if e.clip_id == full.id)
    favorite = Path(set_favorite(tmp_path, entry, tmp_path / "likes")["path"])
    rows = list_managed_recordings(tmp_path)
    assert [r.clip_id for r in rows] == ["c3", "c2", "c1"]
    assert [r.clip_id for r in filter_managed_recordings(rows, {"clip"}, first, second)] == [short.id]
    targets = filter_managed_recordings(rows, {"full"}, second, second)
    assert len(targets) == 1 and targets[0].size_bytes == 100
    plan = prepare_trash(tmp_path, targets)
    assert set(plan.clip_ids) == {full.id}
    dest = (tmp_path / "test-trash.mov").resolve()
    def move(path):
        path.rename(dest)
        return True, str(dest)
    result, = trash_prepared(tmp_path, plan, move_to_trash=move)
    assert result.moved and result.favorite_kept and dest.exists() and favorite.exists()
    assert extra.exists() and Path(short.path).is_file()
    assert {r.clip_id for r in list_managed_recordings(tmp_path)} == {"c1", "c3"}


def test_snapshot_rejects_replaced_original_and_active_reference(tmp_path):
    clip = save(tmp_path, 1, "death", date.today(), "a")
    rows = list_managed_recordings(tmp_path)
    assert not prepare_trash(tmp_path, rows, protected_clip_ids={clip.id}).items
    path = Path(clip.path)
    path.rename(tmp_path / "previous.mov")
    path.write_bytes(b"replacement")
    assert not list_managed_recordings(tmp_path)
    assert not prepare_trash(tmp_path, rows).items
    assert path.read_bytes() == b"replacement"


def test_legacy_selection_cuts_are_hidden_and_still_cleaned(tmp_path):
    original = save(tmp_path, 1, "death", date.today(), "a")
    path = tmp_path / "SplaReplay" / "选播" / original.match_id / "2026-11-29_阵亡复盘_选播_cut.mp4"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"temporary cut")
    cut = replace(original, id="cut", path=str(path), selection_parent_id=original.id, source_clip_ids=[original.id])
    Journal(tmp_path).clip(cut)
    store = ArchiveStore(tmp_path)
    assert store.register_saved(cut)
    assert [row.clip_id for row in list_managed_recordings(tmp_path)] == [original.id]
    assert store.cleanup_selections()["deleted"] == [cut.id]
    assert not path.exists() and Path(original.path).is_file()


def test_quota_excludes_favorites_unregistered_and_missing_originals(tmp_path):
    full = save(tmp_path, 1, "full_match", date.today(), "a")
    short = save(tmp_path, 2, "death", date.today(), "a")
    entry = next(e for group in load_library(tmp_path) for e in group.clips if e.clip_id == short.id)
    favorite = Path(set_favorite(tmp_path, entry, tmp_path / "likes")["path"])
    extra = tmp_path / "personal.mov"
    extra.write_bytes(b"x" * 1000)
    assert favorite.is_file() and managed_cache_bytes(tmp_path) == 200
    Path(full.path).unlink()
    assert managed_cache_bytes(tmp_path) == 100
    Path(short.path).rename(tmp_path / "old.mov")
    Path(short.path).write_bytes(b"x" * 100)
    assert managed_cache_bytes(tmp_path) == 0 and favorite.is_file() and extra.is_file()


def test_partial_invalid_index_entries_do_not_hide_valid_rows_or_expose_unknown_paths(tmp_path):
    save(tmp_path, 1, "death", date.today(), "a")
    index_path = tmp_path / "archive-index.json"
    index = json.loads(index_path.read_text())
    index["owned"]["broken"] = {"path": [], "identity": "lost"}
    index["favorites"]["broken"] = {"path": []}
    index_path.write_text(json.dumps(index))
    assert [row.clip_id for row in list_managed_recordings(tmp_path)] == ["c1"]


def test_overview_uses_structured_counts_and_preserves_custom_match_titles(tmp_path):
    from splatreplay.desktop_shell import _recent_match_copy
    from splatreplay.replay_library import MatchGroup
    save(tmp_path, 1, "death", date.today(), "a")
    save(tmp_path, 2, "full_match", date.today(), "a")
    group, = load_library(tmp_path)
    title, detail = _recent_match_copy(group, group.clips)
    assert "整局" not in title and "回放" not in title
    assert detail == "1 段回放 · 1 段整局录像"
    custom = MatchGroup("custom", "第 1 场整局训练", 0, group.clips, photos=[group.clips[0].clip])
    title, detail = _recent_match_copy(custom, custom.clips)
    assert title == custom.label and detail.endswith("1 张截图")


@pytest.mark.parametrize("policy, expected", [("oldest", {"c1", "c2"}), ("full_first", {"c2"})])
def test_capacity_policy_at_byte_boundary(tmp_path, policy, expected):
    for n, kind, match in ((1, "death", "a"), (2, "full_match", "a"), (3, "full_match", "b")):
        save(tmp_path, n, kind, date(2026, 10, n), match)
    report = ArchiveStore(tmp_path).cleanup(max_gb=200 / 1024**3, policy=policy)
    assert set(report["deleted"]) == expected and not report["over_limit"]
    assert report["remaining_bytes"] == 300 - 100 * len(expected)
    assert not ArchiveStore(tmp_path).cleanup(max_gb=200 / 1024**3, policy=policy)["deleted"]


def test_age_and_count_keep_match_level_protection_in_full_first_mode(tmp_path):
    for n, kind, match in ((1, "death", "a"), (2, "full_match", "a"), (3, "full_match", "b")):
        save(tmp_path, n, kind, date(2026, 10, n), match)
    store = ArchiveStore(tmp_path)
    report = store.cleanup(policy="full_first", max_gb=200 / 1024**3, protected_clip_ids={"c1"})
    assert report["deleted"] == ["c3"] and Path(tmp_path / "replay-2.mov").is_file()
    report = store.cleanup(policy="full_first", max_days=1, now=datetime(2026, 10, 10).timestamp())
    assert set(report["deleted"]) == {"c1", "c2"}
