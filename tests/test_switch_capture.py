from dataclasses import replace
from pathlib import Path
import threading

import numpy as np

from splatreplay.clips import Clip, Journal, select_clips
from splatreplay.config import Config
from splatreplay.match_timeline import MatchTimeline
from splatreplay.replay_library import load_library
from splatreplay.storage import ArchiveStore
from splatreplay import switch_capture
from splatreplay.switch_capture import CaptureNotifications, finish_manual_video, save_photo


def test_notice_edges_and_pre_notice_photo(monkeypatch):
    detector = CaptureNotifications()
    ids = {"saving": 70, "saved": 130, "photo": 190}
    monkeypatch.setattr(switch_capture, "marker_scores", lambda region, name: np.array(
        [float(np.any(region == ids[name]))]))
    clean = np.full((1080, 1920), 110, np.uint8)
    def notice(name):
        image = clean.copy()
        image[10:120, 10:570] = 8
        x = dict(detector.markers)[name]
        image[48:83, x:x+30] = ids[name]
        return image

    assert detector.sample(clean, 0) is None
    assert detector.sample(notice("saving"), .2)[0] == "video"
    assert detector.sample(notice("saving"), .4) is None
    assert detector.sample(notice("saved"), 2.) is None
    assert detector.sample(clean, 3.) is None
    kind, photo = detector.sample(notice("photo"), 3.2)
    assert kind == "photo" and photo is clean
    assert detector.sample(notice("photo"), 3.4) is None
    detector.reset()
    assert detector.sample(notice("saved"), 4.) is None


def test_photo_only_match_and_external_deletion(tmp_path):
    cfg = Config(replay_save_dir=str(tmp_path), source_name="Game")
    journal = Journal(tmp_path / "journal")
    photo = save_photo(cfg, np.full((30, 40, 3), 100, np.uint8), "m", "epoch", 205.)
    journal.clip(photo)
    store = ArchiveStore(journal.directory)
    assert store.register_saved(photo)
    group, = load_library(journal.directory)
    assert group.clips == [] and group.photos == [photo]
    assert MatchTimeline([], group.photos).photo_marks == [(0, photo.id)]
    Path(photo.path).unlink()
    assert load_library(journal.directory) == []


def test_full_record_extends_short_buffer_once_and_auto_coverage_is_reused(tmp_path, monkeypatch):
    journal = Journal(tmp_path / "journal")
    cfg = Config(replay_save_dir=str(tmp_path), cleanup_merged_cache=False)
    archive = ArchiveStore(journal.directory)
    def clip(key, kind, start, end, candidate):
        path = tmp_path / (key + ".mov")
        path.write_bytes(b"local video")
        return Clip(key, candidate, "m", "Game", kind, 1, [50.], 1., end, end, start, end,
                    str(path), end-start, source_epoch="epoch")
    short = clip("buffer", "manual", 35., 50., "request")
    full = clip("full", "full_match", 0., 100., "full")
    journal.event("switch_video_requested", match_id="m", source="Game", source_epoch="epoch",
                  capture_id="request", observed_at=50., recording_id="full")
    renders = []
    def render(parts, path, cancel):
        part, = parts
        renders.append((part.start, part.end, part.offset))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"verified cut")
        return part.end-part.start
    monkeypatch.setattr("splatreplay.highlights.render_segments", render)
    for source in (short, full):
        journal.clip(source)
        archive.register_saved(source)
        finish_manual_video(cfg, journal, archive, source, threading.Event())
    finish_manual_video(cfg, journal, archive, full, threading.Event())
    assert renders == [(20., 50., 20.)]
    group, = load_library(journal.directory)
    assert [e.clip.kind for e in group.clips] == ["full_match", "manual"]
    assert group.clips[1].clip.duration == 30.
    assert select_clips([e.clip for e in group.clips], "m") == []
    # A later, fully covering automatic clip gets the manual designation without changing its kind.
    partial = clip("partial", "death", 32, 55, "d")
    journal.clip(partial)
    assert len(load_library(journal.directory)[0].clips) == 3
    journal.clip(replace(partial, estimated_start=19., duration=36.))
    group, = load_library(journal.directory)
    assert [(e.clip.kind, e.manual) for e in group.clips] == [("full_match", False), ("death", True)]
