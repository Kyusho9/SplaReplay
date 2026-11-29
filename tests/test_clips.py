from __future__ import annotations

from splatreplay.clips import Aggregator, Clip, Journal, select_clips


def test_multikill_uses_adjacent_gap_and_upgrades_one_continuous_encounter():
    a = Aggregator(8, 2)
    assert a.add("match", "game", "kill", 0, 0.9) is None
    first = a.add("match", "game", "kill", 7, 0.9)
    first_id = first.id
    assert first.times == [0, 7]
    upgraded = a.add("match", "game", "kill", 8, 0.95)
    assert upgraded.id == first_id
    assert upgraded.count == 3 and upgraded.times == [0, 7, 8]
    shifted = a.add("match", "game", "kill", 14, 0.98)
    assert shifted.id == first_id
    assert shifted.times == [0, 7, 8, 14]
    assert shifted.last - shifted.first > 8
    snapshot = list(shifted.times)
    a.add("match", "game", "kill", 23, .99)
    assert shifted.closed and shifted.times == snapshot


def test_long_encounter_is_bounded_and_death_or_expiry_closes_it():
    a = Aggregator(8, 2, maximum_span=20)
    a.add("m", "s", "kill", 0, .99)
    first = a.add("m", "s", "kill", 7, .99)
    assert a.add("m", "s", "kill", 14, .99).id == first.id
    assert a.add("m", "s", "kill", 21, .99) is None
    assert first.closed
    second = a.add("m", "s", "kill", 28, .99)
    assert second.id != first.id and second.times == [21, 28]
    a.add("m", "s", "death", 29, .99)
    assert not second.closed and second.death_times == [29]
    a.add("m", "s", "player_alive", 30, .99)
    assert second.closed and a.active is None
    a.add("m", "s", "kill", 31, .99)
    third = a.add("m", "s", "kill", 32, .99)
    a.expire(40.1)
    assert third.closed and a.active is None


def test_trade_confirmation_after_death_keeps_three_kills_and_one_candidate():
    a = Aggregator(8, 2)
    a.add("m", "s", "kill", 939.187443125, .92)
    first = a.add("m", "s", "kill", 939.390843458, .92)
    death = a.add("m", "s", "death", 946.921857416, .98)
    assert death is first and not first.closed
    a.expire(947.7)  # Normal eight-second expiry cannot cut a pending trade.
    triple = a.add("m", "s", "kill", 948.140014916, .98)
    assert triple is first and triple.kind == "multikill" and triple.count == 3
    assert triple.death_times == [946.921857416]
    assert triple.times[-1] == 948.140014916  # Keep real confirmation time.
    assert len(a.candidates) == 1
    assert a.add("m", "s", "kill", 948.140014916, .98) is None
    assert triple.count == 3
    a.expire(948.93)
    assert triple.closed


def test_trade_does_not_expand_living_gap_or_cross_respawn_or_source():
    a = Aggregator(8, 2)
    a.add("m", "s", "kill", 0, .99)
    old = a.add("m", "s", "kill", 1, .99)
    exchange = a.add("m", "s", "death", 9.01, .99)
    assert old.closed
    assert a.add("m", "s", "kill", 10, .99) is exchange
    assert exchange.kind == "kill" and exchange.times == [10] and old.times == [0, 1]
    a.add("m", "s", "player_alive", 10.1, .99)
    assert a.add("m", "s", "kill", 10.05, .99) is None  # Late previous life.
    assert a.add("m", "s", "kill", 10.2, .99) is None
    assert a.add("m", "other", "kill", 10.3, .99) is None


def test_single_then_trade_promotes_death_without_duplicate_candidate():
    a = Aggregator()
    a.add("m", "s", "kill", 10, .99)
    death = a.add("m", "s", "death", 11, .99)
    assert death.kind == "kill" and death.count == 1 and death.death_times == [11]
    double = a.add("m", "s", "kill", 12, .99)
    assert double is death and double.kind == "multikill" and double.times == [10, 12]
    assert double.death_times == [11]
    a.add("m", "s", "player_alive", 12.1, .99)
    assert double.closed
    assert a.add("m", "s", "kill", 12.2, .99) is None


def test_one_for_one_requires_the_same_life_and_excludes_environment():
    a = Aggregator()
    death = a.add("m", "s", "death", 10, .98)
    assert a.add("m", "s", "kill", 10.4, .70) is death
    assert death.kind == "kill" and death.times == [10.4] and death.death_times == [10]
    assert death.first == 10 and death.last == 10.4 and death.confidence == .70

    for boundary in ("environment", "respawn", "time"):
        a = Aggregator()
        death = a.add("m", "s", "death", 10, .98, environmental=boundary == "environment")
        if boundary == "respawn":
            a.add("m", "s", "player_alive", 10.1, .8)
        a.add("m", "s", "kill", 12.1 if boundary == "time" else 10.4, .70)
        assert death.kind == "death"


def test_trade_grace_is_fixed_and_out_of_order_detection_does_not_duplicate():
    a = Aggregator()
    a.add("m", "s", "kill", 10, .99)
    candidate = a.add("m", "s", "kill", 11, .99)
    assert a.add("m", "s", "kill", 10.5, .99) is candidate
    assert candidate.times == [10, 10.5, 11]
    a.add("m", "s", "death", 12, .99)
    a.add("m", "s", "kill", 13.9, .99)
    assert a.add("m", "s", "kill", 14.01, .99) is None
    assert candidate.closed and candidate.times == [10, 10.5, 11, 13.9]


def test_simultaneous_personal_notifications_preserve_confirmed_count():
    a = Aggregator()
    candidate = a.add("match", "game", "kill", 50, 0.98, 3)
    assert candidate.count == 3
    assert candidate.times == [50, 50, 50]
    assert len(set(candidate.event_ids)) == 3


def test_multikill_confidence_is_conservative_and_window_excludes_old_kills():
    a = Aggregator()
    a.add("match", "game", "kill", 0, 0.99)
    assert a.add("match", "game", "kill", 8.001, 0.91) is None
    candidate = a.add("match", "game", "kill", 9, 0.97)
    assert candidate.times == [8.001, 9]
    assert candidate.confidence == 0.91


def test_match_or_source_change_cannot_combine_kills():
    a = Aggregator()
    a.add("old-match", "game", "kill", 10, 0.99)
    assert a.add("new-match", "game", "kill", 11, 0.99) is None
    assert a.add("new-match", "different-game", "kill", 12, 0.99) is None


def clip(tmp_path, name, kind="death", count=1, start=0, duration=15, **changes):
    path = tmp_path / f"{name}.mkv"
    path.write_bytes(b"readable fixture")
    values = dict(id=name, candidate_id=name, match_id="match", source="game", kind=kind, count=count,
                  event_times=[start + duration - 2] * count, confidence=0.98,
                  requested_at=start + duration, completed_at=start + duration + 1,
                  estimated_start=start, estimated_end=start + duration, path=str(path), duration=duration)
    values.update(changes)
    return Clip(**values)


def test_multikill_upgrade_and_overlapping_death_select_only_best_complete_clip(tmp_path):
    double = clip(tmp_path, "double", "multikill", 2, 10, candidate_id="same-encounter")
    triple = clip(tmp_path, "triple", "multikill", 3, 11, candidate_id="same-encounter")
    death = clip(tmp_path, "death", start=13)
    selected = select_clips([double, death, triple], "match")
    assert [c.id for c in selected] == ["triple"]


def test_selection_filters_other_match_missing_unfinished_played_and_over_budget(tmp_path):
    good = clip(tmp_path, "good", start=0)
    older = clip(tmp_path, "older", start=50, match_id="other")
    unfinished = clip(tmp_path, "unfinished", start=100, status="not_playable")
    played = clip(tmp_path, "played", start=150, played=True)
    missing = clip(tmp_path, "missing", start=200, path=str(tmp_path / "missing-file.mkv"))
    too_long = clip(tmp_path, "long", start=250, duration=46)
    selected = select_clips([older, unfinished, played, missing, too_long, good], "match")
    assert [c.id for c in selected] == ["good"]


def test_selection_honors_both_clip_count_and_total_duration(tmp_path):
    candidates = [clip(tmp_path, f"clip-{i}", start=30 * i) for i in range(5)]
    assert len(select_clips(candidates, "match")) == 3
    assert len(select_clips(candidates, "match", max_clips=3, max_seconds=29)) == 1
    assert len(select_clips(candidates, "match", max_clips=1, max_seconds=45)) == 1


def test_equal_kill_counts_prefer_faster_burst_before_recency(tmp_path):
    quick = clip(tmp_path, "quick", "multikill", 2, 0, event_times=[10, 11])
    slower = clip(tmp_path, "slower", "multikill", 2, 30, event_times=[36, 43])
    triple = clip(tmp_path, "triple", "multikill", 3, 60, event_times=[65, 68, 73])
    chosen = select_clips([slower, quick, triple], "match")
    assert [c.id for c in chosen] == ["triple", "quick", "slower"]


def test_archive_path_registry_survives_restart_and_does_not_delete_media(tmp_path):
    item = clip(tmp_path, "protected", protected=True)
    directory = tmp_path / "journal"
    first = Journal(directory)
    first.clip(item)
    with first.clips_path.open("a") as f:
        f.write("incomplete final record\n")
    second = Journal(directory)
    assert item.path in second.known_paths
    assert (tmp_path / "protected.mkv").exists()
