"""One match axis maps saved windows without seeking unrelated broadcast files."""
import json
import os
import time
from dataclasses import asdict, replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
import numpy as np
from PySide6.QtCore import QPoint, QPointF, QThreadPool, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from splatreplay.clips import Clip
from splatreplay.match_timeline import MatchTimeline
from splatreplay.replay_library import MatchGroup, ReplayEntry
from splatreplay.replay_panel import ReplayPanel


def entry(tmp_path, name, start, duration, kind="multikill", match="match"):
    clip = Clip(name, name, match, "Game", kind, 2, [start+3, start+5], .99,
                start+duration, start+duration+.2, start, start+duration,
                str(tmp_path/f"{name}.mov"), duration)
    return ReplayEntry(clip, "整局录像" if kind == "full_match" else "连续击倒 · 识别 2 杀", {}, True, 0)


def test_event_windows_use_saved_clip_bounds_then_configured_full_match_context(tmp_path):
    from splatreplay.battle_room_data import _link_event_media
    from splatreplay.config import Config

    full = entry(tmp_path, "full", 100, 30, "full_match")
    death = entry(tmp_path, "death", 108, 7, "death")
    for item in (full, death):
        item.path.touch()
    events = [{"at": t, "kind": kind} for t, kind in [(1, "kill"), (10, "death"), (13, "kill"),
                                                       (18, "death"), (29, "kill"), (31, "kill")]]
    _link_event_media(events, MatchTimeline([full, death]), tmp_path,
                      Config(highlight_pre_roll=3, death_pre_roll=5, post_roll=2))
    assert [(e["mediaId"], e["previewMatchStartMs"], e["previewMatchEndMs"]) for e in events[:-1]] == [
        ("full", 0, 3000), ("death", 8000, 15000), ("death", 8000, 15000),
        ("full", 13000, 20000), ("full", 26000, 30000)]
    assert "mediaId" not in events[-1]


@pytest.mark.parametrize("sampled", [False, True])
def test_room_reopens_one_manual_attribution_over_recognized_events(tmp_path, monkeypatch, sampled):
    from splatreplay.battle_room_data import match_evidence, room_match
    from splatreplay.clips import append_event
    from splatreplay.match_history import HistoryScan
    from splatreplay.replay_library import load_library
    from splatreplay.vault_deaths import death_clip_categories

    full = entry(tmp_path, "full", 99, 45, "full_match")
    full.clip.source_epoch = "epoch"
    full.path.write_bytes(b"recording")
    death = entry(tmp_path, "death", 109, 8, "death")
    death.clip.source_epoch = "epoch"
    death.clip.death_times = death.clip.event_times = [112]
    death.path.write_bytes(b"short recording")
    known = entry(tmp_path, "known", 102, 7, "death")
    known.clip.source_epoch = "epoch"
    known.clip.death_times = known.clip.event_times = [108]
    known.path.write_bytes(b"another recording")
    (tmp_path / "clips.jsonl").write_text("".join(json.dumps(asdict(e.clip)) + "\n" for e in (full, known, death)))
    scope = {"match_id": "match", "source_epoch": "epoch"}
    append_event(tmp_path, "match_start", at=100, **scope)
    for at, kind, count in [(105, "kill", 2), (108, "death", 1), (112, "death", 1)]:
        append_event(tmp_path, "detection", observed_at=at, kind=kind, confidence=1, count=count, **scope)
    recognized = {"players": [{"team": "enemy", "slot": 1, "name": "A"}],
                  "events": [{"at": 5, "kind": "kill", "opponent": "enemy-1"},
                             {"at": 5, "kind": "kill", "opponent": "enemy-2"},
                             {"at": 8, "kind": "death", "opponent": "enemy-1"},
                             {"at": 12, "kind": "death"}]}
    if sampled:
        game = tmp_path / "battle-samples" / "batch" / "match"
        game.mkdir(parents=True)
        (game / "encounters.json").write_text(json.dumps({**recognized, **scope, "first_observed_at": 100}))
    else:
        monkeypatch.setattr("splatreplay.battle_analysis.recorded_matchups", lambda *args: recognized)

    def reopen(expected_category):
        history = HistoryScan(tmp_path)
        groups = load_library(tmp_path, history=history)
        history.reconcile(groups)
        report, _, _ = match_evidence(groups[0], history, tmp_path)
        categories = death_clip_categories(groups[0], history, report)
        assert categories["enemy-1"][0] == "被「A」击倒"
        assert known.clip_id in categories["enemy-1"][1]
        assert {k for k, (_, ids) in categories.items() if death.clip_id in ids} == {expected_category}
        return room_match(groups[0], history, tmp_path)["events"]

    original = reopen("unknown")
    assert [e["opponent"] for e in original] == ["enemy-1", "enemy-2", "enemy-1", None]
    for choice in ("enemy-4", "environment", "reset"):
        append_event(tmp_path, "battle_attribution", encounter_key=original[-1]["attributionKey"], choice=choice, **scope)
        events = reopen("unknown" if choice == "reset" else choice)
        assert events[:-1] == original[:-1]
        assert events[-1]["opponent"] == ("enemy-4" if choice == "enemy-4" else None)
        assert events[-1]["environment"] == (choice == "environment")
        assert events[-1]["manualAttribution"] == ("" if choice == "reset" else choice)
    assert events == original


@pytest.fixture
def rig(tmp_path):
    app = QApplication.instance() or QApplication([])
    full = entry(tmp_path, "full", 100, 300, "full_match")
    first, second = entry(tmp_path, "first", 132, 15), entry(tmp_path, "second", 198, 21)
    panel = ReplayPanel(tmp_path)
    panel._loaded(panel._generation, [MatchGroup("match", "测试比赛", 0, [full, first, second])])
    yield panel, full, first, second
    panel.shutdown()
    QThreadPool.globalInstance().waitForDone(3000)
    app.processEvents()
    panel.close()


def test_full_match_is_default_and_cover_selection_only_highlights_it(rig):
    panel, full, first, _ = rig
    requested = []
    panel.command_requested.connect(lambda *args: requested.append(args))
    assert panel.selected_clip_id == full.clip_id
    assert panel.preview_clip_id == full.clip_id
    panel._select_card(first.clip_id)
    assert panel.selected_clip_id == first.clip_id
    assert panel.preview_clip_id == full.clip_id
    assert panel.progress.selected_id == first.clip_id
    assert panel.progress.maximum() == 300_000
    assert panel.timeline.span(first).start_ms == 32_000
    assert requested == []


def test_favorite_rescan_keeps_cards_multiselection_and_active_file(rig, tmp_path):
    panel, full, first, second = rig
    full.path.write_bytes(b"original")
    saved = tmp_path / "favorite.mov"
    saved.write_bytes(full.path.read_bytes())
    panel._select_card(first.clip_id)
    panel._select_card(second.clip_id, Qt.KeyboardModifier.ControlModifier)
    cards = dict(panel._card_widgets)
    source = panel.player.source()
    favorite = replace(full, clip=replace(full.clip, path=str(saved)), favorite=True)
    for _ in range(2):
        panel._loaded(panel._generation, [MatchGroup("match", "测试比赛", 0, [favorite, first, second])])
        assert panel._card_widgets == cards
        assert cards[full.clip_id].heart.isChecked()
        assert set(i.data(Qt.ItemDataRole.UserRole) for i in panel.cards.selectedItems()) == {first.clip_id, second.clip_id}
        assert panel.player.source() == source
    full.path.unlink()
    panel._loaded(panel._generation, [MatchGroup("match", "测试比赛", 0, [favorite, first, second])])
    assert panel.player.source().toLocalFile() == str(saved)


def test_type_view_sections_count_filtered_clips_and_preserve_selection(rig):
    panel, full, first, second = rig
    panel.resize(1200, 800)
    panel.show()
    second.favorite = True
    panel._select_card(first.clip_id)
    panel._select_card(second.clip_id, Qt.KeyboardModifier.ControlModifier)
    cards = dict(panel._card_widgets)
    source = panel.player.source()
    actions = {action.data(): action for action in panel.sort_actions.actions()}

    def rows():
        items = [panel.cards.item(i) for i in range(panel.cards.count())]
        return [i.data(Qt.ItemDataRole.UserRole) or i.data(Qt.ItemDataRole.AccessibleTextRole) for i in items]

    actions["type"].trigger()
    assert rows() == ["整局录像，1 段", full.clip_id, "连续击倒，2 段", first.clip_id, second.clip_id]
    assert panel._card_widgets == cards and panel.player.source() == source
    assert {i.data(Qt.ItemDataRole.UserRole) for i in panel.cards.selectedItems()} == {first.clip_id, second.clip_id}
    for header_row in (0, 2):
        item = panel.cards.item(header_row)
        assert not item.flags() & Qt.ItemFlag.ItemIsSelectable
        heading = panel.cards.visualItemRect(item)
        card = panel.cards.visualItemRect(panel.cards.item(header_row + 1))
        gutter = panel.cards.verticalScrollBar().sizeHint().width()
        assert 0 <= panel.cards.viewport().width() - heading.width() <= gutter
        assert card.top() > heading.bottom() and card.left() == heading.left()
    assert panel.cards.visualItemRect(panel.cards.item(3)).top() == panel.cards.visualItemRect(panel.cards.item(4)).top()
    panel.cards.selectAll()
    assert len(panel.cards.selectedItems()) == len(cards)
    panel.library_filter.setCurrentIndex(panel.library_filter.findData("favorites"))
    assert rows() == ["连续击倒，1 段", second.clip_id]
    panel.cover_scale.setValue(90)
    assert panel._card_widgets[second.clip_id].compact
    assert rows() == ["连续击倒，1 段", second.clip_id]
    actions["time"].trigger()
    assert rows() == [second.clip_id]
    panel.library_filter.setCurrentIndex(panel.library_filter.findData("all"))
    assert rows() == [full.clip_id, first.clip_id, second.clip_id]


def test_local_cover_preview_uses_persistent_monitor_and_protected_main_axis(rig):
    panel, full, first, _ = rig
    protected = []
    panel.set_preview_gate(lambda value: protected.append(value) or True)
    panel._preview_card(first.clip_id)
    assert panel.preview_clip_id == first.clip_id and protected == [first.clip_id]
    assert not panel.preview_window.isVisible()
    assert panel.local_view.currentWidget() != panel.remote_monitor
    panel.player.pause()
    assert panel._seek_local(70_000)
    assert panel.preview_clip_id == full.clip_id and protected[-1] == full.clip_id
    assert panel._local_seek_pending == 70_000


def test_analysis_card_handoff_uses_local_monitor_without_changing_broadcast_or_edit(rig):
    from splatreplay.match_history import MediaTarget

    panel, full, first, _ = rig
    first.path.touch()
    panel.set_state({"connected": True, "match_id": "playing-now", "phase": "in_match",
                     "review": {"active": True, "stage": "playing", "revision": 4,
                                "clip_id": full.clip_id, "position_ms": 85000}})
    assert panel._viewing_broadcast
    assert panel.analysis_moment() is None
    commands = []
    panel.command_requested.connect(lambda *args: commands.append(args))
    panel._local_in, panel._local_out = 65000, 70000
    assert panel.locate_overview_media(MediaTarget("match", first.clip_id, 4232), in_monitor=True)
    assert panel.monitor_mode.currentData() == "browse" and not panel.preview_window.isVisible()
    assert panel.analysis_moment() == (first, 4232, 36232)
    assert (panel._local_in, panel._local_out) == (65000, 70000)
    assert panel.review["clip_id"] == full.clip_id and panel.review["position_ms"] == 85000
    assert panel.analyze_button.isEnabled() and commands == []
    panel.current_match = "match"
    assert panel.analysis_moment() is None


def test_io_range_maps_to_full_file_and_scope_confirm_is_one_cast_action(rig, monkeypatch):
    panel, full, first, _ = rig
    panel._select_card(first.clip_id)
    panel._set_range(30_000, 60_000)
    choices = panel.scope_choices()
    assert choices[0].entry.clip_id == first.clip_id
    assert choices[1].entry.clip_id == full.clip_id
    assert (choices[1].start_ms, choices[1].end_ms) == (30_000, 60_000)
    assert choices[2].entry.clip_id == full.clip_id and choices[2].end_ms == 300_000
    panel.set_state({"connected": True, "input_reliable": True, "phase": "ended", "review": {"active": False}})
    requested = []
    panel.command_requested.connect(lambda *args: requested.append(args))
    monkeypatch.setattr("splatreplay.replay_panel.choose_scope", lambda values, **kwargs: values[1])
    panel.confirm_cast()
    assert requested == [("review_cast_direct", {"clip_id": "full", "in_ms": 30_000, "out_ms": 60_000})]


def test_live_timeline_uses_global_position_but_sends_file_local_range_and_seek(rig):
    panel, _, first, second = rig
    panel._select_card(second.clip_id)
    state = {"active": True, "clip_id": first.clip_id, "revision": 12, "position_ms": 6000,
             "duration_ms": 15_000, "transport_ready": True, "stage": "playing"}
    panel.set_state({"connected": True, "review": state})
    requested = []
    panel.command_requested.connect(lambda *args: requested.append(args))
    assert panel.controlling_live and panel.progress.value() == 38_000
    panel._set_range(40_000, 45_000)
    assert requested == [("review_range", {"clip_id": "first", "in_ms": 8000, "out_ms": 13_000, "revision": 12})]
    panel._release_command_pending()
    panel._seek_started()
    panel.progress.setValue(36_000)
    panel._seek_released()
    assert requested[-1] == ("review_seek", {"clip_id": "first", "position_ms": 4000, "revision": 12})
    panel._release_command_pending()
    panel._seek_started()
    panel.progress.setValue(90_000)
    panel._seek_released()
    assert len(requested) == 2 and "不在当前投放片段" in panel.broadcast_status.text()


def test_private_preview_has_its_own_player_and_does_not_change_broadcast_or_axis(rig, monkeypatch):
    panel, full, first, second = rig
    panel._select_card(first.clip_id)
    panel._set_range(20_000, 28_000)
    panel.set_state({"connected": True, "review": {"active": True, "clip_id": first.clip_id,
                     "revision": 2, "duration_ms": 15_000, "position_ms": 6000,
                     "range_in_ms": 3000, "range_out_ms": 9000,
                     "transport_ready": True, "stage": "playing"}})
    panel.progress.zoom_to_clip(first.clip_id, animated=False)
    before = (panel.progress.view_range, panel.progress.value(), panel.progress.in_ms, panel.progress.out_ms)
    requested = []
    panel.command_requested.connect(lambda *args: requested.append(args))
    protected, changed, seeks = [], [], []
    panel.set_private_preview_gate(lambda clip_id: protected.append(clip_id) or True)
    panel.private_preview_changed.connect(changed.append)
    monkeypatch.setattr(panel.private_player, "setPosition", seeks.append)
    panel._preview_card(second.clip_id)
    panel.private_slider.setValue(7000)
    panel.private_slider.sliderReleased.emit()
    panel.private_sound.setChecked(True)
    assert panel.preview_window.isVisible() and panel.private_preview_clip_id == second.clip_id
    assert protected == [second.clip_id] and changed == [second.clip_id] and seeks == [7000]
    assert panel.private_player.source().toLocalFile() == str(second.path)
    assert panel.preview_clip_id == full.clip_id and panel.selected_clip_id == first.clip_id
    assert panel.player.source().toLocalFile() == str(full.path)
    assert panel.local_view.currentWidget() == panel.remote_monitor
    assert (panel.progress.view_range, panel.progress.value(), panel.progress.in_ms, panel.progress.out_ms) == before
    assert (panel._local_in, panel._local_out) == (20_000, 28_000) and requested == []
    assert panel.private_sound.isChecked() and panel.private_sound.volume_value > 0
    assert not panel.local_sound.isChecked() and panel.audio.volume() == 0
    panel.preview_window.close()
    assert panel.private_preview_clip_id == "" and changed[-1] == "" and requested == []


def test_no_complete_recording_keeps_gaps_unplayable(rig):
    panel, _, first, second = rig
    panel._loaded(panel._generation, [MatchGroup("match", "只有短片", 0, [first, second])])
    assert panel.timeline.full is None
    before = panel.player.source()
    assert not panel._seek_local(30_000)
    assert panel.player.source() == before
    panel._set_range(3000, 75_000)
    assert not panel.scope_choices()[1].selectable
    panel._loop_changed(True)
    assert not panel._local_loop
    assert "未保存" in panel.broadcast_status.text()


def test_partial_recording_maps_only_its_covered_times(rig):
    panel, full, first, second = rig
    partial = replace(full, clip=replace(full.clip, estimated_start=140, estimated_end=170,
                                       duration=30, reason="中途停止"))
    panel._loaded(panel._generation, [MatchGroup("match", "部分录像", 0, [partial, first, second])])
    assert panel.timeline.origin == 132
    assert panel.timeline.covering(0, 20_000) is None
    panel._set_range(9000, 20_000)
    choice = panel.scope_choices()[1]
    assert choice.entry.clip_id == partial.clip_id
    assert (choice.start_ms, choice.end_ms) == (1000, 12_000)
    assert "中途结束" in panel.scope_choices()[2].label


def test_timeline_never_maps_different_sources_or_matches(tmp_path):
    full = entry(tmp_path, "full", 100, 300, "full_match")
    other_match = entry(tmp_path, "other", 110, 15, match="other")
    other_source = replace(other_match, clip=replace(other_match.clip, match_id="match", source="Other"))
    model = MatchTimeline([full, other_match, other_source])
    assert [value.clip_id for value in model.entries] == [full.clip_id]


def test_timeline_never_maps_two_known_capture_epochs(tmp_path):
    full = entry(tmp_path, "full", 100, 300, "full_match")
    other = entry(tmp_path, "other", 110, 15)
    full.clip.source_epoch, other.clip.source_epoch = "old", "new"
    assert len(MatchTimeline([full, other]).entries) == 1


def test_clicking_timeline_segment_selects_cover_without_seeking_or_broadcast(rig):
    panel, full, first, _ = rig
    panel.resize(1100, 700)
    panel.show()
    requested = []
    panel.command_requested.connect(lambda *args: requested.append(args))
    x = round(panel.progress.position_for_value(38_000))
    QTest.mouseClick(panel.progress, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x, 10))
    assert panel.selected_clip_id == first.clip_id
    assert panel.preview_clip_id == full.clip_id
    assert panel.player.position() == 0 and not requested


def test_two_middle_clicks_set_global_range_and_third_clears_boundary(rig):
    panel, _, _, _ = rig
    panel.resize(1100, 700)
    panel.show()
    first = round(panel.progress.position_for_value(40_000))
    last = round(panel.progress.position_for_value(70_000))
    for x in (first, last):
        QTest.mouseClick(panel.progress, Qt.MouseButton.MiddleButton, Qt.KeyboardModifier.NoModifier, QPoint(x, 35))
    assert 39_500 < panel._local_in < 40_500
    assert 69_500 < panel._local_out < 70_500
    QTest.mouseClick(panel.progress, Qt.MouseButton.MiddleButton, Qt.KeyboardModifier.NoModifier, QPoint(first, 35))
    assert panel._local_in is None and panel._local_out is not None


def test_zoomed_axis_sends_global_io_as_file_relative_range_and_seek(rig):
    panel, _, first, _ = rig
    panel.resize(1100, 700)
    panel.show()
    panel.set_state({"connected": True, "review": {"active": True, "clip_id": first.clip_id,
                     "revision": 4, "duration_ms": 15_000, "position_ms": 6000,
                     "range_in_ms": 3000, "range_out_ms": 13_000,
                     "transport_ready": True, "stage": "playing"}})
    panel.progress.zoom_to_clip(first.clip_id, animated=False)
    requested = []
    panel.command_requested.connect(lambda *args: requested.append(args))
    assert (panel.progress.in_ms, panel.progress.out_ms) == (35_000, 45_000)
    # Clear the global I marker; only the corresponding file-local boundary changes.
    QTest.mouseClick(panel.progress, Qt.MouseButton.MiddleButton,
                     pos=QPoint(round(panel.progress.position_for_value(35_000)), 54))
    assert requested == [("review_range", {"clip_id": "first", "in_ms": None,
                                           "out_ms": 13_000, "revision": 4})]
    panel._release_command_pending()
    QTest.mouseClick(panel.progress, Qt.MouseButton.LeftButton,
                     pos=QPoint(round(panel.progress.position_for_value(39_000)), 54))
    command, payload = requested[-1]
    assert command == "review_seek" and payload["clip_id"] == "first"
    assert abs(payload["position_ms"]-7000) < 50
    assert panel.progress.view_range == (30_200, 48_800)


def test_zoomed_seek_into_gap_cannot_change_file_or_cast(rig):
    panel, _, first, second = rig
    panel._loaded(panel._generation, [MatchGroup("match", "只有短片", 0, [first, second])])
    panel.resize(1100, 700)
    panel.show()
    panel.progress.zoom_to_range(10_000, 40_000, animated=False, padding=0)
    requested = []
    panel.command_requested.connect(lambda *args: requested.append(args))
    source = panel.player.source()
    QTest.mouseClick(panel.progress, Qt.MouseButton.LeftButton,
                     pos=QPoint(round(panel.progress.position_for_value(30_000)), 54))
    assert panel.player.source() == source and panel.preview_clip_id == first.clip_id
    assert "没有保存画面" in panel.broadcast_status.text() and requested == []
    panel._set_range(12_000, 35_000)
    assert not panel.scope_choices()[1].selectable


def test_monitor_uses_actual_frame_and_hides_stale_or_wrong_clip_frame(rig):
    panel, _, first, second = rig
    frame = np.zeros((4, 6, 3), dtype=np.uint8)
    frame[:, :, 2] = 255
    snapshot = {"connected": True, "monitor_kind": "live", "monitor_clip_id": first.clip_id,
                "monitor_frame": frame, "monitor_frame_at": time.monotonic(),
                "review": {"active": True, "clip_id": first.clip_id, "revision": 4,
                           "duration_ms": 15_000, "transport_ready": True, "stage": "playing"}}
    panel.set_state(snapshot)
    assert panel.local_view.currentWidget() == panel.remote_monitor
    assert panel.remote_monitor.image.toImage().pixelColor(0, 0).red() == 255
    assert panel.remote_monitor.image.width() == 6 and "低帧率" in panel.monitor_caption.text()
    panel.set_state({**snapshot, "monitor_frame_at": time.monotonic()-2})
    assert panel.remote_monitor.image.isNull() and "过期" in panel.remote_monitor.message
    panel.set_state({**snapshot, "review": {**snapshot["review"], "clip_id": second.clip_id}})
    assert panel.remote_monitor.image.isNull() and "新片段" in panel.remote_monitor.message
    panel.set_connected(False)
    assert panel.local_view.currentWidget() != panel.remote_monitor and panel.remote_monitor.image.isNull()


def test_automatic_output_keeps_primary_transport_read_only_and_allows_private_preview(rig):
    panel, full, first, second = rig
    panel.set_state({"connected": True, "mode": "replay", "monitor_kind": "auto",
                     "monitor_clip_id": first.clip_id, "review": {"active": False}})
    requested = []
    panel.command_requested.connect(lambda *args: requested.append(args))
    assert panel.automatic_broadcast and panel.showing_broadcast and not panel.controlling_live
    assert not panel.progress.isEnabled() and not panel.play_button.isEnabled()
    assert not panel.next_button.isEnabled() and not panel.in_button.isEnabled()
    panel._toggle_play()
    panel._navigate_clip(1)
    panel._loop_changed(True)
    panel._speed_changed()
    panel._preview_card(second.clip_id)
    assert panel.private_preview_clip_id == second.clip_id
    assert panel.preview_clip_id == full.clip_id and panel.selected_clip_id == full.clip_id
    assert panel.player.playbackRate() == 1 and not panel._local_loop and requested == []


def move_io(panel, global_ms):
    x = panel.progress.position_for_value(global_ms)
    event = QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(x, 54),
                       panel.progress.mapToGlobal(QPoint(round(x), 54)), Qt.MouseButton.NoButton,
                       Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(panel.progress, event)


def test_drag_io_previews_locally_then_commits_one_file_relative_command(rig):
    panel, _, first, _ = rig
    panel.resize(1100, 700)
    panel.show()
    snapshot = {"connected": True, "review": {"active": True, "clip_id": first.clip_id,
                "revision": 9, "duration_ms": 15_000, "position_ms": 6000,
                "range_in_ms": 3000, "range_out_ms": 13_000,
                "transport_ready": True, "stage": "playing"}}
    panel.set_state(snapshot)
    panel.progress.zoom_to_clip(first.clip_id, animated=False)
    requested = []
    panel.command_requested.connect(lambda *args: requested.append(args))
    QTest.mousePress(panel.progress, Qt.MouseButton.LeftButton,
                     pos=QPoint(round(panel.progress.position_for_value(35_000)), 54))
    move_io(panel, 37_000)
    move_io(panel, 39_000)
    panel.set_state(snapshot)
    assert panel.progress.in_ms == 39_000 and not requested
    QTest.mouseRelease(panel.progress, Qt.MouseButton.LeftButton,
                       pos=QPoint(round(panel.progress.position_for_value(39_000)), 54))
    assert len(requested) == 1 and requested[0][0] == "review_range"
    payload = requested[0][1]
    assert payload["clip_id"] == first.clip_id and payload["revision"] == 9
    assert abs(payload["in_ms"]-7000) < 30 and payload["out_ms"] == 13_000
    assert panel.progress.value() == 38_000


def test_changed_broadcast_context_cancels_pending_boundary_drag(rig):
    panel, _, first, _ = rig
    panel.resize(1100, 700)
    panel.show()
    snapshot = {"connected": True, "review": {"active": True, "clip_id": first.clip_id,
                "revision": 9, "duration_ms": 15_000, "position_ms": 6000,
                "range_in_ms": 3000, "range_out_ms": 13_000,
                "transport_ready": True, "stage": "playing"}}
    panel.set_state(snapshot)
    panel.progress.zoom_to_clip(first.clip_id, animated=False)
    requested = []
    panel.command_requested.connect(lambda *args: requested.append(args))
    QTest.mousePress(panel.progress, Qt.MouseButton.LeftButton,
                     pos=QPoint(round(panel.progress.position_for_value(35_000)), 54))
    move_io(panel, 39_000)
    panel.set_state({**snapshot, "review": {**snapshot["review"], "revision": 10, "range_in_ms": 4000}})
    assert not panel.progress.range_drag_active and panel.progress.in_ms == 36_000
    QTest.mouseRelease(panel.progress, Qt.MouseButton.LeftButton,
                       pos=QPoint(round(panel.progress.position_for_value(39_000)), 54))
    assert requested == []


def test_private_slider_keyboard_seeks_only_private_player_without_position_feedback(rig, monkeypatch):
    panel, _, first, _ = rig
    panel._open_private_preview(first)
    panel.private_player.pause()
    panel.private_slider.setRange(0, 15_000)
    panel.private_slider.setValue(5000)
    private_seeks, commands, queued = [], [], []
    monkeypatch.setattr(panel.private_player, "setPosition", private_seeks.append)
    monkeypatch.setattr("splatreplay.replay_panel.QTimer.singleShot", lambda _delay, callback: queued.append(callback))
    panel.command_requested.connect(lambda *args: commands.append(args))
    panel.private_slider.setFocus()
    QTest.keyClick(panel.private_slider, Qt.Key.Key_Right)
    # A decoded position may arrive before Qt's queued action callback.
    panel._private_position(5100)
    queued.pop(0)()
    assert private_seeks == [10000] and not commands
    private_seeks.clear()
    panel._private_position(7000)
    assert not private_seeks
    QTest.keyClick(panel.private_slider, Qt.Key.Key_PageDown)
    queued.pop(0)()
    assert private_seeks == [2000] and not commands


def test_private_slider_queued_keyboard_seek_is_cancelled_when_preview_closes(rig, monkeypatch):
    panel, _, first, _ = rig
    panel._open_private_preview(first)
    panel.private_player.pause()
    panel.private_slider.setRange(0, 15_000)
    panel.private_slider.setValue(5000)
    private_seeks, queued = [], []
    monkeypatch.setattr(panel.private_player, "setPosition", private_seeks.append)
    monkeypatch.setattr("splatreplay.replay_panel.QTimer.singleShot", lambda _delay, callback: queued.append(callback))
    QTest.keyClick(panel.private_slider, Qt.Key.Key_Right)
    panel._close_private_preview()
    queued.pop(0)()
    assert private_seeks == []


def test_marking_range_switches_short_preview_to_covering_full_recording(rig, monkeypatch):
    panel, full, first, _ = rig
    panel._load_preview(first)
    # The current short file covers 32–47s, while I/O extends beyond its EOF.
    panel._local_seek_pending = None
    monkeypatch.setattr(panel.player, 'position', lambda: 5000)
    panel._set_range(35_000, 55_000)
    assert panel.preview_clip_id == full.clip_id
    assert panel._local_seek_pending == 37_000
    assert (panel.progress.in_ms, panel.progress.out_ms) == (35_000, 55_000)


def test_marking_range_before_current_cursor_moves_to_in_point(rig, monkeypatch):
    panel, _, _, _ = rig
    panel._local_seek_pending = None
    monkeypatch.setattr(panel.player, 'position', lambda: 80_000)
    panel._set_range(30_000, 60_000)
    assert panel._local_seek_pending == 30_000
    # A subsequent seek is constrained to the actual playback range.
    panel._seek_local(90_000)
    assert panel._local_seek_pending == 59_999


def test_local_range_cannot_continue_short_preview_when_covering_source_is_busy(rig, monkeypatch):
    panel, full, first, _ = rig
    panel._load_preview(first)
    panel._local_seek_pending = None
    monkeypatch.setattr(panel.player, 'position', lambda: 5000)
    paused = []
    monkeypatch.setattr(panel.player, 'pause', lambda: paused.append(True))
    panel.set_preview_gate(lambda clip_id: clip_id != full.clip_id)
    panel._set_range(35_000, 55_000)
    assert panel.preview_clip_id == first.clip_id and paused


def test_remote_loop_off_is_one_command_and_clears_confirmed_ui_and_intent(rig):
    panel, full, first, _ = rig
    panel._select_card(first.clip_id)
    state = {'active': True, 'clip_id': full.clip_id, 'revision': 2,
             'duration_ms': 300_000, 'position_ms': 40_000, 'loop': True,
             'loop_mode': 'range', 'range_in_ms': 35_000, 'range_out_ms': 45_000,
             'stage': 'playing', 'transport_ready': True}
    panel.set_state({'connected': True, 'review': state})
    requests = []
    panel.command_requested.connect(lambda *args: requests.append(args))
    panel.loop_button.click()
    assert requests == [('review_loop', {'clip_id': 'full', 'revision': 2, 'enabled': False, 'mode': 'range'})]
    assert panel._manual_range_memory is None
    panel.set_state({'connected': True, 'review': {**state, 'revision': 3, 'loop': False,
                    'loop_mode': 'whole', 'range_in_ms': None, 'range_out_ms': None}})
    assert not panel.loop_button.isChecked()
    assert panel.progress.in_ms is None and panel.progress.out_ms is None
    assert panel._manual_range() == (None, None)


def test_thumbnail_play_does_not_bypass_visible_manual_io(rig, monkeypatch):
    panel, full, first, _ = rig
    panel._set_range(35_000, 55_000)
    playing = []
    monkeypatch.setattr(panel.player, 'play', lambda: playing.append(True))
    panel._preview_card(first.clip_id)
    assert panel.preview_clip_id == full.clip_id and playing
    assert panel._manual_range() == (35_000, 55_000)
    assert (panel._local_in, panel._local_out) == (35_000, 55_000)


def test_marked_range_inside_short_preview_does_not_reload_another_source(rig, monkeypatch):
    panel, _, first, _ = rig
    panel._load_preview(first)
    panel._local_seek_pending = None
    monkeypatch.setattr(panel.player, 'position', lambda: 5000)
    panel._set_range(35_000, 40_000)
    assert panel.preview_clip_id == first.clip_id
    assert panel._local_seek_pending is None


def test_report_and_journal_expand_clock_without_filling_missing_recording(tmp_path):
    from splatreplay.match_history import HistoryScan

    first = entry(tmp_path, "first", 132.125, 15)
    first.clip.source_epoch = "epoch-a"
    group = MatchGroup(first.match_id, "短片", 0, [first])
    scan = HistoryScan(tmp_path)
    for key, at, source, epoch in [
        ("match_start", 100., "Game", "epoch-a"), ("match_ended", 190., "Game", "epoch-a"),
        ("match_ended", 999., "Game", "epoch-b"), ("match_start", 3., "Other", "epoch-a"),
    ]:
        scan.event({"type": key, "match_id": group.match_id, "source": source, "source_epoch": epoch, "at": at})
    scan.analyses[group.match_id] = {"source_epoch": "epoch-a", "first_observed_at": 98.5,
                                    "story": {"duration": 100.25}}
    axis = MatchTimeline.for_group(group, scan)
    assert (axis.origin, axis.duration_ms) == (98.5, 100250)
    assert axis.at(222) is None and axis.at(99222) is None
    assert axis.global_position(first, 111) == 33736
    assert axis.local_position(first, 35000) == 1375 and axis.at(35000) == first

    scan.analyses[group.match_id]["source_epoch"] = "other"
    axis = MatchTimeline.for_group(group, scan)
    assert (axis.origin, axis.duration_ms) == (100., 90000)
    other = replace(first, clip=replace(first.clip, id="other", source_epoch="epoch-b"))
    group.clips.append(other)
    axis = MatchTimeline.for_group(group, scan)
    assert (axis.origin, axis.duration_ms) == (132.125, 15000)
    assert axis.entries == [first]


def test_hidden_library_matches_shared_clock_after_journal_arrives(rig, tmp_path):
    from splatreplay.match_history import HistoryScan

    panel, _, first, second = rig
    for item in (first, second):
        item.clip.source_epoch = "one"
    group = MatchGroup(first.match_id, "短片", 0, [first, second])
    panel._loaded(panel._generation, [group])
    assert panel.set_review_location(first.match_id, 11234)
    assert panel._local_seek_pending == 11234
    scan = HistoryScan(tmp_path)
    for kind, at in [("match_start", 100.), ("match_ended", 300.)]:
        scan.event(dict(type=kind, at=at, source="Game", source_epoch="one", match_id=first.match_id))
    panel.overview_history = scan
    panel._populate_matches(first.match_id)
    assert panel.review_location() == (first.match_id, 43234)
    assert panel.progress.maximum() == 200000
    assert panel.set_review_location(first.match_id, 185999)
    assert panel.progress.value() == 185999 and not panel.play_button.isEnabled()
    assert panel.set_review_location(first.match_id, 321)
    assert panel.progress.value() == 321 and not panel.play_button.isEnabled()
    assert panel.set_review_location(first.match_id, 99321)
    assert panel._local_seek_pending == 1321 and panel.preview_clip_id == second.clip_id
    empty_group = MatchGroup(first.match_id, "无录像", 0, [])
    axis = MatchTimeline.for_group(empty_group, scan)
    assert axis.origin == 100 and axis.duration_ms == 200000 and axis.at(99321) is None


def movie_alignment_fixture(tmp_path):
    from splatreplay.match_history import HistoryScan

    full = entry(tmp_path, "whole", 100., 300., "full_match")
    short = entry(tmp_path, "clip", 132., 15.)
    for item in (full, short):
        item.clip.source_epoch = "epoch"
    group = MatchGroup(full.match_id, "对局", 0, [full, short])
    scan = HistoryScan(tmp_path)
    for kind, at in [("match_start", 95.), ("match_ended", 405.)]:
        scan.event(dict(type=kind, at=at, source="Game", match_id=group.match_id, source_epoch="epoch"))
    scan.analyses[group.match_id] = {
        "match_id": group.match_id, "source_epoch": "epoch", "first_observed_at": 95.25,
        "media_path": str(full.path), "backtest": {"movie_start_relative_seconds": 3.788, "alignment_pairs": 3},
    }
    return group, scan, full, short


def test_verified_partial_full_movie_keeps_exact_boundaries_and_other_sources_keep_their_clock(tmp_path):
    group, scan, full, short = movie_alignment_fixture(tmp_path)
    full.clip.reason = "录制中途结束"
    full.favorite = True  # This is the exact path that was tested.
    other = replace(full, clip=replace(full.clip, id="other-full", path=str(tmp_path / "other.mov")))
    group.clips.append(other)
    axis = MatchTimeline.for_group(group, scan)
    assert full.clip.estimated_start == 100. and axis.origin == 95.
    assert (axis.span(full).start_ms, axis.span(full).end_ms) == (4038, 304038)
    assert axis.global_position(short, 0) == 37000 and axis.global_position(other, 0) == 5000
    assert axis.covering(4037, 4039) is None and axis.covering(4038, 4039) == full
    assert axis.covering(304037, 304038) == full and axis.covering(304038, 304039) == other
    assert axis.at(306000) is None
    offset = axis.local_position(full, 37000)
    assert offset == 32962 and axis.global_position(full, offset) == 37000
    full.clip.path = str(tmp_path / "favorites" / "whole.mov")
    axis = MatchTimeline.for_group(group, scan)
    assert axis.global_position(full, 0) == 5000


@pytest.mark.parametrize("change", [
    {"match_id": "other"}, {"source_epoch": "other"}, {"source": "Other"}, {"media_path": "/other/whole.mov"},
    {"first_observed_at": float("nan")}, {"backtest": {"alignment_pairs": 2, "movie_start_relative_seconds": 3.788}},
    {"backtest": {"alignment_pairs": float("inf"), "movie_start_relative_seconds": 3.788}},
    {"backtest": {"alignment_pairs": 3, "movie_start_relative_seconds": float("nan")}}, {"backtest": None},
])
def test_unverified_movie_alignment_never_changes_file_origin(tmp_path, change):
    group, scan, full, _ = movie_alignment_fixture(tmp_path)
    scan.analyses[group.match_id].update(change)
    axis = MatchTimeline.for_group(group, scan)
    assert axis.origin + axis.span(full).start_ms / 1000 == full.clip.estimated_start


def test_published_alignment_retargets_paused_preview_and_cast_range_to_exact_file_frame(rig, tmp_path):
    panel, *_ = rig
    group, scan, full, _ = movie_alignment_fixture(tmp_path)
    panel._loaded(panel._generation, [group])
    report = scan.analyses.pop(group.match_id)
    panel.overview_history = scan
    panel._populate_matches(group.match_id)
    assert panel.set_review_location(group.match_id, 37000)
    assert panel._local_seek_pending == 32000
    scan.analyses[group.match_id] = report
    panel._populate_matches(group.match_id)
    assert panel.review_location() == (group.match_id, 37000)
    assert panel._local_seek_pending == 32962
    panel._set_range(37000, 50000)
    scope = next(choice for choice in panel.scope_choices() if choice.key == "range")
    assert scope.entry == full and (scope.start_ms, scope.end_ms) == (32962, 45962)
    review = {"active": True, "clip_id": full.clip_id, "revision": 4, "position_ms": 32962,
              "duration_ms": full.duration_ms, "transport_ready": True, "stage": "paused", "paused": True}
    panel.set_state({"connected": True, "review": review})
    assert panel.follow_broadcast() and panel.progress.value() == 37000
    requested = []
    panel.command_requested.connect(lambda name, payload: requested.append((name, payload)))
    panel.progress.setSliderDown(True)
    panel.progress.setValue(50000)
    panel.progress.setSliderDown(False)
    assert requested == [("review_seek", {"clip_id": full.clip_id, "revision": 4, "position_ms": 45962})]
