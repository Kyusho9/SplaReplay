"""Two small state machines, with serial saves and preemptible playback.

All methods run on one control thread. Detector timestamps MUST be from this
live session's monotonic clock; the offline analyser never calls this class.
"""
from __future__ import annotations

import copy
import math
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from .clips import (Aggregator, Candidate, Clip, Journal, SWITCH_CAPTURE_SECONDS,
                    matches_capture_window, media_duration, readable, select_clips)
from .obs import OBSError
from .review import ManualReview
from .replay_phrases import summary_from_events
from .visual_themes import choose_theme
from .storage import organize_saved_media, StorageError


def _aggregator(cfg):
    span = min(120., getattr(cfg, "multikill_max_span", 120.))
    span -= getattr(cfg, "highlight_pre_roll", 3.) + cfg.post_roll
    return Aggregator(cfg.multikill_window, cfg.multikill_min, max(1., span))


@dataclass
class SaveJob:
    candidate: Candidate
    due: float
    requested_at: float | None = None
    cancelled: bool = False
    buffer_since: float | None = None
    source_epoch: str = ""


class Controller:
    # A valid black screenshot after a confirmed finish can be a loading
    # transition. This is a bounded continuation allowance, not new evidence
    # of a match end and not a replacement for the capture-outage timeout.
    POST_MATCH_BLACK_GRACE_SECONDS = 10.0
    BUFFER_PHASE_TIMEOUT = 5.0
    BUFFER_RETRY_INTERVAL = .5

    def __init__(self, cfg, obs, guard, journal: Journal, clock=time.monotonic, duration=media_duration,
                 overlay=None, badge=None, hold_frame=None, on_clip_saved=None, highlight_processor=None):
        self.cfg, self.obs, self.guard, self.journal = cfg, obs, guard, journal
        self.clock, self.duration = clock, duration
        self.mode, self.phase, self.reason = "observe", "unknown", "只识别画面"
        self.match_id = None
        self.free_capture_id = "free-" + uuid.uuid4().hex
        self._previous_manual_press = None
        self.source_epoch = uuid.uuid4().hex
        self.generation = 0
        self.aggregate = _aggregator(cfg)
        self.pending: list[SaveJob] = []
        self.inflight: SaveJob | None = None
        self.clips: list[Clip] = []
        self.events: list[dict] = []
        self.reliable = False
        self.last_good = self.clock()
        self.input_issue = ""
        self.input_reason = ""
        self.input_unknown_since: float | None = None
        self.black_started_at: float | None = None
        self.last_black_at: float | None = None
        self.black_grace_blocked = False
        self.buffer_since: float | None = None
        self.buffer_reset = None
        self.reset_started = 0.
        self.buffer_phase_started = 0.
        self.buffer_last_request = 0.
        self.buffer_start_attempts = 0
        self.buffer_start_in_progress = False
        self.buffer_last_status = None
        self.current_scene = None
        self.expected_scene: tuple[str, float] | None = None
        self.audio: list[dict] = []
        self.playlist: list[Clip] = []
        self.playing: Clip | None = None
        self.play_started = 0.
        self.play_confirmed = False
        self.play_generation = -1
        self.play_round_started = 0.
        self.last_media_poll = 0.
        self.preview_cursor = None
        self.playback_attempted = False
        # The optional match recorder releases this only once its live-game
        # output has stopped, so an automatic replay cannot enter that file.
        self.recording_ready = True
        self.highlights_ready = True
        self.prepared_playlist = None
        self.highlight_processor = highlight_processor
        self.arming = False
        self.arm_started = 0.
        self.save_poisoned = False
        self.overlay = overlay
        self.badge = badge
        self.hold_frame = hold_frame
        self.on_clip_saved = on_clip_saved
        self._badge_theme = None
        self.transition = None
        self.selected_pool: list[Clip] = []
        self.play_cycle = 0
        self.personal_seen = self.team_seen = False
        self.ended_observation = None
        self.results_ready_at = None
        self.results_skip_ready_at = None
        self.results_skip_seen = False
        self.next_match_pending = None
        self.last_intro_at = -100.
        self.review = ManualReview(self)

    def log(self, event_type, **data):
        record = {"at": self.clock(), "recorded_at": time.time(), "match_id": self.match_id, "source": self.cfg.source_name,
                  "source_epoch": self.source_epoch, **data}
        self.events.append({"type": event_type, **record})
        self.events = self.events[-200:]
        self.journal.event(event_type, **record)

    def start_auto(self):
        if self.save_poisoned or self.inflight:
            raise ValueError("保存完成通知存在歧义；请停止并重新连接，不能直接恢复自动")
        current = self.obs.request("GetCurrentProgramScene")["currentProgramSceneName"]
        if current != self.cfg.live_scene:
            raise ValueError("请先在 OBS 切到指定实时场景，再启用自动")
        self.invalidate("启用自动，等待新的局前/对局信号")
        self.current_scene, self.mode, self.phase = current, "auto", "unknown"
        self.match_id = None
        self.next_match_pending = None
        self.personal_seen = self.team_seen = False
        self.results_ready_at = None
        self.aggregate = _aggregator(self.cfg)
        self.reason = "自动运行；等待已校准的局前/对局信号"
        self.request_buffer_reset()

    def invalidate(self, reason):
        self.free_capture_id = "free-" + uuid.uuid4().hex
        self.aggregate.close()
        self.prepared_playlist = None
        self.highlights_ready = True
        self._cancel_results_skip()
        self.results_skip_seen = False
        self.generation += 1
        self.ended_observation = None
        for job in self.pending:
            self.log("save_cancelled", candidate_id=job.candidate.id, reason=reason)
        self.pending.clear()
        if self.inflight:
            self.inflight.cancelled = True
        self.playlist.clear()
        self.selected_pool.clear()
        self.play_generation = -1
        self.playback_attempted = False

    def _cancel_results_skip(self):
        if self.results_skip_ready_at is not None:
            self.results_ready_at = None
            self.results_skip_ready_at = None

    def request_buffer_reset(self):
        self.buffer_since = None
        if self.buffer_reset is not None:
            return  # A new-match observation cannot renew an outstanding reset.
        # A late saved event must finish against its original job before reset.
        if self.inflight:
            self.buffer_reset = "waiting_save"
            return
        active = self.obs.request("GetReplayBufferStatus")["outputActive"]
        self.reset_started = self.clock()
        self.buffer_phase_started = self.reset_started
        self.buffer_start_attempts = 0
        self.buffer_start_in_progress = False
        self.buffer_last_status = None
        self.buffer_reset = "stopping" if active else "starting"
        self.log("buffer_reset_requested", phase=self.buffer_reset, output_active=active)
        self._buffer_request("StopReplayBuffer" if active else "StartReplayBuffer")

    def _buffer_request(self, request):
        self.buffer_last_request = self.clock()
        if request == "StartReplayBuffer":
            self.buffer_start_attempts += 1
        try:
            self.obs.request(request)
            result = "accepted"
        except OBSError as exc:
            # Frontend flags can change between the status poll and this call.
            # Neither response proves the reset completed: poll again below.
            if (request, exc.code) not in {("StartReplayBuffer", 500), ("StopReplayBuffer", 501)}:
                raise
            result = "already_active" if exc.code == 500 else "already_inactive"
        self.log("buffer_request", request=request, result=result, phase=self.buffer_reset,
                 start_attempts=self.buffer_start_attempts)

    def _buffer_tick(self, now):
        if self.buffer_reset == "waiting_save":
            if not self.inflight:
                self.buffer_reset = None
                self.request_buffer_reset()
            return
        if self.buffer_reset is None:
            return
        if now - self.buffer_phase_started >= self.BUFFER_PHASE_TIMEOUT:
            phase = self.buffer_reset
            self.log("buffer_reset_failed", phase=phase, output_active=self.buffer_last_status,
                     start_attempts=self.buffer_start_attempts,
                     starting_event_seen=self.buffer_start_in_progress,
                     elapsed_seconds=now - self.buffer_phase_started)
            reason = ("回放缓冲停止未得到状态确认" if phase == "stopping" else
                      f"回放缓冲启动未得到状态确认（已尝试 {self.buffer_start_attempts} 次）")
            self.fail(reason)
            return
        active = self.obs.request("GetReplayBufferStatus")["outputActive"]
        if active != self.buffer_last_status:
            self.log("buffer_status", phase=self.buffer_reset, output_active=active)
            self.buffer_last_status = active
        if self.buffer_reset == "stopping" and not active:
            self.buffer_reset = "starting"
            self.buffer_phase_started = self.clock()
            self.buffer_start_in_progress = False
            self._buffer_request("StartReplayBuffer")
        elif self.buffer_reset == "starting" and active:
            self.buffer_reset, self.buffer_since = None, self.clock()
            self.log("buffer_ready", start_attempts=self.buffer_start_attempts,
                     reason="重新确认缓冲已启动；短缓冲期间跳过高光")
        elif (self.buffer_reset == "starting" and not active and not self.buffer_start_in_progress
              and now - self.buffer_last_request >= self.BUFFER_RETRY_INTERVAL):
            # LiveHime/OBS can report stopped before encoder cleanup finishes.
            # The frontend then accepts Start but its UI silently skips it while
            # the core output is still active. Retry only confirmed inactivity,
            # with a fixed phase deadline; never repeat Stop or renew the timer.
            self._buffer_request("StartReplayBuffer")

    def observation(self, observation):
        now = self.clock()
        was_reliable = self.reliable
        self.reliable = observation.status != "unknown"
        if self.reliable:
            self.last_good = now
            if self.input_unknown_since is not None:
                self.log("input_recovered", issue=self.input_issue,
                         duration_seconds=now - self.input_unknown_since)
            self.input_issue = self.input_reason = ""
            self.input_unknown_since = None
            self.black_started_at = self.last_black_at = None
            self.black_grace_blocked = False
        if not self.reliable:
            self._cancel_results_skip()
            issue = observation.issue
            if issue == "game_replay":
                # A known spectator feed is healthy input, but never arms gameplay saves or results.
                self.last_good = now
                self.next_match_pending = None
                if self.input_issue != issue and not self.review.active:
                    self.invalidate(observation.reason)
                    if self.mode == "replay" or self.arming:
                        self.restore_live(observation.reason, mode="auto")
                    self.phase, self.match_id = "lobby", None
            changed = self.input_unknown_since is None or issue != self.input_issue
            if self.input_unknown_since is None:
                self.input_unknown_since = now
            if issue == "black_frame" and self.phase == "ended" and not self.black_grace_blocked:
                if self.black_started_at is None:
                    if was_reliable and now - self.last_good <= self.cfg.input_timeout:
                        self.black_started_at = self.last_black_at = now
                    else:
                        self.black_grace_blocked = True
                elif self.last_black_at is not None and now - self.last_black_at <= self.cfg.input_timeout:
                    self.last_black_at = now
                else:
                    self.black_grace_blocked = True
            else:
                self.black_grace_blocked = True
            if self.black_grace_blocked:
                self.black_started_at = self.last_black_at = None
            self.input_issue, self.input_reason = issue, observation.reason
            if changed:
                self.log("input_unreliable", issue=issue, reason=observation.reason,
                         black_grace_seconds=(self.POST_MATCH_BLACK_GRACE_SECONDS
                                              if self._post_match_black_allowed(now) else 0))
            return
        # Input frames may not introduce timestamps from a file/other clock.
        events = [e for e in observation.events if 0 <= now - e.observed_at <= max(2., self.cfg.input_timeout)]
        starts = [e for e in events if e.kind == "match_start" and not e.uncertain and e.confidence > 0]
        intros = [e for e in events if e.kind == "match_intro" and not e.uncertain and e.confidence > 0]
        if intros and now - self.last_intro_at > 20:
            self.last_intro_at = now
            self._new_match(intros[0])
            return
        if starts:
            if self.transition and self.transition.get("next_match_return"):
                return  # A late matching cue cannot schedule a second reset.
            self._cancel_results_skip()
            if self.cfg.wait_for_intro:
                if self.next_match_pending is None:
                    self.next_match_pending = starts[0]
                    self.log("next_match_pending", observed_at=starts[0].observed_at)
                    if self.mode not in {"fault", "paused"}:
                        self.reason = "下一局准备中；等待地图或队伍登场切回"
            else:
                self._new_match(starts[0])
            return  # Highest priority, even when an end marker coexists.
        for event in events:
            self.log("detection", **asdict(event))
            if event.uncertain or event.confidence <= 0:
                continue
            if (event.kind == "match_active" and self.transition
                    and (self.transition.get("returning") or self.transition.get("next_match_return"))):
                # The intro and active-HUD detectors can confirm on adjacent
                # frames. Let the bounded return finish rather than turning a
                # normal next-match observation into an emergency hard cut.
                if not self.transition.get("next_match_return"):
                    self._new_match(event)
                self.phase = "in_match"
                return
            if event.kind == "match_active" and (self.review.active or self.mode == "replay"):
                self._new_match(event)
                return
            if event.kind == "match_active" and self.phase in {"unknown", "lobby", "starting"}:
                if self.match_id is None:
                    self.match_id = uuid.uuid4().hex
                self.phase = "in_match"
            elif event.kind == "lobby" and self.phase == "unknown":
                self.phase = "lobby"
            elif event.kind == "match_end" and self.phase in {"in_match", "starting"}:
                self.aggregate.close()
                self.phase = "ended"
                self.ended_observation = event.observed_at
                self.personal_seen = self.team_seen = False
                self.results_ready_at = None
                self.results_skip_ready_at = None
                self.results_skip_seen = False
                if self.mode not in {"fault", "paused"}:
                    self.reason = "本局结束；等待个人成绩及团队战绩发布"
                self.log("match_ended")
            elif self.phase == "ended" and event.kind == "results_personal":
                self.personal_seen = True
            elif self.phase == "ended" and event.kind == "results_team":
                first_team = not self.team_seen
                self.team_seen = True
                if first_team:
                    # Team evidence takes priority over an exit fallback from
                    # the same observation, regardless of detector rule order.
                    self.results_ready_at = now + self.cfg.results_hold_seconds
                    self.results_skip_ready_at = None
                    self.log("results_ready", reason="团队战绩已出现", ready_at=self.results_ready_at)
            elif (self.phase == "ended" and event.kind == "results_skip"
                  and (self.personal_seen or (event.reason == "模板证据：results_skip_challenge_end"
                       and self.ended_observation is not None and event.observed_at >= self.ended_observation + 4))
                  and not self.team_seen
                  and self.next_match_pending is None and not self.results_skip_seen):
                # This is a positive challenge-summary cue, not a timeout
                # guessing that the team results must have been skipped.
                self.results_skip_seen = True
                self.results_skip_ready_at = now + self.cfg.results_skip_delay_seconds
                self.results_ready_at = self.results_skip_ready_at
                if self.mode not in {"fault", "paused"}:
                    self.reason = "挑战结算已出现；等待设定时间后开始赛后回放"
                self.log("results_skip_wait", delay_seconds=self.cfg.results_skip_delay_seconds,
                         ready_at=self.results_ready_at)
            elif (self.phase == "ended" and event.kind == "results_exit"
                  and self.personal_seen and not self.team_seen
                  and self.results_skip_ready_at is None):
                self.results_ready_at = now
                self.log("results_ready", reason="已离开结算；未出现团队页时采用个人页")
            elif event.kind in {"death", "kill", "player_alive"} and self.phase == "in_match" and self.match_id:
                c = self.aggregate.add(self.match_id, self.cfg.source_name, event.kind,
                                       event.observed_at, event.confidence, event.count,
                                       environmental="death_environment" in (event.reason or ""))
                if c and self.mode == "auto" and self.buffer_reset is None:
                    self._enqueue(c)

    def _post_match_black_allowed(self, now=None):
        now = self.clock() if now is None else now
        return (self.phase == "ended" and not self.reliable
                and self.input_issue == "black_frame" and not self.black_grace_blocked
                and self.black_started_at is not None and self.last_black_at is not None
                and 0 <= now - self.black_started_at < self.POST_MATCH_BLACK_GRACE_SECONDS
                and 0 <= now - self.last_black_at <= self.cfg.input_timeout)

    def _new_match(self, event):
        if self.transition and self.transition.get("next_match_return"):
            return  # Additional opening evidence must not restart this return.
        manual = self.review.active
        resume = self.review.resume_mode if manual else "auto"
        was_replay = self.mode == "replay" or self.arming
        animate_return = (was_replay and self.mode == "replay" and self.overlay
                          and self.cfg.transitions_enabled and not self.arming)
        old_transition = self.transition
        old_operation = self.review.operation if manual else None
        self.invalidate("下一局开场，撤销上一轮队列")
        if animate_return:
            if manual:
                self.review.operation = None
                self.review.pending_entry = None
                self.review.stage = "returning"
                self.review.revision += 1
            if old_transition and old_transition.get("returning"):
                # A return already on screen keeps its original deadline.
                old_transition.update(generation=self.generation, next_match_return=True)
            elif (old_transition and old_transition.get("native") and old_transition["step"] == "native"
                  or old_operation and old_operation.get("native") and old_operation["step"] == "native"):
                # Cancelling a running Stinger restores live immediately. Keep
                # its output until its real end, never resume the replay video,
                # and follow with the short return. Its deadline is not renewed.
                self.transition = (old_transition if old_transition else {
                    "native": True, "token": old_operation["transition_token"], "step": "native",
                    "started": old_operation["started"], "returning": False})
                self.transition.update(generation=self.generation, next_match_return=True,
                                       resume_mode=resume, reset_buffer=resume == "auto")
                self.reason = "下一局已登场，正在收尾转场并返回游戏"
            else:
                if (old_transition and old_transition.get("native")
                        or old_operation and old_operation.get("native")):
                    # Preloaded but unstarted media has not changed the output.
                    # Release its showing lease before leaving a waiting page.
                    if self.overlay.scene_cancel() is False:
                        self.fail("下一局开场时无法释放已准备的原生转场")
                        return
                self._return_transition(resume_mode=resume, reset_buffer=resume == "auto", short=True)
        elif was_replay:
            self.restore_live("下一局开场优先切回", mode=resume)
        self.next_match_pending = None
        self.personal_seen = self.team_seen = False
        self.results_ready_at = None
        self.match_id = uuid.uuid4().hex
        self.phase = "starting"
        self.aggregate = _aggregator(self.cfg)
        # Keep memory bounded; archives remain on disk. Late jobs retain identity.
        self.clips = []
        self.log("match_start", observed_at=event.observed_at)
        if self.mode == "auto":
            self.request_buffer_reset()
        self.phase = "in_match"

    def capture_group(self):
        return self.match_id if self.match_id and self.phase in {"starting", "in_match", "ended"} else self.free_capture_id

    def request_manual_capture(self, at, recording_id=""):
        group = self.capture_group()
        c = Candidate(group, self.cfg.source_name, "manual", [at], 1.)
        start = at-SWITCH_CAPTURE_SECONDS
        previous = self._previous_manual_press
        if previous and previous[0] == self.source_epoch and start < previous[1] < at:
            start = previous[1]
        self._previous_manual_press = (self.source_epoch, at)
        self.log("switch_video_requested", match_id=group, observed_at=at, capture_id=c.id,
                 window_start=start, recording_id=recording_id, free_capture=group != self.match_id)
        if any(clip.match_id == group and clip.source_epoch == self.source_epoch
               and clip.kind in {"multikill", "kill", "death"} and clip.status == "saved" and clip.source_clip_ids
               and matches_capture_window(clip, start, at) and readable(clip.path)
               for clip in self.clips):
            return c.id
        if self.buffer_since is not None and self.buffer_reset is None and at > self.buffer_since:
            self.pending.append(SaveJob(c, at, source_epoch=self.source_epoch))
            self.pending.sort(key=lambda job: job.due)
        elif not recording_id:
            self.log("save_skipped", candidate_id=c.id, reason="手动记录时缓冲尚未就绪")
        return c.id

    def _enqueue(self, c):
        # Keep tracking the encounter even with death recording off. A late
        # trade notification can still promote this same candidate to a multikill.
        if c.kind == "death" and not self.cfg.record_death_clips:
            return
        if self.buffer_since is None or c.last - self.buffer_since < self.cfg.buffer_seconds:
            self.log("save_skipped", candidate_id=c.id, reason="缓冲未填满；跳过开局早期候选")
            return
        job = SaveJob(copy.deepcopy(c), c.last + self.cfg.post_roll, source_epoch=self.source_epoch)
        for i, previous in enumerate(self.pending):
            if previous.candidate.id == c.id:
                # Close notifications can share one save. Never keep pushing
                # the first capture beyond the buffer which holds its events.
                if (job.due - self.cfg.buffer_seconds + 1 <= previous.candidate.first
                        and job.due - previous.due <= 1):
                    self.pending[i] = job
                    return
                if previous.candidate.last == c.last:
                    return
        self.pending.append(job)
        self.pending.sort(key=lambda j: j.due)
        self.log("save_queued", candidate=asdict(c), due=job.due)

    def _save_tick(self, now):
        if self.inflight and not self.save_poisoned and now - self.inflight.requested_at > self.cfg.save_timeout:
            self.save_poisoned = True
            self.log("save_timeout", candidate_id=self.inflight.candidate.id)
            # Never clear and reuse the slot: a late completion has no request id.
            self.fail("保存完成通知超时；已停止自动，迟到文件只归原任务")
            return
        if self.mode != "auto" or not self.reliable or self.buffer_reset or self.inflight or not self.pending:
            return
        job = self.pending[0]
        if now < job.due:
            return
        self.pending.pop(0)
        required_event = job.candidate.last if job.candidate.kind == "multikill" else job.candidate.first
        group = self.capture_group() if job.candidate.kind == "manual" else self.match_id
        if (job.candidate.match_id != group or job.source_epoch != self.source_epoch
                or now - self.cfg.buffer_seconds + .5 > required_event):
            self.log("save_skipped", candidate_id=job.candidate.id, reason="排队过久或已跨局，最早事件超出缓冲")
            return
        if self.obs.request("GetCurrentProgramScene")["currentProgramSceneName"] != self.cfg.live_scene:
            self.takeover("保存前发现人工切场景")
            return
        if not self.obs.request("GetReplayBufferStatus")["outputActive"]:
            self.fail("回放缓冲已停止")
            return
        job.requested_at = self.clock()
        job.buffer_since = self.buffer_since
        self.inflight = job  # Install BEFORE request; saved can precede response.
        try:
            self.obs.request("SaveReplayBuffer")
            self.log("save_requested", candidate_id=job.candidate.id, requested_at=job.requested_at,
                     estimated_start=max(self.buffer_since, job.requested_at - self.cfg.buffer_seconds),
                     estimated_end=job.requested_at)
        except Exception:
            self.save_poisoned = True
            self.fail("保存请求失败或结果未知，需要重新连接")
            raise

    def saved(self, event):
        job = self.inflight
        if job is None or job.requested_at is None or event.received_at < job.requested_at:
            self.log("unowned_save_ignored", reason="无本工具待完成请求")
            return
        self.inflight = None
        c = job.candidate
        path = Path(event.data.get("savedReplayPath", "")).expanduser().resolve()
        if str(path) in self.journal.known_paths or not readable(path):
            self.log("save_rejected", candidate_id=c.id, reason="保存路径重复或文件不可读")
            self.fail("OBS 保存文件不可读或路径重复")
            return
        try:
            duration = self.duration(path)
        except Exception:
            duration = 0.
        start = max(job.buffer_since if job.buffer_since is not None else job.requested_at, job.requested_at - duration)
        margin = 0 if c.kind == "manual" else .5
        times = [at for at in c.times if start + margin <= at <= job.requested_at]
        complete = duration > 0 and bool(times) and c.last <= job.requested_at
        if c.kind == "kill":
            complete = complete and c.first >= start + margin
        status = "saved" if complete and not job.cancelled and not self.save_poisoned else "not_playable"
        clip = Clip(uuid.uuid4().hex, c.id, c.match_id, c.source, c.kind, len(times), times, c.confidence,
                    job.requested_at, event.received_at, start, job.requested_at, str(path), duration,
                    status=status, reason="" if status == "saved" else "时间覆盖不足、已撤销或保存状态有歧义",
                    source_epoch=job.source_epoch, encounter_times=list(c.times),
                    death_times=[at for at in c.death_times if start <= at <= job.requested_at],
                    review_priority=c.review_priority)
        if status == "saved":
            try:
                clip.path = str(organize_saved_media(self.cfg, path, clip.match_id, clip.id))
            except (OSError, ValueError, StorageError) as exc:
                self.log("media_organization_failed", clip_id=clip.id, path=str(path), reason=str(exc))
        self.clips.append(clip)
        self.journal.clip(clip)
        if self.on_clip_saved is not None and clip.status == "saved":
            try:
                self.on_clip_saved(clip)
            except Exception as exc:
                self.log("archive_registration_failed", clip_id=clip.id, reason=str(exc))
        self.log("save_completed", clip=asdict(clip), latency=event.received_at - job.requested_at)

    def tick(self):
        now = self.clock()
        if (self.next_match_pending is not None
                and now - self.next_match_pending.observed_at >= self.cfg.intro_wait_seconds):
            pending = self.next_match_pending
            self.log("intro_fallback", reason="开场确认超时，提前恢复实时画面")
            self._new_match(pending)
        if self.mode in {"auto", "replay"}:
            if now - self.last_good > self.cfg.input_timeout and not self._post_match_black_allowed(now):
                detail = self.input_reason or "未及时收到有效画面"
                if (self.black_started_at is not None
                        and now - self.black_started_at >= self.POST_MATCH_BLACK_GRACE_SECONDS):
                    detail = "赛后黑画面持续超过等待上限"
                self.fail("实时识别输入失去可靠性：" + detail)
                return
            self.guard.write()
            ack = self.guard.ack()
            if not ack and not self.arming:
                self.fail("OBS 独立回退心跳未响应")
                return
            if ack and ack.get("state") in {"recovered", "takeover", "rejected"} and (self.mode == "replay" or self.arming):
                self.takeover("OBS 回退脚本已恢复或让出控制")
                return
        if self.mode == "auto":
            self._buffer_tick(now)
        self._save_tick(now)
        if self.transition:
            self._transition_tick(now)
            return
        if self.review.active:
            self.review.tick(now)
            return
        if self.arming:
            ack = self.guard.ack()
            if ack and ack.get("state") == "armed":
                self.arming = False
                self._begin_round()
            elif now - self.arm_started > 1.5:
                self.fail("独立回退脚本未确认接管")
            return
        results_ready = (not self.cfg.results_required or
                         self.results_ready_at is not None and now >= self.results_ready_at)
        if (self.mode == "auto" and self.phase == "ended" and self.reliable and results_ready
                and self.recording_ready and self.highlights_ready
                and self.next_match_pending is None and not self.pending and not self.inflight
                and not self.playback_attempted):
            self.playback_attempted = True
            self.playlist = (list(self.prepared_playlist) if self.prepared_playlist is not None else
                             select_clips(self.clips, self.match_id, self.cfg.max_clips, self.cfg.max_playback_seconds,
                                          max_clip_seconds=self.cfg.max_clip_seconds,
                                          play_death_fillers=self.cfg.play_death_fillers))
            self.prepared_playlist = None
            self.selected_pool = list(self.playlist)
            self.log("playlist_selected", clip_ids=[clip.selection_parent_id or clip.superseded_by or clip.id
                                                     for clip in self.playlist],
                     ranges=[{"clip_id": clip.selection_parent_id or clip.superseded_by or clip.id,
                              "start": clip.estimated_start, "end": clip.estimated_end} for clip in self.playlist],
                     max_clips=self.cfg.max_clips, max_playback_seconds=self.cfg.max_playback_seconds,
                     max_clip_seconds=self.cfg.max_clip_seconds, play_death_fillers=self.cfg.play_death_fillers)
            self.play_cycle = 1
            if self.playlist:
                self._arm_round()
        if self.mode == "replay" and self.playing:
            limit = self.cfg.playback_limit
            if now - self.play_round_started >= limit or now - self.play_started > self.playing.duration + 3:
                self.fail("媒体播放超时，恢复实时游戏")
                return
            if now - self.last_media_poll > .5:
                self.last_media_poll = now
                state = self.obs.request("GetMediaInputStatus", {"inputName": self.cfg.media_input})
                if state["mediaState"] == "OBS_MEDIA_STATE_PLAYING":
                    self.play_confirmed = True
                    if state.get("mediaCursor") is not None:
                        self.preview_cursor = (state["mediaCursor"], self.clock())
                elif state["mediaState"] in {"OBS_MEDIA_STATE_ERROR", "OBS_MEDIA_STATE_PAUSED", "OBS_MEDIA_STATE_STOPPED"} and now - self.play_started > 1:
                    self.fail("媒体源播放异常")

    def _arm_round(self):
        if self.obs.request("GetCurrentProgramScene")["currentProgramSceneName"] != self.cfg.live_scene:
            self.takeover("回放前发现人工切场景")
            return
        self.audio = []
        # Include replay input's old mute/volume so every temporary change is reversible.
        for name in dict.fromkeys([*self.cfg.live_audio_inputs, self.cfg.media_input]):
            self.audio.append({"name": name,
                               "volume": self.obs.request("GetInputVolume", {"inputName": name})["inputVolumeMul"],
                               "mute": self.obs.request("GetInputMute", {"inputName": name})["inputMuted"]})
        self.generation += 1
        self.guard.arm(self.generation, self.audio)
        self.arming, self.arm_started = True, self.clock()

    def _begin_round(self):
        if not self.reliable or self.phase != "ended":
            self.restore_live("输入未知或游戏阶段改变，取消本轮回放", mode="auto")
            return
        # Re-check after asynchronous guard handshake; never reclaim a user's scene.
        if self.obs.request("GetCurrentProgramScene")["currentProgramSceneName"] != self.cfg.live_scene:
            self.takeover("回退确认期间用户切场景")
            return
        self.mode, self.play_round_started = "replay", self.clock()
        for audio in self.audio:
            name = audio["name"]
            if name == self.cfg.media_input:
                self.obs.request("SetInputMute", {"inputName": name, "inputMuted": False})
                self.obs.request("SetInputVolume", {"inputName": name, "inputVolumeMul": 1.0})
            else:
                self.obs.request("SetInputVolume", {"inputName": name, "inputVolumeMul": audio["volume"] * self.cfg.duck_multiplier})
        self._play_next()

    def _switch(self, scene):
        self.expected_scene = (scene, self.clock())
        self.obs.request("SetCurrentProgramScene", {"sceneName": scene})
        self.current_scene = scene

    @property
    def native_scene_available(self):
        return bool(self.cfg.transitions_enabled and self.overlay
                    and getattr(self.overlay, "scene_available", False))

    def _play_next(self):
        if self.phase != "ended" or not (self.reliable or self._post_match_black_allowed()):
            self.restore_live("输入未知或游戏阶段改变，取消后续回放", mode="auto")
            return
        if not self.playlist:
            if self.cfg.loop_replays and self.selected_pool:
                self.playlist = list(self.selected_pool)
                self.play_cycle += 1
                self.log("playlist_loop", cycle=self.play_cycle)
            else:
                if self.overlay and self.cfg.transitions_enabled:
                    self._return_transition(reason="本局精选已播放完毕，已返回实时画面", reset_buffer=False)
                else:
                    self.restore_live("本局精选已播放完毕", mode="auto")
                return
        self.playing = self.playlist.pop(0)
        self.preview_cursor = None
        if not readable(self.playing.path):
            self.fail("待播放文件已丢失")
            return
        self.play_confirmed = False
        self.play_generation = self.generation
        if self.overlay and self.cfg.transitions_enabled:
            if hasattr(self.overlay, "set_clip_context"):
                self.overlay.set_clip_context(self.playing, summary_from_events(self.playing, self.events))
            if self.native_scene_available and self.current_scene != self.cfg.replay_scene:
                self._prepare_native_entry()
                return
            self.guard.update_state("transition")
            token = self.overlay.begin("intro" if self.current_scene != self.cfg.replay_scene else "next")
            self.transition = {"token": token, "step": "cover", "started": self.clock(),
                               "generation": self.generation, "returning": False}
            return
        self._load_clip()

    def show_replay_badge(self):
        if not self.badge or not self.cfg.replay_badge_enabled:
            return
        if self.overlay and (self.transition or self.review.active):
            theme = self.overlay.theme_id
        else:
            theme = choose_theme(self.cfg.transition_color_mode,
                                 self.cfg.transition_color_theme, self._badge_theme)
        self._badge_theme = theme
        self.badge.set_theme(theme)
        self.badge.show()

    def _load_clip(self, *, switch_scene=True, media_token=None):
        self.show_replay_badge()
        self.play_started = self.clock()
        self.obs.request("TriggerMediaInputAction", {"inputName": self.cfg.media_input, "mediaAction": "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_STOP"})
        settings = {
            "is_local_file": True, "local_file": self.playing.path, "splatreplay_loaded_path": self.playing.path, "looping": False,
            "restart_on_activate": False, "close_when_inactive": False, "clear_on_media_end": False,
            "speed_percent": 100}
        if media_token is not None:
            settings["splatreplay_scene_token"] = media_token
        self.obs.request("SetInputSettings", {"inputName": self.cfg.media_input,
                         "inputSettings": settings, "overlay": True})
        if switch_scene and self.current_scene != self.cfg.replay_scene:
            self._switch(self.cfg.replay_scene)
        self.obs.request("TriggerMediaInputAction", {"inputName": self.cfg.media_input, "mediaAction": "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_RESTART"})
        self.reason = "正在回放；持续识别原始游戏源"
        self.log("play_started", clip_id=self.playing.id, generation=self.generation, cycle=self.play_cycle)

    def _return_transition(self, reason="下一局地图或队伍登场，已恢复实时画面",
                           resume_mode="auto", reset_buffer=True, *, short=False):
        self.review.stop_waiting_track()
        if self.native_scene_available and self.current_scene == self.cfg.replay_scene:
            self.guard.update_state("scene_loading")
            token = self.overlay.scene_prepare("return", self.cfg.live_scene, self.guard, short=short)
            self.transition = {"native": True, "token": token, "step": "prepared", "started": self.clock(),
                               "generation": self.generation, "returning": True,
                               "next_match_return": short,
                               "reason": reason, "resume_mode": resume_mode, "reset_buffer": reset_buffer}
            self.playing = None
            return
        self.guard.update_state("returning")
        token = self.overlay.begin("return")
        self.transition = {"token": token, "step": "cover", "started": self.clock(),
                           "generation": self.generation, "returning": True,
                           "next_match_return": short,
                           "reason": reason, "resume_mode": resume_mode, "reset_buffer": reset_buffer}
        self.playing = None

    def _prepare_native_entry(self):
        """Prove the decoder, then hold its first frame until the Stinger cut."""
        self.guard.update_state("scene_loading")
        self.obs.request("SetInputMute", {"inputName": self.cfg.media_input, "inputMuted": True})
        token = self.overlay.scene_prepare("intro", self.cfg.replay_scene, self.guard)
        media_token = uuid.uuid4().hex
        self.transition = {"native": True, "token": token, "step": "prepare_media", "started": self.clock(),
                           "generation": self.generation, "returning": False, "media_token": media_token,
                           "last_cursor": None, "advances": 0, "seek_cursor": None, "seek_stable": 0}
        self.reason = "正在准备回放画面；就绪后播放 OBS 墨汁转场"

    def _native_media_state(self, transition):
        settings = self.obs.request("GetInputSettings", {"inputName": self.cfg.media_input})["inputSettings"]
        if (not self.playing or settings.get("local_file") != self.playing.path
                or settings.get("splatreplay_scene_token") != transition["media_token"]
                or settings.get("speed_percent") != 100 or settings.get("looping") is not False):
            raise ValueError("预加载回放媒体已被更改")
        state = self.obs.request("GetMediaInputStatus", {"inputName": self.cfg.media_input})
        if state.get("mediaState") == "OBS_MEDIA_STATE_ERROR":
            raise ValueError("OBS 无法加载回放媒体")
        cursor, duration = state.get("mediaCursor"), state.get("mediaDuration")
        valid = (type(cursor) in (int, float) and math.isfinite(cursor) and cursor >= 0
                 and type(duration) in (int, float) and math.isfinite(duration)
                 and abs(duration-self.playing.duration*1000) <= 1000)
        return state.get("mediaState"), float(cursor) if valid else None

    def _start_native_scene(self, transition):
        state = "returning" if transition["returning"] else "transition"
        target = self.cfg.live_scene if transition["returning"] else self.cfg.replay_scene
        self.guard.update_state(state)
        self.expected_scene = (target, self.clock())
        if not transition["returning"]:
            # The decoder stays paused through Stinger playback. Resume only
            # once the completed transition exposes its prepared first frame.
            self.obs.request("SetInputMute", {"inputName": self.cfg.media_input, "inputMuted": False})
        self.overlay.scene_start(transition["token"], self.guard)
        transition.update(step="native", started=self.clock())
        self.reason = "OBS 原生墨汁转场中，正在返回游戏" if transition["returning"] else "OBS 原生墨汁转场中，正在进入回放"

    def _native_transition_tick(self, now):
        transition = self.transition
        token = transition["token"]
        if transition["step"] == "prepare_media":
            if self.overlay.scene_prepared(token):
                # OBS ignores RESTART on a hidden ffmpeg source while still
                # reporting PLAYING. Lua's ready ACK holds its showing count
                # until completion/cancellation, without displaying the source.
                self._load_clip(switch_scene=False, media_token=transition["media_token"])
                transition["step"] = "load"
            return
        if transition["step"] == "prepared":
            if self.overlay.scene_prepared(token):
                self._start_native_scene(transition)
            return
        if transition["step"] == "native":
            if not self.overlay.scene_finished(token):
                return
            target = self.cfg.live_scene if transition["returning"] else self.cfg.replay_scene
            if self.obs.request("GetCurrentProgramScene")["currentProgramSceneName"] != target:
                raise ValueError("OBS 原生转场结束后场景未匹配")
            self.current_scene = target
            if transition.get("next_match_return") and not transition["returning"]:
                # The obsolete entry was already playing when a match opened.
                # Its decoder remains paused; the next audience action is the
                # short native return, not a frame of resumed replay playback.
                self._return_transition(resume_mode=transition["resume_mode"],
                                        reset_buffer=transition["reset_buffer"], short=True)
                return
            if transition["returning"]:
                self.transition = None
                self.restore_live(transition["reason"], mode=transition["resume_mode"])
                if transition["reset_buffer"]:
                    self.request_buffer_reset()
                return
            status, cursor = self._native_media_state(transition)
            if status != "OBS_MEDIA_STATE_PAUSED" or cursor is None:
                raise ValueError("OBS 原生转场期间回放起点被更改")
            self.obs.request("TriggerMediaInputAction", {"inputName": self.cfg.media_input,
                             "mediaAction": "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_PLAY"})
            transition.update(step="resume", last_cursor=cursor)
            return
        if transition["step"] == "resume":
            status, cursor = self._native_media_state(transition)
            if status != "OBS_MEDIA_STATE_PLAYING" or cursor is None or cursor <= transition["last_cursor"]:
                return
            self.play_started = now-cursor/1000
            self.play_confirmed = True
            self.guard.update_state("playing")
            self.transition = None
            self.reason = "正在回放；持续识别原始游戏源"
            return
        status, cursor = self._native_media_state(transition)
        if cursor is None:
            return
        if transition["step"] == "load" and status == "OBS_MEDIA_STATE_PLAYING":
            last = transition["last_cursor"]
            if last is None and cursor > 800:
                raise ValueError("新回放的起始位置未确认")
            if last is not None and cursor > last:
                transition["advances"] += 1
            transition["last_cursor"] = cursor
            if transition["advances"] >= 2:
                self.obs.request("TriggerMediaInputAction", {"inputName": self.cfg.media_input,
                                 "mediaAction": "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_PAUSE"})
                transition["step"] = "pause"
        elif transition["step"] == "pause" and status == "OBS_MEDIA_STATE_PAUSED":
            self.obs.request("SetMediaInputCursor", {"inputName": self.cfg.media_input, "mediaCursor": 0})
            transition["step"] = "seek"
        elif transition["step"] == "seek" and status == "OBS_MEDIA_STATE_PAUSED":
            transition["seek_stable"] = transition["seek_stable"]+1 if transition["seek_cursor"] == cursor else 1
            transition["seek_cursor"] = cursor
            if cursor <= 180 and transition["seek_stable"] >= 2 and self.overlay.scene_prepared(token):
                self._start_native_scene(transition)

    def _transition_tick(self, now):
        transition = self.transition
        overlay_error = getattr(self.overlay, "error", "")
        if overlay_error:
            self.log("transition_failed", reason=overlay_error,
                     animation=getattr(self.overlay, "diagnostic", {}))
            self.fail("墨汁转场失败：" + overlay_error)
            return
        if transition["generation"] != self.generation:
            self.restore_live("转场已被新任务撤销", mode="auto")
            return
        limit = self.cfg.replay_session_seconds if self.review.active else self.cfg.playback_limit
        if now - transition["started"] >= 2.8 or now - self.play_round_started >= limit:
            self.log("transition_failed", reason="转场或本轮回放超时",
                     animation=getattr(self.overlay, "diagnostic", {}))
            self.fail("墨汁转场或本轮回放超时，恢复实时画面")
            return
        if transition.get("native"):
            try:
                self._native_transition_tick(now)
            except Exception as exc:
                self.log("transition_failed", reason=str(exc))
                self.fail("OBS 原生转场已停止：" + str(exc))
            return
        token = transition["token"]
        if transition["step"] == "cover" and self.overlay.covered(token):
            if transition["returning"]:
                ack = self.guard.ack()
                if not ack or ack.get("playback_state") != "returning":
                    return
                self._switch(self.cfg.live_scene)
                self.obs.request("TriggerMediaInputAction", {"inputName": self.cfg.media_input,
                                 "mediaAction": "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_STOP"})
                for audio in self.audio:
                    self.obs.request("SetInputVolume", {"inputName": audio["name"], "inputVolumeMul": audio["volume"]})
                    self.obs.request("SetInputMute", {"inputName": audio["name"], "inputMuted": audio["mute"]})
                if self.overlay.reveal(token) is False:
                    self.log("transition_failed", reason="返场揭幕未确认",
                             animation=getattr(self.overlay, "diagnostic", {}))
                    self.fail("墨汁揭幕未确认：" + (getattr(self.overlay, "error", "") or "动画已失效"))
                    return
                transition["step"] = "reveal"
            else:
                self._load_clip()
                transition["step"] = "media"
        elif transition["step"] == "media":
            state = self.obs.request("GetMediaInputStatus", {"inputName": self.cfg.media_input})
            settings = self.obs.request("GetInputSettings", {"inputName": self.cfg.media_input})["inputSettings"]
            if (state["mediaState"] == "OBS_MEDIA_STATE_PLAYING" and state.get("mediaCursor", 0) > 0
                    and settings.get("local_file") == self.playing.path):
                self.play_confirmed = True
                self.guard.update_state("playing")
                if self.overlay.reveal(token) is False:
                    self.log("transition_failed", reason="换片揭幕未确认",
                             animation=getattr(self.overlay, "diagnostic", {}))
                    self.fail("墨汁揭幕未确认：" + (getattr(self.overlay, "error", "") or "动画已失效"))
                    return
                transition["step"] = "reveal"
        elif transition["step"] == "reveal" and self.overlay.finished(token):
            self.overlay.cancel()
            self.transition = None
            if transition["returning"]:
                self.restore_live(transition["reason"], mode=transition["resume_mode"])
                if transition["reset_buffer"]:
                    self.request_buffer_reset()

    def media_ended(self, event):
        if self.review.active:
            return  # Manual transport polls current identity and actual end state.
        c = self.playing
        if (self.transition or self.mode != "replay" or not c or event.data.get("inputName") != self.cfg.media_input
                or self.play_generation != self.generation or event.received_at < self.play_started
                or not self.play_confirmed or self.clock() - self.play_started < max(.2, c.duration - .75)):
            return
        settings = self.obs.request("GetInputSettings", {"inputName": self.cfg.media_input})["inputSettings"]
        state = self.obs.request("GetMediaInputStatus", {"inputName": self.cfg.media_input})
        if settings.get("local_file") != c.path or state["mediaState"] != "OBS_MEDIA_STATE_ENDED":
            return
        c.played = True
        self.journal.clip(c)
        self.log("play_finished", clip_id=c.id, generation=self.generation)
        self._play_next()

    def scene_changed(self, event):
        scene = event.data.get("sceneName")
        self.current_scene = scene
        expected = self.expected_scene
        if expected and scene == expected[0] and event.received_at >= expected[1] and event.received_at - expected[1] < 3:
            self.expected_scene = None
            return
        if self.mode in {"auto", "replay"} or self.arming:
            self.takeover("用户手动切换场景，暂停自动接管")

    def on_event(self, event):
        if event.name == "ReplayBufferStateChanged":
            if self.buffer_reset and self.mode == "auto" and event.received_at >= self.reset_started:
                state = event.data.get("outputState")
                self.log("buffer_state_event", state=state, output_active=event.data.get("outputActive"),
                         phase=self.buffer_reset, received_at=event.received_at)
                if (self.buffer_reset == "starting" and event.received_at >= self.buffer_phase_started
                        and state == "OBS_WEBSOCKET_OUTPUT_STARTING"):
                    self.buffer_start_in_progress = True
        elif event.name == "ReplayBufferSaved":
            self.saved(event)
        elif event.name == "CurrentProgramSceneChanged":
            self.scene_changed(event)
        elif event.name == "MediaInputPlaybackEnded":
            self.media_ended(event)
        elif event.name == "MediaInputPlaybackStarted" and self.playing and event.data.get("inputName") == self.cfg.media_input and event.received_at >= self.play_started:
            self.play_confirmed = True
        elif event.name == "StreamStateChanged" and event.data.get("outputActive") and not self.cfg.allow_streaming:
            self.takeover("OBS 开始直播，默认转为人工接管")

    def restore_live(self, reason, mode="paused", force=False):
        owned = self.mode == "replay" or self.arming or bool(self.audio)
        errors = []
        if self.review.active:
            try:
                self.review.stop_waiting_track()
            except Exception as exc:
                errors.append(type(exc).__name__)
            self.review.reset()
        self.generation += 1
        self.play_generation = -1
        self.playlist.clear()
        self.prepared_playlist = None
        self.playing, self.arming = None, False
        self.mode, self.reason = mode, reason
        self.buffer_reset = None
        self.buffer_since = None
        self.buffer_start_in_progress = False
        self.transition = None
        self.selected_pool.clear()
        if self.hold_frame and (self.hold_frame.prepared or self.hold_frame.needs_cleanup):
            try:
                if self.hold_frame.hide() is False:
                    errors.append("hold_frame_cleanup_unconfirmed")
            except Exception as exc:
                errors.append(type(exc).__name__)
        if self.badge and (self.badge.prepared or getattr(self.badge, "needs_cleanup", False)):
            try:
                if self.badge.hide() is False:
                    self.log("badge_cleanup_unconfirmed")
            except Exception as exc:
                self.log("badge_cleanup_failed", error=type(exc).__name__)
        if self.overlay:
            try:
                if self.overlay.cancel() is False:
                    errors.append("overlay_cleanup_unconfirmed")
            except Exception as exc:
                errors.append(type(exc).__name__)
        try:
            scene = self.obs.request("GetCurrentProgramScene")["currentProgramSceneName"]
            if (owned and scene == self.cfg.replay_scene) or force:
                self._switch(self.cfg.live_scene)
            if owned:
                self.obs.request("TriggerMediaInputAction", {"inputName": self.cfg.media_input, "mediaAction": "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_STOP"})
        except Exception as exc:
            errors.append(type(exc).__name__)
        if owned and not errors:
            try:
                from .replay_media import release_replay_reference
                release_replay_reference(self.obs, self.cfg)
            except Exception as exc:
                # Audio/scene recovery takes precedence over retiring an idle file reference.
                self.log("replay_reference_cleanup_deferred", error=type(exc).__name__)
        for audio in self.audio:
            try:
                self.obs.request("SetInputVolume", {"inputName": audio["name"], "inputVolumeMul": audio["volume"]})
                self.obs.request("SetInputMute", {"inputName": audio["name"], "inputMuted": audio["mute"]})
            except Exception as exc:
                errors.append(type(exc).__name__)
        if not errors:
            self.audio = []
            self.guard.disarm()
        else:
            # Leave recovery payload armed for OBS. Do not erase it on shutdown.
            self.mode = "fault"
            self.reason = reason + "；恢复未确认，交由 OBS 回退脚本"
        self.log("restore", reason=self.reason)

    def takeover(self, reason):
        self.invalidate(reason)
        self.restore_live(reason, mode="paused")

    def fail(self, reason):
        self.invalidate(reason)
        self.restore_live(reason, mode="fault")

    def reset_input(self, reason):
        self.takeover(reason)
        self.next_match_pending = None
        self.phase, self.match_id = "unknown", None
        self.source_epoch = uuid.uuid4().hex
        self.buffer_since = None
        self.aggregate = _aggregator(self.cfg)

    def cast_preview(self):
        """Publish the actual cast file (including trimmed auto highlights) and OBS clock."""
        review = self.review
        if review.active:
            if not review.clip or review.stage not in {"playing", "paused", "transport"}:
                return None
            clip, stage, speed = review.clip, review.stage, review.speed
            position, at = review.position_ms, review.position_at
        elif self.mode == "replay" and self.playing and not self.transition and self.preview_cursor:
            clip, stage, speed = self.playing, "playing", 1.
            position, at = self.preview_cursor
        else:
            return None
        return {"clip_id": clip.id, "path": clip.path, "stage": stage, "speed": speed,
                "position_ms": position, "position_at": at, "seek_serial": review.seek_serial}

    def snapshot(self):
        reason = self.reason
        if self.mode in {"auto", "replay"} and self._post_match_black_allowed():
            reason = ("正在回放；赛后画面暂时变黑，继续检查实时输入"
                      if self.mode == "replay" else "自动运行；赛后画面暂时变黑，等待画面恢复")
        return {"mode": self.mode, "phase": self.phase, "reason": reason, "match_id": self.match_id,
                "events": list(self.events), "clips": [asdict(c) for c in self.clips],
                "pending_saves": len(self.pending), "save_inflight": self.inflight is not None,
                "generation": self.generation, "buffer_ready": self.buffer_since is not None,
                "native_transition": bool(self.transition and self.transition.get("native")
                                          and self.transition.get("step") == "native"
                                          or self.review.operation and self.review.operation.get("native")
                                          and self.review.operation.get("step") == "native"),
                "review": self.review.snapshot()}
