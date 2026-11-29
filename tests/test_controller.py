"""Risk-focused control integration tests with deterministic OBS and time.

Actual files are required, while their known durations are injected. These are
simulation tests; they do not assert that live OBS/Chinese recognition was tested.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import pytest

from splatreplay.clips import Clip, Journal
from splatreplay.config import Config
from splatreplay.controller import Controller
from splatreplay.obs import OBSEvent
from splatreplay.vision import Detection, Observation


@dataclass
class Clock:
    now: float = 100.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FakeOBS:
    def __init__(self):
        self.scene = "实时"
        self.buffer = True
        self.media_state = "OBS_MEDIA_STATE_STOPPED"
        self.settings = {}
        self.audio = {"游戏": {"volume": 0.8, "mute": False}, "回放媒体": {"volume": 0.6, "mute": True}}
        self.calls = []
        self.fail = set()
        self.on_save = None

    def request(self, name, data=None):
        data = data or {}
        self.calls.append((name, data))
        if name in self.fail:
            raise ConnectionError("模拟连接中断")
        if name == "GetCurrentProgramScene":
            return {"currentProgramSceneName": self.scene}
        if name == "SetCurrentProgramScene":
            self.scene = data["sceneName"]
        elif name == "GetReplayBufferStatus":
            return {"outputActive": self.buffer}
        elif name == "StopReplayBuffer":
            self.buffer = False
        elif name == "StartReplayBuffer":
            self.buffer = True
        elif name == "SaveReplayBuffer" and self.on_save:
            self.on_save()
        elif name == "GetInputVolume":
            return {"inputVolumeMul": self.audio[data["inputName"]]["volume"]}
        elif name == "GetInputMute":
            return {"inputMuted": self.audio[data["inputName"]]["mute"]}
        elif name == "SetInputVolume":
            self.audio[data["inputName"]]["volume"] = data["inputVolumeMul"]
        elif name == "SetInputMute":
            self.audio[data["inputName"]]["mute"] = data["inputMuted"]
        elif name == "SetInputSettings":
            self.settings = dict(data["inputSettings"])
        elif name == "GetInputSettings":
            return {"inputSettings": dict(self.settings)}
        elif name == "GetMediaInputStatus":
            return {"mediaState": self.media_state, "mediaCursor": 0}
        elif name == "TriggerMediaInputAction":
            self.media_state = (
                "OBS_MEDIA_STATE_PLAYING"
                if data["mediaAction"].endswith("RESTART") else "OBS_MEDIA_STATE_STOPPED"
            )
        return {}

    def count(self, name):
        return sum(call[0] == name for call in self.calls)


class FakeGuard:
    def __init__(self):
        self.active = False
        self.audio = []
        self.state = "idle"
        self.responsive = True
        self.arm_immediately = True
        self.linger_terminal_ack = False

    def write(self):
        pass

    def ack(self):
        return {"state": self.state} if self.responsive else None

    def arm(self, generation, audio):
        self.active, self.audio = True, list(audio)
        self.state = "armed" if self.arm_immediately else "idle"

    def disarm(self):
        self.active, self.audio = False, []
        self.state = "takeover" if self.linger_terminal_ack else "idle"


class Rig:
    def __init__(self, tmp_path):
        self.root = tmp_path
        self.clock, self.obs, self.guard = Clock(), FakeOBS(), FakeGuard()
        self.cfg = Config(source_name="原始游戏", live_scene="实时", replay_scene="回放", media_input="回放媒体",
                          live_audio_inputs=["游戏"], results_required=False, wait_for_intro=False,
                          loop_replays=False, transitions_enabled=False)
        self.controller = Controller(self.cfg, self.obs, self.guard, Journal(tmp_path / "journal"),
                                     clock=self.clock, duration=lambda path: 15.0)
        self.sequence = 0

    def event(self, name, **data):
        self.sequence += 1
        event = OBSEvent(name, data, self.clock(), self.sequence)
        self.controller.on_event(event)
        return event

    def observe(self, *kinds, status=None, **kwargs):
        events = [Detection(kind, self.clock(), kwargs.get("confidence", 0.99),
                            count=kwargs.get("count", 1), uncertain=kwargs.get("uncertain", False)) for kind in kinds]
        self.controller.observation(Observation(status or ("confirmed" if events else "valid"), events))

    def tick(self, seconds=0, reliable=True):
        self.clock.advance(seconds)
        if reliable:
            self.observe()
        self.controller.tick()

    def black(self, seconds=0, *kinds):
        """Deliver a fresh unknown black frame without fabricating a valid frame."""
        self.clock.advance(seconds)
        events = [Detection(kind, self.clock(), 0.99) for kind in kinds]
        self.controller.observation(Observation("unknown", events, reason="黑画面", issue="black_frame"))
        self.controller.tick()

    def auto_match(self):
        self.controller.start_auto()
        self.tick()
        self.tick()
        assert self.controller.buffer_reset is None
        self.tick(20)
        self.observe("match_active")

    def file(self, name):
        path = self.root / name
        path.write_bytes(b"readable test media, duration supplied by test")
        return path

    def saved(self, name="replay-1.mkv"):
        path = self.file(name)
        self.event("ReplayBufferSaved", savedReplayPath=str(path))
        return path

    def replay(self):
        self.auto_match()
        self.observe("death")
        self.tick(2)
        self.saved()
        self.observe("match_end")
        self.tick()
        self.tick()
        assert self.controller.mode == "replay"
        assert self.obs.scene == "回放"


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


@pytest.mark.parametrize("save", [True, False])
@pytest.mark.parametrize("play", [True, False])
def test_ordinary_death_storage_and_filler_are_independent(rig, save, play):
    rig.cfg.record_death_clips = save
    rig.cfg.play_death_fillers = play
    rig.auto_match()
    rig.observe("kill")
    rig.tick(4)
    rig.observe("death")
    rig.tick(2)
    assert rig.obs.count("SaveReplayBuffer") == int(save)
    if save:
        rig.saved()
    rig.observe("match_end")
    rig.tick()
    assert [c.kind for c in rig.controller.clips] == (["death"] if save else [])
    assert [c.kind for c in rig.controller.playlist] == (["death"] if save and play else [])
    assert rig.controller.playback_attempted


def test_late_trade_promotes_encounter_with_both_death_switches_off(rig):
    rig.cfg.record_death_clips = rig.cfg.play_death_fillers = False
    rig.auto_match()
    rig.observe("kill")
    rig.tick(4)
    rig.observe("death")
    assert not rig.controller.pending
    rig.tick(.7)
    rig.observe("kill")
    rig.tick(2)
    rig.saved()
    rig.observe("match_end")
    rig.tick()
    [clip] = rig.controller.playlist
    assert clip.kind == "multikill" and clip.count == 2 and len(clip.death_times) == 1
    assert rig.obs.count("SaveReplayBuffer") == 1


def test_one_for_one_is_saved_and_selected_with_death_fillers_off(rig):
    rig.cfg.record_death_clips = rig.cfg.play_death_fillers = False
    rig.auto_match()
    rig.observe("death")
    assert not rig.controller.pending
    rig.tick(.5)
    rig.observe("kill")
    rig.tick(2)
    rig.saved()
    rig.observe("match_end")
    rig.tick()
    clip, = rig.controller.playlist
    assert clip.kind == "kill" and clip.count == 1
    assert clip.event_times[0] - clip.death_times[0] == pytest.approx(.5)


def test_death_save_waits_for_actual_completion_then_end_can_play(rig):
    rig.auto_match()
    rig.observe("death")
    rig.tick(1.9)
    assert rig.obs.count("SaveReplayBuffer") == 0
    rig.tick(0.1)
    assert rig.obs.count("SaveReplayBuffer") == 1
    assert rig.controller.clips == []
    rig.observe("match_end")
    rig.tick(1)
    assert rig.obs.scene == "实时"
    path = rig.saved()
    rig.tick()
    assert rig.guard.active and rig.obs.scene == "实时"
    rig.tick()
    assert rig.controller.mode == "replay"
    assert rig.obs.settings["local_file"] == str(path)


def test_observation_mode_never_saves_switches_or_starts_buffer(rig):
    rig.observe("match_active")
    rig.observe("death", "match_end")
    rig.tick(5)
    assert rig.controller.mode == "observe"
    assert rig.obs.calls == []


@pytest.mark.parametrize("kind", ["death", "match_end", "match_start"])
def test_unknown_observation_cannot_create_business_events(rig, kind):
    rig.auto_match()
    before = rig.controller.match_id
    rig.observe(kind, status="unknown")
    assert rig.controller.phase == "in_match"
    assert rig.controller.match_id == before
    assert rig.controller.pending == []


def test_offline_or_stale_timestamps_are_not_obs_buffer_times(rig):
    rig.auto_match()
    rig.controller.observation(Observation("confirmed", [Detection("death", 1.0, 0.99)]))
    rig.controller.observation(Observation("confirmed", [Detection("death", rig.clock() + 5, 0.99)]))
    assert rig.controller.pending == []


def test_uncertain_or_zero_confidence_detections_do_not_create_events(rig):
    rig.auto_match()
    match_id = rig.controller.match_id
    rig.observe("death", uncertain=True)
    rig.observe("kill", uncertain=True, count=3)
    rig.observe("match_end", confidence=0)
    rig.observe("match_start", confidence=0)
    assert rig.controller.pending == []
    assert rig.controller.phase == "in_match"
    assert rig.controller.match_id == match_id


def test_serial_saving_waits_for_completion_of_previous_request(rig):
    rig.auto_match()
    rig.observe("death")
    rig.tick(1)
    rig.observe("death")
    rig.tick(1)
    rig.tick(1)
    assert rig.obs.count("SaveReplayBuffer") == 1
    assert len(rig.controller.pending) == 1
    rig.saved("first.mkv")
    rig.tick()
    assert rig.obs.count("SaveReplayBuffer") == 2
    rig.saved("second.mkv")
    assert len(rig.controller.clips) == 2


def test_completion_may_arrive_before_request_response(rig):
    rig.auto_match()
    rig.obs.on_save = lambda: rig.saved("before-response.mkv")
    rig.observe("death")
    rig.tick(2)
    assert len(rig.controller.clips) == 1
    assert rig.controller.clips[0].status == "saved"


def test_late_save_keeps_old_match_and_original_buffer_window(rig):
    rig.auto_match()
    old_match = rig.controller.match_id
    rig.observe("death")
    rig.tick(2)
    requested_at = rig.clock()
    rig.observe("match_start")
    assert rig.controller.match_id != old_match
    assert rig.controller.buffer_reset == "waiting_save"
    rig.tick(1)
    rig.saved()
    clip = rig.controller.clips[0]
    assert clip.match_id == old_match
    assert clip.status == "not_playable"
    assert clip.estimated_start == pytest.approx(requested_at - 15)
    rig.tick()
    rig.tick()
    rig.tick()
    assert rig.controller.buffer_reset is None
    assert rig.obs.scene == "实时"


def test_timeout_quarantines_slot_once_and_late_file_never_becomes_playable(rig):
    rig.auto_match()
    rig.observe("death")
    rig.tick(2)
    rig.tick(12.1)
    assert rig.controller.mode == "fault"
    assert rig.controller.save_poisoned
    generation = rig.controller.generation
    rig.tick(1)
    rig.tick(1)
    assert rig.controller.generation == generation
    assert sum(event["type"] == "save_timeout" for event in rig.controller.events) == 1
    rig.saved()
    assert rig.controller.clips[0].status == "not_playable"
    with pytest.raises(ValueError, match="歧义"):
        rig.controller.start_auto()


def test_unknown_manual_save_is_ignored_without_taking_ownership(rig):
    rig.auto_match()
    rig.saved("manual.mkv")
    assert rig.controller.clips == []


def test_save_request_error_preserves_ambiguous_job_for_late_completion(rig):
    rig.auto_match()
    rig.obs.fail.add("SaveReplayBuffer")
    rig.observe("death")
    with pytest.raises(ConnectionError):
        rig.tick(2)
    assert rig.controller.inflight is not None
    assert rig.controller.mode == "fault"
    rig.saved()
    assert rig.controller.clips[0].status == "not_playable"


def test_duplicate_saved_path_is_never_registered_twice(rig):
    rig.auto_match()
    rig.observe("death")
    rig.tick(2)
    path = rig.saved()
    rig.tick(1)
    rig.observe("death")
    rig.tick(2)
    rig.event("ReplayBufferSaved", savedReplayPath=str(path))
    assert len(rig.controller.clips) == 1
    assert rig.controller.mode == "fault"


def test_buffer_shorter_than_event_window_is_kept_but_not_played(rig):
    rig.auto_match()
    rig.controller.duration = lambda path: 1.0
    rig.observe("death")
    rig.tick(2)
    rig.saved()
    assert rig.controller.clips[0].status == "not_playable"


def test_new_match_preempts_replay_restores_audio_and_restarts_buffer(rig):
    rig.replay()
    old_match = rig.controller.match_id
    old_generation = rig.controller.generation
    rig.tick(0.6)
    rig.observe("match_end", "match_start")
    assert rig.obs.scene == "实时"
    assert rig.controller.mode == "auto"
    assert rig.controller.phase == "in_match"
    assert rig.controller.match_id != old_match
    assert rig.controller.generation > old_generation
    assert rig.controller.playing is None
    assert not rig.guard.active
    assert rig.obs.audio["游戏"] == {"volume": 0.8, "mute": False}
    assert rig.obs.audio["回放媒体"] == {"volume": 0.6, "mute": True}
    assert rig.controller.buffer_since is None
    rig.tick()
    rig.tick()
    assert rig.controller.buffer_since == rig.clock()
    rig.observe("death")
    assert rig.controller.pending == []  # Do not archive the just-played Program output.


def test_user_takeover_restores_audio_without_reclaiming_other_scene(rig):
    rig.replay()
    rig.obs.scene = "访谈"
    rig.event("CurrentProgramSceneChanged", sceneName="访谈")
    assert rig.controller.mode == "paused"
    assert rig.obs.scene == "访谈"
    assert rig.obs.audio["游戏"] == {"volume": 0.8, "mute": False}
    rig.tick(20)
    assert rig.obs.scene == "访谈"
    assert rig.controller.mode == "paused"


def test_scene_switch_during_guard_handshake_does_not_reclaim(rig):
    rig.auto_match()
    rig.observe("death")
    rig.tick(2)
    rig.saved()
    rig.observe("match_end")
    rig.tick()
    assert rig.controller.arming
    rig.obs.scene = "访谈"
    rig.tick()
    assert rig.obs.scene == "访谈"
    assert rig.controller.mode == "paused"


def test_expected_scene_event_is_distinguished_from_manual_switch(rig):
    rig.replay()
    rig.event("CurrentProgramSceneChanged", sceneName="回放")
    assert rig.controller.mode == "replay"
    rig.obs.scene = "实时"
    rig.event("CurrentProgramSceneChanged", sceneName="实时")
    assert rig.controller.mode == "paused"


def test_old_wrong_source_or_early_media_end_cannot_advance_playlist(rig):
    rig.replay()
    playing = rig.controller.playing
    rig.tick(0.6)
    rig.event("MediaInputPlaybackEnded", inputName="其他媒体")
    rig.event("MediaInputPlaybackEnded", inputName="回放媒体")
    old = OBSEvent("MediaInputPlaybackEnded", {"inputName": "回放媒体"}, rig.controller.play_started - 1, 1)
    rig.controller.on_event(old)
    assert rig.controller.playing is playing
    assert not playing.played
    rig.observe("match_start")
    calls_before = rig.obs.count("SetCurrentProgramScene")
    rig.controller.on_event(old)
    assert rig.obs.count("SetCurrentProgramScene") == calls_before
    assert rig.obs.scene == "实时"


def test_verified_media_end_finishes_and_restores_original_state(rig):
    rig.replay()
    clip = rig.controller.playing
    rig.tick(0.6)
    rig.clock.advance(14.4)
    rig.obs.media_state = "OBS_MEDIA_STATE_ENDED"
    rig.event("MediaInputPlaybackEnded", inputName="回放媒体")
    assert clip.played
    assert rig.obs.scene == "实时"
    assert rig.controller.mode == "auto"
    assert not rig.guard.active
    assert rig.obs.audio["回放媒体"] == {"volume": 0.6, "mute": True}


def test_two_selected_clips_advance_once_and_finish_round(rig):
    rig.auto_match()
    rig.observe("death")
    rig.tick(2)
    rig.saved("early.mkv")
    rig.tick(20)
    rig.observe("death")
    rig.tick(2)
    rig.saved("later.mkv")
    rig.observe("match_end")
    rig.tick()
    rig.tick()
    assert len(rig.controller.playlist) == 1
    first = rig.controller.playing
    rig.tick(0.6)
    rig.clock.advance(14.4)
    rig.obs.media_state = "OBS_MEDIA_STATE_ENDED"
    old_end = rig.event("MediaInputPlaybackEnded", inputName="回放媒体")
    second = rig.controller.playing
    assert second is not first and first.played
    assert rig.controller.mode == "replay"
    rig.controller.on_event(old_end)
    assert rig.controller.playing is second and not second.played
    rig.tick(0.6)
    rig.clock.advance(14.4)
    rig.obs.media_state = "OBS_MEDIA_STATE_ENDED"
    rig.event("MediaInputPlaybackEnded", inputName="回放媒体")
    assert second.played
    assert rig.controller.mode == "auto"
    assert rig.obs.scene == "实时"


@pytest.mark.parametrize("new_match", [False, True])
def test_disarmed_old_guard_ack_cannot_pause_normal_auto_before_next_lua_tick(rig, new_match):
    rig.replay()
    rig.guard.linger_terminal_ack = True
    if new_match:
        rig.observe("match_start")
    else:
        rig.tick(0.6)
        rig.clock.advance(14.4)
        rig.obs.media_state = "OBS_MEDIA_STATE_ENDED"
        rig.event("MediaInputPlaybackEnded", inputName="回放媒体")
    assert not rig.guard.active
    assert rig.guard.state == "takeover"  # Lua has not read active=false yet.
    rig.tick(0.1)
    assert rig.controller.mode == "auto"
    assert rig.obs.scene == "实时"


def test_input_loss_and_guard_loss_restore_live_while_disconnection_keeps_guard_armed(rig):
    rig.replay()
    rig.tick(2.1, reliable=False)
    assert rig.controller.mode == "fault"
    assert rig.obs.scene == "实时"
    assert not rig.guard.active


def test_fresh_post_match_black_frames_continue_replay_but_cannot_extend_ten_second_deadline(rig):
    rig.replay()
    clip = rig.controller.playing
    save_count = rig.obs.count("SaveReplayBuffer")
    rig.black(0.25)
    for _ in range(9):
        rig.black(1)
        assert rig.controller.mode == "replay"
        assert rig.controller.playing is clip
        assert not rig.controller.reliable
    rig.black(0.75)
    assert rig.controller.mode == "replay"
    assert rig.guard.active
    assert rig.obs.count("SaveReplayBuffer") == save_count
    # Exactly ten seconds from the FIRST black frame, despite fresh arrivals.
    rig.black(0.25)
    assert rig.controller.mode == "fault"
    assert rig.obs.scene == "实时"
    assert rig.controller.playing is None
    assert not rig.guard.active
    assert rig.obs.audio["游戏"] == {"volume": 0.8, "mute": False}
    assert rig.obs.audio["回放媒体"] == {"volume": 0.6, "mute": True}


@pytest.mark.parametrize("late_black_arrives", [False, True])
def test_post_match_black_grace_does_not_hide_a_capture_outage(rig, late_black_arrives):
    rig.replay()
    rig.black(0.25)
    rig.clock.advance(rig.cfg.input_timeout + 0.1)
    if late_black_arrives:
        # Receiving another black frame after the outage must not revive grace.
        rig.black()
    else:
        rig.controller.tick()
    assert rig.controller.mode == "fault"
    assert rig.obs.scene == "实时"
    assert not rig.guard.active


def test_black_frame_cannot_begin_grace_after_old_reliable_input(rig):
    rig.replay()
    rig.clock.advance(rig.cfg.input_timeout + 0.1)
    rig.black()
    assert rig.controller.mode == "fault"
    assert rig.obs.scene == "实时"


@pytest.mark.parametrize("phase", ["unknown", "lobby", "starting", "in_match"])
def test_black_frames_outside_confirmed_match_end_keep_normal_timeout(rig, phase):
    rig.auto_match()
    rig.controller.phase = phase
    rig.black(0.25)
    rig.black(1)
    rig.black(1)
    assert rig.controller.mode == "fault"
    assert rig.obs.scene == "实时"


def test_post_match_black_without_prior_reliable_frame_gets_no_grace(rig):
    rig.controller.start_auto()
    rig.controller.phase = "ended"
    assert not rig.controller.reliable
    rig.black(0.25)
    rig.black(1)
    rig.black(1)
    assert rig.controller.mode == "fault"


def test_black_frames_do_not_create_events_or_save_waiting_candidate(rig):
    rig.auto_match()
    match_id = rig.controller.match_id
    rig.observe("death")
    rig.observe("match_end")
    assert len(rig.controller.pending) == 1
    rig.black(0.25, "death", "kill", "match_start")
    rig.black(1)
    rig.black(1)
    assert rig.controller.mode == "auto"
    assert rig.controller.phase == "ended"
    assert rig.controller.match_id == match_id
    assert len(rig.controller.pending) == 1
    assert rig.obs.count("SaveReplayBuffer") == 0
    assert rig.obs.count("SetCurrentProgramScene") == 0
    assert not rig.guard.active
    rig.observe()
    rig.controller.tick()
    assert rig.obs.count("SaveReplayBuffer") == 1


def test_black_frames_cannot_start_first_replay_even_with_saved_clips(rig):
    rig.auto_match()
    rig.observe("death")
    rig.tick(2)
    rig.saved()
    rig.observe("match_end")
    rig.black(0.25)
    rig.black(1)
    rig.black(1)
    assert rig.controller.mode == "auto"
    assert rig.controller.playing is None
    assert not rig.controller.arming
    assert not rig.guard.active
    assert rig.obs.scene == "实时"
    assert rig.obs.count("SetInputSettings") == 0


def test_black_during_guard_handshake_cannot_start_first_replay(rig):
    rig.auto_match()
    rig.observe("death")
    rig.tick(2)
    rig.saved()
    rig.observe("match_end")
    rig.tick()
    assert rig.controller.arming
    rig.black(0.25)
    assert rig.controller.mode == "auto"
    assert rig.controller.playing is None
    assert not rig.controller.arming
    assert not rig.guard.active
    assert rig.obs.scene == "实时"
    assert rig.obs.count("SetInputSettings") == 0


def test_media_ended_can_advance_existing_playlist_during_black_grace(rig):
    rig.replay()
    first = rig.controller.playing
    second = replace(first, id="second", candidate_id="second", path=str(rig.file("second-selected.mkv")))
    rig.controller.playlist.append(second)
    rig.tick(10)
    assert rig.controller.play_confirmed
    for _ in range(10):
        rig.black(0.5)
    assert rig.controller.mode == "replay" and not rig.controller.reliable
    rig.obs.media_state = "OBS_MEDIA_STATE_ENDED"
    ended = rig.event("MediaInputPlaybackEnded", inputName="回放媒体")
    assert first.played
    assert rig.controller.playing is second
    assert rig.controller.mode == "replay"
    assert rig.obs.scene == "回放"
    assert rig.obs.settings["local_file"] == second.path
    rig.controller.on_event(ended)
    assert rig.controller.playing is second and not second.played
    # Advancing the playlist must not reset the first black frame's deadline.
    for _ in range(5):
        rig.black(1)
    rig.black(0.5)
    assert rig.controller.mode == "fault"
    assert rig.obs.scene == "实时"


def test_new_match_immediately_preempts_replay_during_black_grace(rig):
    rig.replay()
    match_id = rig.controller.match_id
    generation = rig.controller.generation
    rig.black(0.25)
    rig.black(1)
    rig.black(1)
    assert rig.controller.mode == "replay"
    rig.observe("match_end", "match_start")
    assert rig.controller.mode == "auto"
    assert rig.controller.phase == "in_match"
    assert rig.controller.match_id != match_id
    assert rig.controller.generation > generation
    assert rig.controller.playing is None and not rig.controller.playlist
    assert rig.obs.scene == "实时"
    assert rig.obs.audio["游戏"] == {"volume": 0.8, "mute": False}
    assert rig.obs.audio["回放媒体"] == {"volume": 0.6, "mute": True}


def test_last_clip_finishing_during_black_returns_live_without_restarting_replay(rig):
    rig.replay()
    rig.tick(10)
    for _ in range(10):
        rig.black(0.5)
    rig.obs.media_state = "OBS_MEDIA_STATE_ENDED"
    rig.event("MediaInputPlaybackEnded", inputName="回放媒体")
    assert rig.controller.mode == "auto" and rig.obs.scene == "实时"
    assert not rig.guard.active
    assert rig.obs.audio["游戏"] == {"volume": 0.8, "mute": False}
    assert rig.obs.audio["回放媒体"] == {"volume": 0.6, "mute": True}
    starts = rig.obs.count("SetInputSettings")
    for _ in range(5):
        rig.black(1)
    assert rig.controller.mode == "auto"
    rig.black(0.5)
    assert rig.controller.mode == "fault"
    assert rig.obs.count("SetInputSettings") == starts


def test_media_end_at_black_deadline_cannot_start_next_clip_before_tick(rig):
    rig.replay()
    first = rig.controller.playing
    rig.controller.playlist.append(replace(first, id="next", path=str(rig.file("next.mkv"))))
    rig.tick(10)
    rig.black(0.25)
    for _ in range(9):
        rig.black(1)
    # Runtime delivers media completion before tick checks the input timeout.
    rig.clock.advance(1)
    rig.controller.observation(Observation("unknown", issue="black_frame"))
    starts = rig.obs.count("SetInputSettings")
    rig.obs.media_state = "OBS_MEDIA_STATE_ENDED"
    rig.event("MediaInputPlaybackEnded", inputName="回放媒体")
    assert rig.obs.count("SetInputSettings") == starts
    assert rig.obs.scene == "实时" and rig.controller.playing is None
    rig.controller.tick()
    assert rig.controller.mode == "fault"


def test_capture_failure_after_long_black_does_not_add_another_timeout(rig):
    rig.replay()
    rig.black(0.25)
    for _ in range(3):
        rig.black(1)
    rig.controller.observation(Observation("unknown", reason="截图失败"))
    rig.controller.tick()
    assert rig.controller.mode == "fault"
    assert rig.obs.scene == "实时"


def test_user_scene_change_still_takes_control_during_black_grace(rig):
    rig.replay()
    rig.black(0.25)
    rig.black(1)
    rig.black(1)
    rig.obs.scene = "访谈"
    switches = rig.obs.count("SetCurrentProgramScene")
    rig.event("CurrentProgramSceneChanged", sceneName="访谈")
    assert rig.controller.mode == "paused"
    assert rig.controller.playing is None
    assert rig.obs.scene == "访谈"
    assert rig.obs.count("SetCurrentProgramScene") == switches
    assert rig.obs.audio["游戏"] == {"volume": 0.8, "mute": False}
    assert not rig.guard.active
    rig.tick(20, reliable=False)
    assert rig.controller.mode == "paused" and rig.obs.scene == "访谈"


def test_capture_error_cancels_black_grace_and_further_black_cannot_reopen_it(rig):
    rig.replay()
    rig.black(0.25)
    rig.clock.advance(0.25)
    rig.controller.observation(Observation("unknown", reason="截图失败"))
    rig.controller.tick()
    assert rig.controller.mode == "replay"
    rig.black(0.5)
    rig.black(0.5)
    rig.black(0.75)
    assert rig.controller.mode == "fault"
    assert rig.obs.scene == "实时"


def test_valid_input_restores_eligibility_for_a_later_black_transition(rig):
    rig.replay()
    rig.black(0.25)
    rig.clock.advance(0.25)
    rig.controller.observation(Observation("unknown", reason="截图失败"))
    rig.controller.tick()
    rig.black(0.25)
    rig.observe()
    rig.controller.tick()
    rig.black(0.25)
    for _ in range(3):
        rig.black(1)
    assert rig.controller.mode == "replay"
    assert rig.obs.scene == "回放"


def test_black_transition_diagnostics_are_recorded_once_then_recovered(rig):
    rig.replay()
    rig.black(0.25)
    rig.black(1)
    rig.black(1)
    rig.observe()
    rig.controller.tick()
    failures = [e for e in rig.controller.events if e["type"] == "input_unreliable"]
    recoveries = [e for e in rig.controller.events if e["type"] == "input_recovered"]
    assert len(failures) == len(recoveries) == 1
    assert failures[0]["issue"] == "black_frame"
    assert recoveries[0]["issue"] == "black_frame"
    assert recoveries[0]["duration_seconds"] == pytest.approx(2)
    assert rig.controller.mode == "replay"


def test_disconnection_during_restore_keeps_recovery_payload_for_lua(rig):
    rig.replay()
    rig.obs.fail.update({"GetCurrentProgramScene", "SetInputVolume", "SetInputMute"})
    rig.controller.fail("连接丢失")
    assert rig.guard.active
    assert rig.guard.audio
    assert rig.controller.mode == "fault"
    assert "OBS 回退" in rig.controller.reason


def test_buffer_restart_requires_status_confirmation_and_timeout_is_safe(rig):
    rig.controller.start_auto()
    rig.obs.buffer = True  # Simulate stop request accepted but never completed.
    rig.tick(5.1)
    assert rig.controller.mode == "fault"
    assert rig.controller.buffer_since is None


def test_resume_auto_discards_previous_aggregation_context(rig):
    rig.auto_match()
    rig.observe("kill")
    rig.controller.takeover("暂停")
    rig.controller.start_auto()
    rig.tick()
    rig.tick()
    rig.observe("match_active")
    rig.observe("kill")
    assert not rig.controller.aggregate.candidates


def test_completed_clips_from_other_matches_are_not_used_to_fill_playlist(rig):
    rig.auto_match()
    path = rig.file("old.mkv")
    rig.controller.clips.append(Clip("old", "old", "old-match", "原始游戏", "death", 1, [10], 1,
                                     12, 12, 0, 12, str(path), 12))
    rig.observe("match_end")
    rig.tick()
    assert rig.controller.mode == "auto"
    assert not rig.guard.active


@pytest.mark.parametrize("order", [("results_team", "results_exit"),
                                  ("results_exit", "results_team")])
def test_team_results_hold_survives_same_frame_exit_in_either_rule_order(rig, order):
    rig.cfg.results_required = True
    rig.auto_match()
    rig.observe("death")
    rig.tick(2)
    rig.saved()
    rig.observe("match_end")
    rig.observe("results_personal")
    rig.observe(*order)
    ready_at = rig.clock() + rig.cfg.results_hold_seconds
    assert rig.controller.results_ready_at == ready_at
    rig.tick(rig.cfg.results_hold_seconds - .1)
    assert not rig.guard.active
    rig.tick(.1)
    assert rig.guard.active


def test_exit_and_repeated_team_do_not_shorten_or_renew_confirmed_team_hold(rig):
    rig.cfg.results_required = True
    rig.auto_match()
    rig.observe("match_end")
    rig.observe("results_personal", "results_team")
    ready_at = rig.controller.results_ready_at
    rig.tick(.5)
    rig.observe("results_exit")
    assert rig.controller.results_ready_at == ready_at
    rig.tick(.5)
    rig.observe("results_team", "results_exit")
    assert rig.controller.results_ready_at == ready_at


def _ended_match_with_clip(rig):
    rig.cfg.results_required = True
    rig.auto_match()
    rig.observe("death")
    rig.tick(2)
    rig.saved()
    rig.observe("match_end")


def test_challenge_summary_requires_this_match_end_and_personal_page(rig):
    rig.cfg.results_required = True
    rig.auto_match()
    rig.observe("results_personal", "results_skip")
    assert rig.controller.results_ready_at is None
    rig.observe("match_end", "results_skip")
    assert rig.controller.results_ready_at is None
    rig.observe("results_personal")
    rig.tick(10)
    assert rig.controller.results_ready_at is None  # Never guess from elapsed time alone.
    rig.observe("results_skip")
    assert rig.controller.results_ready_at == rig.clock() + rig.cfg.results_skip_delay_seconds


def test_positive_challenge_headings_after_finish_when_personal_frame_was_skipped(rig):
    rig.cfg.results_required = True
    rig.auto_match()
    rig.observe("match_end")
    def challenge():
        event = Detection("results_skip", rig.clock(), .98, reason="模板证据：results_skip_challenge_end")
        rig.controller.observation(Observation("valid",[event],{}))
    challenge()
    assert rig.controller.results_ready_at is None
    rig.tick(7)
    challenge()
    assert rig.controller.results_ready_at == rig.clock() + rig.cfg.results_skip_delay_seconds
    assert not rig.controller.personal_seen and not rig.controller.team_seen


@pytest.mark.parametrize("delay", [0., 3., 30.])
def test_challenge_summary_delay_is_fixed_and_exit_cannot_shorten_it(rig, delay):
    rig.cfg.results_skip_delay_seconds = delay
    _ended_match_with_clip(rig)
    rig.observe("results_personal", "results_skip")
    ready_at = rig.clock() + delay
    assert rig.controller.results_ready_at == ready_at
    if delay:
        rig.tick(delay - .1)
        assert not rig.guard.active
        rig.observe("results_skip", "results_exit")
        assert rig.controller.results_ready_at == ready_at
        rig.tick(.1)
    else:
        rig.tick()
    assert rig.guard.active
    assert len([e for e in rig.controller.events if e["type"] == "results_skip_wait"]) == 1


@pytest.mark.parametrize("order", [("results_team", "results_skip"),
                                  ("results_skip", "results_team")])
def test_team_page_supersedes_skip_delay_in_either_rule_order(rig, order):
    _ended_match_with_clip(rig)
    rig.cfg.results_skip_delay_seconds = 30
    rig.observe("results_personal", *order)
    assert rig.controller.results_ready_at == rig.clock() + rig.cfg.results_hold_seconds
    assert rig.controller.results_skip_ready_at is None
    rig.tick(rig.cfg.results_hold_seconds)
    assert rig.guard.active


def test_later_team_page_replaces_skip_deadline_without_repeated_extension(rig):
    _ended_match_with_clip(rig)
    rig.observe("results_personal", "results_skip")
    rig.tick(1)
    rig.observe("results_team")
    ready_at = rig.clock() + rig.cfg.results_hold_seconds
    assert rig.controller.results_ready_at == ready_at
    rig.tick(.1)
    rig.observe("results_team", "results_skip", "results_exit")
    assert rig.controller.results_ready_at == ready_at


@pytest.mark.parametrize("interrupt", ["unknown", "black", "match_start", "match_intro", "reset"])
def test_interruption_cancels_pending_challenge_summary_gate(rig, interrupt):
    _ended_match_with_clip(rig)
    rig.cfg.wait_for_intro = True
    rig.observe("results_personal", "results_skip")
    if interrupt == "unknown":
        rig.observe(status="unknown")
    elif interrupt == "black":
        rig.black()
    elif interrupt == "reset":
        rig.controller.reset_input("测试输入已重置")
    else:
        rig.observe(interrupt)
    assert rig.controller.results_ready_at is None
    assert rig.controller.results_skip_ready_at is None
    rig.tick(4)
    assert not rig.guard.active
    if interrupt in {"unknown", "black"}:
        rig.observe("results_skip")
        assert rig.controller.results_ready_at is None  # Repeated cue cannot resurrect cancelled deadline.


def test_full_match_recording_gate_does_not_consume_automatic_playlist(rig):
    _ended_match_with_clip(rig)
    rig.controller.recording_ready = False
    rig.observe("results_personal", "results_skip")
    rig.tick(rig.cfg.results_skip_delay_seconds)
    assert not rig.guard.active and not rig.controller.playback_attempted
    assert not rig.controller.playlist
    rig.controller.recording_ready = True
    rig.tick()
    assert rig.guard.active and rig.controller.playback_attempted


def test_new_owned_buffer_is_filed_before_journal_and_archive_callback(rig):
    from pathlib import Path
    from splatreplay.storage import ArchiveStore, read_archive_index
    rig.cfg.replay_save_dir = str(rig.root)
    store = ArchiveStore(rig.controller.journal.directory)
    rig.controller.on_clip_saved = store.register_saved
    rig.auto_match()
    rig.observe("death")
    rig.tick(2)
    original = rig.saved()
    clip = rig.controller.clips[-1]
    assert not original.exists()
    assert Path(clip.path).parent == rig.root / "SplaReplay/原始缓存" / clip.match_id
    assert Path(clip.path).exists()
    assert read_archive_index(rig.controller.journal.directory)["owned"][clip.id]["path"] == clip.path


def test_buffer_move_failure_keeps_original_and_valid_clip(rig, monkeypatch):
    from splatreplay.storage import StorageError
    def refused(*args, **kwargs):
        raise StorageError("保留原位置")
    monkeypatch.setattr("splatreplay.controller.organize_saved_media", refused)
    rig.cfg.replay_save_dir = str(rig.root)
    rig.auto_match()
    rig.observe("death")
    rig.tick(2)
    original = rig.saved()
    clip = rig.controller.clips[-1]
    assert original.exists() and clip.path == str(original) and clip.status == "saved"
    assert any(event["type"] == "media_organization_failed" for event in rig.controller.events)


def test_ambiguous_buffer_completion_is_not_moved(rig):
    rig.cfg.replay_save_dir = str(rig.root)
    rig.auto_match()
    rig.observe("death")
    rig.tick(2)
    rig.controller.save_poisoned = True
    original = rig.saved()
    assert original.exists() and rig.controller.clips[-1].status == "not_playable"
    assert not (rig.root / "SplaReplay").exists()


def test_switch_capture_in_lobby_serializes_with_owned_saves_without_starting_match(rig):
    c = rig.controller
    c.start_auto()
    rig.tick()
    rig.tick()
    rig.tick(5)
    assert not c.match_id
    c.request_manual_capture(rig.clock())
    rig.tick()
    assert rig.obs.count("SaveReplayBuffer") == 1
    rig.saved()
    assert c.match_id is None and c.clips[0].match_id == c.free_capture_id
    assert c.clips[0].kind == "manual" and c.clips[0].status == "saved"


def test_spectator_replay_skips_events_and_resumes_on_next_live_match(rig):
    rig.auto_match()
    ignored = Observation("unknown", reason="游戏内回放机，暂停识别", issue="game_replay")
    for _ in range(30):
        rig.clock.advance(1)
        rig.controller.observation(ignored)
        rig.tick(reliable=False)
    assert rig.controller.mode == "auto"
    assert rig.controller.match_id is None and not rig.controller.reliable
    assert rig.obs.scene == rig.cfg.live_scene and rig.obs.count("SaveReplayBuffer") == 0
    rig.observe("match_intro")
    assert rig.controller.match_id and rig.controller.reliable
