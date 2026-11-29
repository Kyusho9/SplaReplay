from dataclasses import asdict
import json
from pathlib import Path

import pytest

from splatreplay.clips import Clip, Journal
from splatreplay.obs import OBSError
from splatreplay.replay_library import load_library
from splatreplay.storage import (ArchiveStore, StorageError, read_archive_index, read_record_directory,
                                set_favorite, set_record_directory)


def clip_at(tmp_path, number=1, match=None):
    path = tmp_path / f"replay-{number}.mov"
    path.write_bytes(bytes([number]) * 100)
    return Clip(f"c{number}", f"candidate-{number}", match or f"m{number}", "Game", "death", 1,
                [20.], .99, 22., 23., 8., 23., str(path), 15.)


def register(tmp_path, number=1, match=None, at=None):
    clip = clip_at(tmp_path, number, match)
    Journal(tmp_path).clip(clip)
    store = ArchiveStore(tmp_path)
    store.register_saved(clip, now=number if at is None else at)
    return clip


def test_registration_requires_exact_journaled_save_and_is_idempotent(tmp_path):
    clip = clip_at(tmp_path)
    store = ArchiveStore(tmp_path)
    with pytest.raises(StorageError, match="尚未登记"):
        store.register_saved(clip)
    Journal(tmp_path).clip(clip)
    assert store.register_saved(clip)
    assert not store.register_saved(clip)
    clip.source = "Changed"
    with pytest.raises(StorageError, match="尚未登记"):
        store.register_saved(clip)


def test_default_keeps_fifty_matches_and_never_scans_other_files(tmp_path):
    clips = [register(tmp_path, n) for n in range(1, 52)]
    other = tmp_path / "full-game.mov"
    other.write_bytes(b"user-owned full recording")
    legacy = clip_at(tmp_path, 80)
    Journal(tmp_path).clip(legacy)
    report = ArchiveStore(tmp_path).cleanup()
    assert report["deleted"] == ["c1"]
    assert report["remaining_matches"] == 50
    assert not Path(clips[0].path).exists()
    assert other.exists() and Path(legacy.path).exists()
    assert all(Path(c.path).exists() for c in clips[1:])


def test_retention_deletes_whole_matches_oldest_first(tmp_path):
    first = register(tmp_path, 1, "old", at=100)
    second = register(tmp_path, 2, "old", at=105)
    register(tmp_path, 3, "new", at=200)
    report = ArchiveStore(tmp_path).cleanup(max_matches=1)
    assert report["deleted"] == [first.id, second.id]
    assert report["bytes_freed"] == 200


@pytest.mark.parametrize("protection", ["clip", "match", "path", "flag"])
def test_active_reference_protects_whole_match(tmp_path, protection):
    clip = register(tmp_path, 1, "old")
    register(tmp_path, 2, "old")
    register(tmp_path, 3, "new")
    kw = {}
    if protection == "flag":
        index = read_archive_index(tmp_path)
        index["owned"][clip.id]["clip"]["protected"] = True
        (tmp_path / "archive-index.json").write_text(json.dumps(index))
    else:
        key, value = {"clip": ("protected_clip_ids", clip.id), "match": ("protected_match_ids", clip.match_id),
                      "path": ("protected_paths", clip.path)}[protection]
        kw[key] = [value]
    report = ArchiveStore(tmp_path).cleanup(max_matches=1, protected_match_ids=["new"], **kw) if protection != "match" else (
        ArchiveStore(tmp_path).cleanup(max_matches=1, protected_match_ids=["old", "new"]))
    assert report["deleted"] == [] and report["over_limit"]
    assert Path(clip.path).exists()


@pytest.mark.parametrize("replacement", ["contents", "inode", "symlink", "parent_symlink"])
def test_replaced_files_or_directories_are_never_deleted(tmp_path, replacement):
    folder = tmp_path / "media"
    folder.mkdir()
    clip = clip_at(folder)
    Journal(tmp_path).clip(clip)
    ArchiveStore(tmp_path).register_saved(clip, now=1)
    register(tmp_path, 2)
    path = Path(clip.path)
    if replacement == "contents":
        path.write_bytes(b"new user content")
    elif replacement == "inode":
        swap = folder / "new.mov"
        swap.write_bytes(b"new recording")
        swap.replace(path)
    elif replacement == "symlink":
        target = folder / "other.mov"
        target.write_bytes(b"private recording")
        path.unlink()
        path.symlink_to(target)
    else:
        moved = tmp_path / "moved"
        folder.rename(moved)
        folder.symlink_to(moved, target_is_directory=True)
    report = ArchiveStore(tmp_path).cleanup(max_matches=1, protected_match_ids=["m2"])
    assert report["deleted"] == []
    assert path.exists()


def test_age_and_size_limits_with_protected_latest(tmp_path):
    register(tmp_path, 1, at=0)
    register(tmp_path, 2, at=100_000)
    register(tmp_path, 3, at=200_000)
    report = ArchiveStore(tmp_path).cleanup(max_days=1, now=200_001)
    assert report["deleted"] == ["c1", "c2"]
    register(tmp_path, 4, at=200_002)
    report = ArchiveStore(tmp_path).cleanup(max_gb=150 / 1024 ** 3, protected_match_ids=["m4"])
    assert report["deleted"] == ["c3"]


def test_favorite_copy_survives_cache_expiry_and_keeps_identity(tmp_path):
    original = register(tmp_path, 1)
    entry = load_library(tmp_path)[0].clips[0]
    result = set_favorite(tmp_path, entry, tmp_path / "likes")
    copy = Path(result["path"])
    assert copy != Path(original.path) and copy.read_bytes() == Path(original.path).read_bytes()
    register(tmp_path, 2)
    assert ArchiveStore(tmp_path).cleanup(max_matches=1)["deleted"] == [original.id]
    saved = next(e for group in load_library(tmp_path) for e in group.clips if e.clip_id == original.id)
    assert saved.favorite and saved.available and saved.path == copy
    assert saved.clip_id == entry.clip_id
    set_favorite(tmp_path, saved, enabled=False)
    assert copy.exists()
    assert original.id not in [e.clip_id for g in load_library(tmp_path) for e in g.clips]
    set_favorite(tmp_path, saved, enabled=True)
    assert next(e for g in load_library(tmp_path) for e in g.clips if e.clip_id == original.id).favorite


def test_cancel_favorite_retains_copy_and_original(tmp_path):
    clip = register(tmp_path)
    entry = load_library(tmp_path)[0].clips[0]
    favorite = set_favorite(tmp_path, entry)
    result = set_favorite(tmp_path, entry, enabled=False)
    assert result["file_kept"] and not result["favorite"]
    assert Path(favorite["path"]).exists() and Path(clip.path).exists()
    loaded = load_library(tmp_path)[0].clips[0]
    assert not loaded.favorite and loaded.path == Path(clip.path)


def test_lost_favorite_copy_protects_original(tmp_path):
    clip = register(tmp_path)
    entry = load_library(tmp_path)[0].clips[0]
    result = set_favorite(tmp_path, entry)
    Path(result["path"]).unlink()
    register(tmp_path, 2)
    report = ArchiveStore(tmp_path).cleanup(max_matches=1, protected_match_ids=["m2"])
    assert report["deleted"] == [] and Path(clip.path).exists()


def test_copy_failure_leaves_no_favorite_or_partial_copy(tmp_path, monkeypatch):
    register(tmp_path)
    entry = load_library(tmp_path)[0].clips[0]
    monkeypatch.setattr(ArchiveStore, "_write", lambda *_: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        set_favorite(tmp_path, entry, tmp_path / "likes")
    assert not list((tmp_path / "likes").iterdir())
    assert not read_archive_index(tmp_path)["favorites"]
    assert entry.path.exists()


def test_invalid_index_disables_cleanup_but_keeps_library_readable(tmp_path):
    clip = register(tmp_path)
    (tmp_path / "archive-index.json").write_text("{broken")
    with pytest.raises(StorageError, match="停止自动清理"):
        ArchiveStore(tmp_path).cleanup()
    assert Path(clip.path).exists()
    assert load_library(tmp_path)[0].clips[0].available


class FakeOBS:
    def __init__(self, directory):
        self.directory = str(directory)
        self.requests = []
        self.recording = self.streaming = self.buffer = False
        self.supported = True
        self.ignore_write = self.fail_write = False
        self.starts = 0
        self.start_after = 1

    def request(self, name, data=None):
        self.requests.append((name, data))
        if name == "GetVersion":
            return {"availableRequests": ["SetRecordDirectory"] if self.supported else []}
        if name == "GetRecordDirectory":
            return {"recordDirectory": self.directory}
        if name == "GetRecordStatus":
            return {"outputActive": self.recording}
        if name == "GetStreamStatus":
            return {"outputActive": self.streaming}
        if name == "GetReplayBufferStatus":
            return {"outputActive": self.buffer}
        if name == "StopReplayBuffer":
            self.buffer = False
        if name == "StartReplayBuffer":
            self.starts += 1
            self.buffer = self.starts >= self.start_after
        if name == "SetRecordDirectory":
            if self.fail_write:
                raise OBSError("write failed")
            if not self.ignore_write:
                self.directory = data["recordDirectory"]
        return {}


def test_read_and_write_record_directory_with_readback(tmp_path):
    obs = FakeOBS(tmp_path)
    assert read_record_directory(obs) == tmp_path
    target = tmp_path / "clips"
    assert set_record_directory(obs, target) == target
    assert target.is_dir()
    assert not list(target.iterdir())


@pytest.mark.parametrize("state", ["recording", "streaming", "buffer"])
def test_active_outputs_block_unconfirmed_directory_change(tmp_path, state):
    obs = FakeOBS(tmp_path)
    setattr(obs, state, True)
    with pytest.raises(StorageError):
        set_record_directory(obs, tmp_path / "new")
    assert not any(name == "SetRecordDirectory" for name, _ in obs.requests)


def test_unsupported_set_does_not_edit_profile(tmp_path):
    obs = FakeOBS(tmp_path)
    obs.supported = False
    with pytest.raises(StorageError, match="不支持"):
        set_record_directory(obs, tmp_path / "new")
    assert obs.requests == [("GetVersion", None)]


def test_mismatched_readback_is_not_reported_as_success(tmp_path):
    obs = FakeOBS(tmp_path)
    obs.ignore_write = True
    with pytest.raises(StorageError, match="未确认"):
        set_record_directory(obs, tmp_path / "new")


@pytest.mark.parametrize("failed", [False, True])
def test_explicit_buffer_restart_restores_previous_activity_even_if_write_fails(tmp_path, monkeypatch, failed):
    from splatreplay import storage
    now = [0.]
    monkeypatch.setattr(storage.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(storage.time, "sleep", lambda amount: now.__setitem__(0, now[0] + amount))
    obs = FakeOBS(tmp_path)
    obs.buffer = True
    obs.start_after = 2
    obs.fail_write = failed
    if failed:
        with pytest.raises(StorageError, match="write failed"):
            set_record_directory(obs, tmp_path / "new", restart_buffer=True)
    else:
        assert set_record_directory(obs, tmp_path / "new", restart_buffer=True) == tmp_path / "new"
    assert obs.buffer and obs.starts == 2
    names = [name for name, _ in obs.requests]
    assert names.index("StopReplayBuffer") < names.index("SetRecordDirectory") < names.index("StartReplayBuffer")


def test_authoritative_highlights_and_legacy_recommendation_are_distinguished(tmp_path):
    clips = [register(tmp_path, i, "m1") for i in (1, 2, 3)]
    for n, clip in enumerate(clips):
        clip.estimated_start = 20 * n
        clip.estimated_end = 20 * n + 15
        clip.played = True
        Journal(tmp_path).clip(clip)
    proposed = load_library(tmp_path, max_clips=2)[0].clips
    assert len([e for e in proposed if e.selected_rank]) == 2
    assert all(e.selection_basis == "按当前设置推荐" for e in proposed)
    Journal(tmp_path).event("playlist_selected", match_id="m1", clip_ids=["c2", "c1"])
    actual = load_library(tmp_path, max_clips=1)[0].clips
    assert [(e.clip_id, e.selected_rank) for e in actual] == [("c1", 2), ("c2", 1), ("c3", None)]
    assert all(e.selection_basis == "当局自动精选" for e in actual)
    # Later journal playback updates never change the historical selected set.
    Journal(tmp_path).clip(clips[2])
    assert load_library(tmp_path)[0].clips == actual


def test_single_clip_duration_limit_only_affects_recommendations(tmp_path):
    clip = register(tmp_path)
    assert load_library(tmp_path, max_clip_seconds=10)[0].clips[0].selected_rank is None
    Journal(tmp_path).event("playlist_selected", match_id=clip.match_id, clip_ids=[clip.id])
    assert load_library(tmp_path, max_clip_seconds=10)[0].clips[0].selected_rank == 1


def test_favorite_recoverable_from_index_without_journal(tmp_path):
    register(tmp_path)
    entry = load_library(tmp_path)[0].clips[0]
    set_favorite(tmp_path, entry)
    (tmp_path / "clips.jsonl").unlink()
    result = load_library(tmp_path)[0].clips[0]
    assert result.clip_id == entry.clip_id and result.favorite and result.available
    assert asdict(result.clip)["path"] != entry.clip.path


def test_preparation_adopts_observed_directory_without_encoder_writes(tmp_path):
    from splatreplay.config import Config
    from splatreplay.storage import prepare_recording_directory
    cfg = Config(_base_dir=tmp_path)
    obs = FakeOBS(tmp_path)
    assert prepare_recording_directory(obs, cfg) == tmp_path
    assert cfg.recording_directory == tmp_path
    assert obs.requests == [("GetRecordDirectory", None)]
    assert not list(tmp_path.iterdir())


def test_preparation_matching_directory_preserves_running_outputs(tmp_path):
    from splatreplay.config import Config
    from splatreplay.storage import prepare_recording_directory
    cfg = Config(_base_dir=tmp_path, replay_save_dir=str(tmp_path))
    obs = FakeOBS(tmp_path)
    obs.buffer = obs.recording = obs.streaming = True
    assert prepare_recording_directory(obs, cfg) == tmp_path
    assert obs.requests == [("GetRecordDirectory", None)]
    assert obs.buffer and obs.recording and obs.streaming


@pytest.mark.parametrize("output", ["buffer", "recording", "streaming"])
def test_preparation_mismatch_never_interrupts_active_outputs(tmp_path, output):
    from splatreplay.config import Config
    from splatreplay.storage import prepare_recording_directory
    cfg = Config(_base_dir=tmp_path, replay_save_dir=str(tmp_path / "new"))
    obs = FakeOBS(tmp_path)
    setattr(obs, output, True)
    with pytest.raises(StorageError):
        prepare_recording_directory(obs, cfg)
    assert all(name.startswith("Get") for name, _ in obs.requests)
    assert getattr(obs, output)
    assert not (tmp_path / "new").exists()


def test_preparation_idle_mismatch_synchronizes_and_verifies(tmp_path):
    from splatreplay.config import Config
    from splatreplay.storage import prepare_recording_directory
    cfg = Config(_base_dir=tmp_path, replay_save_dir="new")
    obs = FakeOBS(tmp_path)
    assert prepare_recording_directory(obs, cfg) == tmp_path / "new"
    assert ("SetRecordDirectory", {"recordDirectory": str(tmp_path / "new")}) in obs.requests
    assert obs.requests[-1] == ("GetRecordDirectory", None)
    assert not any(name in {"StopReplayBuffer", "StartReplayBuffer"} for name, _ in obs.requests)


def test_media_outputs_use_configured_root_with_human_filename(tmp_path):
    from splatreplay.config import Config
    from splatreplay.storage import media_output_path
    source = tmp_path / "old-recordings" / "Replay.mov"
    source.parent.mkdir()
    source.write_bytes(b"source")
    cfg = Config(_base_dir=tmp_path, data_dir="private-data", replay_save_dir="videos")
    path = media_output_path(cfg, source, "dd1d87abcdef", "c0123456789abcdef", kind="连续击倒3杀")
    assert path.parent == tmp_path / "videos" / "SplaReplay" / "片段" / "dd1d87abcdef"
    assert "_dd1d87_连续击倒3杀_c0123456789a.mp4" in path.name
    assert len(path.name.split("_", 2)[0]) == 10
    assert not (tmp_path / "videos").exists()  # choosing names does not write media.
    assert source.read_bytes() == b"source"


def test_offline_clips_use_original_location_and_temporary_cuts_use_private_cache(tmp_path):
    from splatreplay.config import Config
    from splatreplay.storage import media_output_path
    source = tmp_path / "movies" / "Replay.mov"
    source.parent.mkdir()
    source.write_bytes(b"source")
    cfg = Config(_base_dir=tmp_path, data_dir="private-data")
    path = media_output_path(cfg, source, "match", "clip", kind="death")
    assert path.parent == source.parent / "SplaReplay" / "片段" / "match"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"derived")
    selection = media_output_path(cfg, path, "match", "tail", kind="death", selection=True)
    assert selection.parent == tmp_path / "private-data" / "private" / "runtime" / "selection-cache"
    assert "阵亡复盘_选播" in selection.name
    assert not (source.parent / "SplaReplay" / "选播").exists()


def test_observed_directory_is_used_for_new_media_but_not_serialized(tmp_path):
    from splatreplay.config import Config
    from splatreplay.storage import media_output_path
    source = tmp_path / "old.mov"
    source.write_bytes(b"source")
    cfg = Config(_base_dir=tmp_path, _observed_replay_dir=tmp_path / "observed")
    path = media_output_path(cfg, source, "match", "clip", kind="death")
    assert path.is_relative_to(tmp_path / "observed")
    assert "_observed_replay_dir" not in cfg.to_dict()
    cfg.replay_save_dir = "preferred"
    assert media_output_path(cfg, source, "match", "clip", kind="death").is_relative_to(tmp_path / "preferred")


def test_offline_legacy_derived_source_does_not_fall_back_into_project_data(tmp_path):
    from splatreplay.config import Config
    from splatreplay.storage import media_output_path
    cfg = Config(_base_dir=tmp_path)
    source = tmp_path / "data" / "highlights" / "match" / "old.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"source")
    with pytest.raises(StorageError, match="先选择录像"):
        media_output_path(cfg, source, "match", "variant", kind="death")
    cache = tmp_path / "data" / "private" / "runtime" / "selection-cache"
    assert media_output_path(cfg, source, "match", "variant", kind="death", selection=True).is_relative_to(cache)
    cfg.replay_save_dir = "videos"
    assert media_output_path(cfg, source, "match", "variant", kind="death", selection=True).is_relative_to(cache)


def test_media_name_keeps_obs_wall_clock_and_rejects_symlink_output(tmp_path):
    from splatreplay.config import Config
    from splatreplay.storage import media_output_path
    source = tmp_path / "Replay 2026-11-13 21-30-20.mov"
    source.write_bytes(b"source")
    cfg = Config(_base_dir=tmp_path, replay_save_dir=str(tmp_path))
    assert media_output_path(cfg, source, "match", "clip", kind="death").name.startswith("2026-11-13_21-30-20_")
    other = tmp_path / "outside"
    other.mkdir()
    (tmp_path / "SplaReplay").symlink_to(other, target_is_directory=True)
    with pytest.raises(StorageError, match="符号链接"):
        media_output_path(cfg, source, "match", "clip", kind="death")


def test_storage_layout_explains_software_root_and_independent_favorites(tmp_path):
    from splatreplay.config import Config
    from splatreplay.storage import storage_layout
    cfg = Config(_base_dir=tmp_path, replay_save_dir="videos", favorites_dir="kept")
    layout = storage_layout(cfg)
    assert layout["root"] == tmp_path / "videos"
    assert layout["raw_cache"] == tmp_path / "videos/SplaReplay/原始缓存"
    assert layout["full_matches"] == tmp_path / "videos/SplaReplay/整局"
    assert layout["favorites"] == tmp_path / "kept"
    assert not (tmp_path / "videos").exists()


@pytest.mark.parametrize("full_match,folder", [(False, "原始缓存"), (True, "整局")])
def test_new_owned_obs_media_is_moved_once_without_copy_or_format_change(tmp_path, full_match, folder):
    from splatreplay.config import Config
    from splatreplay.storage import organize_saved_media
    source = tmp_path / "Replay 2026-11-15 10-20-30.mkv"
    source.write_bytes(b"complete original recording")
    original = source.stat()
    manual = tmp_path / "manual.mov"
    manual.write_bytes(b"unrelated manual recording")
    cfg = Config(_base_dir=tmp_path, replay_save_dir=str(tmp_path))
    target = organize_saved_media(cfg, source, "match-123", "clip-123", full_match=full_match)
    assert target.parent == tmp_path / "SplaReplay" / folder / "match-123"
    assert target.suffix == ".mkv" and target.name.startswith(source.stem)
    assert target.read_bytes() == b"complete original recording" and not source.exists()
    assert target.stat().st_ino == original.st_ino and target.stat().st_dev == original.st_dev
    assert manual.read_bytes() == b"unrelated manual recording"


def test_media_organization_never_overwrites_existing_file(tmp_path):
    from splatreplay.config import Config
    from splatreplay.storage import organize_saved_media
    cfg = Config(_base_dir=tmp_path, replay_save_dir=str(tmp_path))
    source = tmp_path / "capture.mov"
    source.write_bytes(b"first complete recording")
    target = organize_saved_media(cfg, source, "match", "clip")
    source.write_bytes(b"second recording with reused OBS name")
    with pytest.raises(StorageError, match="保留原位置"):
        organize_saved_media(cfg, source, "match", "clip")
    assert target.read_bytes() == b"first complete recording"
    assert source.read_bytes() == b"second recording with reused OBS name"


def test_media_organization_preserves_original_on_move_failure(tmp_path, monkeypatch):
    from splatreplay.config import Config
    from splatreplay import storage
    cfg = Config(_base_dir=tmp_path, replay_save_dir=str(tmp_path))
    source = tmp_path / "capture.mov"
    source.write_bytes(b"complete recording")
    def refused(*args):
        raise PermissionError("file is still held open")
    monkeypatch.setattr(storage, "_rename_exclusive", refused)
    with pytest.raises(StorageError, match="保留原位置"):
        storage.organize_saved_media(cfg, source, "match", "clip", full_match=True)
    assert source.read_bytes() == b"complete recording"
    assert not list((tmp_path / "SplaReplay/整局/match").iterdir())


def test_unverified_or_foreign_output_root_is_not_moved(tmp_path):
    from splatreplay.config import Config
    from splatreplay.storage import organize_saved_media
    source = tmp_path / "capture.mov"
    source.write_bytes(b"complete recording")
    cfg = Config(_base_dir=tmp_path)
    assert organize_saved_media(cfg, source, "match", "clip") == source
    cfg.replay_save_dir = "another-directory"
    with pytest.raises(StorageError, match="本次确认"):
        organize_saved_media(cfg, source, "match", "clip")
    assert source.exists() and not (tmp_path / "another-directory").exists()


@pytest.mark.parametrize("folder", ["原始缓存", "整局"])
def test_offline_derived_media_unwraps_new_classified_source_folder(tmp_path, folder):
    from splatreplay.config import Config
    from splatreplay.storage import media_output_path
    source = tmp_path / "videos" / "SplaReplay" / folder / "match" / "clip.mkv"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"recording")
    cfg = Config(_base_dir=tmp_path)
    target = media_output_path(cfg, source, "match", "new-clip", kind="death")
    assert target.parent == tmp_path / "videos/SplaReplay/片段/match"
