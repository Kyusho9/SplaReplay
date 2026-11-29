"""Live-only orchestration. Offline analysis has a separate entry point."""
from __future__ import annotations

import copy
import math
import queue
import threading
import time
import uuid
from pathlib import Path

import cv2

from .file_locks import lock_file, obs_port_lock_path, open_lock, unlock_file

from .process_metrics import peak_rss_bytes
from .platform_labels import TRASH
from .clips import Journal
from .archive_worker import ArchiveWorker
from .auto_favorites import retry_pending_favorites, save_match_favorites
from .storage import ArchiveStore, StorageError, read_archive_index, prepare_recording_directory
from .controller import Controller
from .guard import Guard
from .match_recording import MatchRecorder
from .replay_library import load_library
from .obs import OBSClient, OBSError, inspect_obs, screenshot
from .transitions import TransitionError, TransitionOverlay
from .replay_badge import BadgeError, ReplayBadge
from .replay_hold_frame import ReplayHoldFrame, HoldFrameError
from .highlights import HighlightProcessor
from .output_monitor import OutputMonitor
from .vision import Observation, open_adapter, crop, draw_debug
from .switch_capture import CaptureNotifications, save_photo, finish_manual_video
from .audio_sources import live_audio_error
from .battle_profile import SamplingClock
from .battle_reading import ResultWeaponReader
from .battle_scores import LiveScoreRecorder
from .battle_wipes import WipeTracker, hud_strip


class Runtime:
    def __init__(self, cfg, password=None, on_update=None, *, storage_ui_ack=False, export_clip_ids=()):
        cfg.validate()
        self.cfg, self.on_update = cfg, on_update
        self.client = OBSClient(cfg.obs_host, cfg.obs_port, password)
        self.adapter = open_adapter(cfg.path(cfg.calibration_path))
        self.battle_samples = None
        self._weapon_reader = ResultWeaponReader(self._queue_roster if not cfg.battle_sample_debug else None)
        self._last_player_weapon = None
        self._analysis_worker = ArchiveWorker()
        self.sampling = SamplingClock(cfg.effective_sampling_mode, cfg.sample_fps)
        self.wipe_tracker = WipeTracker()
        self.wipe_match = None
        self.switch_capture = CaptureNotifications()
        self._capture_context = None
        self._capture_recording_id = None
        self._manual_jobs = []
        self.adapter.profile["max_frame_gap"] = max(float(self.adapter.profile.get("max_frame_gap", 1.0)), 2 / self.sampling.rate.live)
        self.journal = Journal(cfg.path(cfg.data_dir))
        self._live_scores = LiveScoreRecorder(self.journal.directory)
        self.archive = ArchiveStore(cfg.path(cfg.data_dir))
        self._archive_worker = ArchiveWorker()
        self._archive_registrations = []
        self._favorite_candidates = {}
        self._favorite_jobs = []
        self._archive_future = None
        self._archive_cleanup_needed = False
        self._redundant_deferred = False
        self._last_redundant_protection = None
        self._selection_deferred = False
        self._last_selection_protection = None
        self._archive_cancel = threading.Event()
        self._storage_lock = threading.Lock()
        self._full_record_preference = None
        self._storage_ui_ack = storage_ui_ack
        self._storage_token = None
        self._storage_ack = False
        self._storage_deleting = False
        self._preview_clip_id = None
        self._private_preview_clip_id = None
        self._export_clip_ids = set(export_clip_ids)
        self._trash_clip_ids = set()
        self._trash_paths = set()
        self.storage_status = "自动缓存按设置保留；收藏单独保存"
        self.close_report = {"recovery_confirmed": False, "closed": False, "message": "尚未关闭连接"}
        self.guard = Guard(cfg)
        self.overlay = TransitionOverlay(cfg, self.client) if cfg.transitions_enabled else None
        self.badge = ReplayBadge(cfg, self.client)
        self.hold_frame = ReplayHoldFrame(cfg, self.client)
        self.highlight_processor = HighlightProcessor(cfg, self.journal, self._archive_saved)
        self.controller = Controller(cfg, self.client, self.guard, self.journal,
                                     overlay=self.overlay, badge=self.badge, hold_frame=self.hold_frame,
                                     on_clip_saved=self._archive_saved, highlight_processor=self.highlight_processor)
        self.match_recorder = MatchRecorder(cfg, lambda: self.client, self.journal, self._archive_saved)
        self.output_monitor = OutputMonitor(cfg.obs_host, cfg.obs_port, password)
        self._monitor_enabled = False
        self._auto_pending_deadline = None
        self._auto_pending_epoch = None
        self._auto_buffer_pending_epoch = None
        self._startup_auto_pending = False
        self.auto_start_error = ""
        self._overlay_prepared = False
        self._component_client = None
        self._review_pending = None
        self._commands: queue.Queue[tuple[str, dict]] = queue.Queue(maxsize=64)
        self._command_ready = threading.Event()
        self._running = False
        self._closed = False
        self._lock_file = None
        self.inventory: dict = {}
        self.frame = None
        self.raw_frame = None
        self.scores = {}
        self.input_reason = "识别未校准"
        self.capture_ms = 0.
        self._last_stats = 0.
        self._media_clock = None
        self._source_settings = None
        self._snapshot = {"connected": False, **self.controller.snapshot(), "scores": {}, "frame": None,
                          "battle_sample_debug": False,
                          "auto_start_error": "", "auto_start_pending": False, "auto_buffer_preparing": False,
                          "animation_backend": self.animation_backend}

    def connect(self, *, inspect_only=False):
        # One project instance must own the completion-notification slot/heartbeat.
        lock_path = obs_port_lock_path(self.cfg.obs_port)
        self._lock_file = open_lock(lock_path)
        try:
            lock_file(self._lock_file, blocking=False)
        except BlockingIOError:
            self._lock_file.close()
            self._lock_file = None
            raise RuntimeError("已有一个 SplaReplay 实例连接此端口；请先停止它") from None
        try:
            self.client.connect()
            self.inventory = inspect_obs(self.client)
            if self.cfg.battle_sample_debug and not inspect_only:
                from .battle_samples import BattleSamples
                self.battle_samples = BattleSamples(self.cfg.path(self.cfg.data_dir), rate=self.sampling.rate,
                                                   on_complete=self._queue_battle_analysis)
                self.journal.event("battle_sample_debug_started", at=time.monotonic(), detail="调试模式已开启")
                for marker in sorted(self.battle_samples.root.parent.glob("*/*/.analysis-ready"))[-6:]:
                    if not (marker.parent / "encounters.json").exists():
                        self._queue_battle_analysis(marker.parent)
            directory = self.inventory.get("record_directory")
            if directory:
                self.cfg._observed_replay_dir = Path(directory).expanduser().resolve()
            self.controller.current_scene = self.inventory["current_scene"]
            self.journal.event("obs_inspection", at=time.monotonic(), inventory=self.inventory)
            self._emit()
            return self.inventory
        except Exception:
            self.close()
            raise

    def _queue_roster(self, scope, frames):
        # Keep only the text identities from the settled scoreboard in the journal.
        def recognize():
            from .battle_reading import ScoreboardWeapons, roster_from_tables
            try:
                rows = roster_from_tables(frames, ScoreboardWeapons())
            finally:
                frames.clear()
            if rows:
                for row in rows:
                    row.pop("evidence", None)
                self.journal.event("equipment_roster", match_id=scope[0], source_epoch=scope[1], players=rows)
        job = self._analysis_worker.submit(recognize)
        def finished(future):
            if error := future.exception():
                self.journal.event("battle_analysis_failed", match_id=scope[0], reason=str(error)[:300])
        job.add_done_callback(finished)

    def _queue_battle_analysis(self, directory):
        from .battle_analysis import publish_sampled_match
        (directory / ".analysis-ready").touch()
        job = self._analysis_worker.submit(publish_sampled_match, directory, self.cfg.multikill_window)
        def report_failure(future):
            error = future.exception()
            if error:
                self.journal.event("battle_analysis_failed", match_id=directory.name, reason=str(error)[:300])
        job.add_done_callback(report_failure)

    def _auto_preflight(self, check_guard=True, *, review=False):
        cfg = self.cfg
        if (cfg.transitions_enabled or review) and cfg.recognition_fps < 5:
            raise ValueError("墨汁转场需要每秒至少检查 5 次；请把采样频率设为 5 或更高，或关闭转场动画")
        if not self.adapter.ready:
            raise ValueError("识别未校准：必须有死亡、局末和下一局准备模板")
        kinds_calibrated = {rule["kind"] for rule in self.adapter.rules}
        required = ({"results_personal", "results_team", "results_exit"} if cfg.results_required else set())
        if cfg.wait_for_intro:
            required.add("match_intro")
        if required - kinds_calibrated:
            raise ValueError("当前校准缺少结算或地图登场证据，请更新校准文件")
        if not self.controller.reliable:
            raise ValueError("请先点“只识别画面”，确认已收到实时游戏画面")
        if self.inventory.get("missing_requests"):
            raise ValueError("OBS 缺少必需请求：" + ", ".join(self.inventory["missing_requests"]))
        if not cfg.source_name or not cfg.live_scene or not cfg.replay_scene or not cfg.media_input:
            raise ValueError("请先完成源和场景映射")
        if cfg.live_scene == cfg.replay_scene or cfg.source_name == cfg.media_input:
            raise ValueError("实时与回放场景、原始与回放媒体源必须分别独立")
        for name in (cfg.live_scene, cfg.replay_scene):
            if name not in self.inventory["scenes"]:
                raise ValueError("指定场景不存在：" + name)
        kinds = {x["inputName"]: x["inputKind"] for x in self.inventory["inputs"]}
        if cfg.source_name not in kinds or kinds.get(cfg.media_input) != "ffmpeg_source":
            raise ValueError("请选择原始游戏输入和独立的 OBS 媒体源（ffmpeg_source）")
        audio_error = live_audio_error(cfg.live_audio_inputs, cfg.media_input, self.inventory["inputs"])
        if audio_error:
            raise ValueError(audio_error)
        available = set(self.inventory.get("version", {}).get("availableRequests", ()))
        if not review and "GetProfileParameter" in available:
            from .setup_obs import sync_buffer_settings
            cfg.buffer_duration_verified = False
            # The second preflight only verifies. A new output may have started since arming.
            if check_guard:
                available.discard("SetProfileParameter")
            if not sync_buffer_settings(self.client, cfg, available):
                raise ValueError(f"OBS 缓冲时长与设置不符。开启自动同步，或在 OBS 设置 → 输出 → 回放缓存"
                                 f"启用缓存并设为 {cfg.buffer_seconds:g} 秒。")
            if self.inventory.get("replay_available") is False:
                try:
                    self.client.request("GetReplayBufferStatus")
                except OBSError as exc:
                    if exc.code == 604:
                        raise ValueError("OBS 已保存缓存配置，首次启用请重开 OBS，再连接自动模式。") from exc
                    raise
                self.inventory["replay_available"] = True
            cfg.buffer_duration_verified = True
        missing_checks = [label for key, label in (
            ("source_activity_verified", "游戏画面持续更新"),
            ("buffer_duration_verified", "OBS 回放缓冲时长"),
            ("buffer_exclusive_verified", "回放缓冲仅由回放助手保存"),
            ("audio_verified", "声音试听确认"),
        ) if not getattr(cfg, key) and not (review and key in {"buffer_duration_verified", "buffer_exclusive_verified"})]
        if missing_checks:
            detail = ("尚未完成：" + "、".join(missing_checks)
                      + "。请打开配置向导重新检查游戏源、回放缓存和音源。")
            if not cfg.audio_verified:
                detail += ("请在配置向导第 4 步试听游戏声音，确认清楚、无回声后勾选“已试听”。")
            raise ValueError(detail)
        if not cfg.guard_required:
            raise ValueError("首版自动模式必须启用独立 OBS 回退脚本")
        if self.client.request("GetStreamStatus")["outputActive"] and not cfg.allow_streaming:
            raise ValueError("OBS 正在直播；默认只观察，需明确允许直播期间自动控制")
        if self.client.request("GetCurrentProgramScene")["currentProgramSceneName"] != cfg.live_scene:
            raise ValueError("请先在 OBS 切到指定实时场景，再启用自动")
        if check_guard:
            ack = self.guard.ack()
            if not ack or ack.get("state") != "idle":
                raise ValueError("OBS 回退脚本未就绪；请重载新版脚本，检查心跳路径、墨汁转场源和音源白名单")
            if (self.overlay and getattr(self.overlay, "scene_available", False)
                    and any(ack.get("capabilities", {}).get(name) is not True
                            for name in ("native_scene_transition", "scene_loading"))):
                raise ValueError("原生墨汁转场需要新版 Lua；请在 OBS 的脚本窗口重新加载回放助手生成的脚本")
            limit = cfg.replay_session_seconds if review else cfg.playback_limit
            if limit > ack.get("hard_limit", 60):
                raise ValueError(f"请把 OBS 回退脚本的最长回放时限调到至少 {limit:g} 秒")
            allowed_audio = {name.strip() for name in ack.get("audio_sources", "").splitlines() if name.strip()}
            if not set([*cfg.live_audio_inputs, cfg.media_input]).issubset(allowed_audio):
                raise ValueError("OBS 回退脚本音源白名单需包含所有降音量源及回放媒体源")
        replay_items = self.client.request("GetSceneItemList", {"sceneName": cfg.replay_scene})["sceneItems"]
        if not any(i["sourceName"] == cfg.media_input and i.get("sceneItemEnabled") for i in replay_items):
            raise ValueError("指定回放媒体源必须在回放场景中启用")
        if kinds[cfg.source_name] == "ffmpeg_source":
            settings = self.client.request("GetInputSettings", {"inputName": cfg.source_name})["inputSettings"]
            if settings.get("speed_percent", 100) != 100:
                raise ValueError("OBS 联动测试必须以 1 倍速播放")
        self.journal.event("auto_preflight" if check_guard else "auto_preflight_basic", at=time.monotonic(),
                           reason=("素材、音轨与独立回退均已通过检查；尚需确认回放缓冲启动" if check_guard
                                   else "基础检查已通过；尚未确认动画和独立回退，自动运行尚未启用"))

    @property
    def animation_backend(self):
        return getattr(self.overlay, "backend", "browser") if self.overlay else "disabled"

    def _fail_auto_start(self, error):
        self._auto_pending_deadline = None
        self._auto_buffer_pending_epoch = None
        self._startup_auto_pending = False
        self.auto_start_error = str(error)
        self.controller.reason = self.auto_start_error
        self.controller.log("command_rejected", command="auto", reason=self.auto_start_error,
                            mode=self.controller.mode, animation_backend=self.animation_backend)

    def _prepare_component_groups(self):
        if self._component_client is not None:
            return
        from .scene_groups import SourceGroups
        layout = SourceGroups(self.cfg, self.client)
        layout.prepare()
        self._component_client = layout if layout.groups else self.client
        for component in (self.overlay, self.badge, self.hold_frame):
            if component and layout.groups:
                component.obs = layout

    def _request_auto(self):
        if self.storage_busy:
            self._fail_auto_start("正在整理旧回放，请完成后再启用自动")
            raise ValueError(self.auto_start_error)
        if self.controller.mode in {"auto", "replay"} or self._auto_pending_deadline is not None:
            return
        self.auto_start_error = ""
        try:
            self._auto_preflight(check_guard=False)
            self._prepare_recording_directory()
            from .replay_media import release_replay_reference
            if release_replay_reference(self.client, self.cfg, repair_missing=True):
                self._archive_cleanup_needed = True
            self._prepare_component_groups()
            if self.hold_frame and self.hold_frame.hide() is False:
                raise HoldFrameError("无法清除上次复盘定格画面，请检查 OBS 连接")
            if self.badge:
                self.badge.prepare(self.cfg.transition_color_theme)
            if self.overlay:
                self.controller.reason = "正在准备 OBS 原生转场与换片动画；首次会生成本机素材缓存"
                self._emit()
                if hasattr(self.overlay, "prepare_scene_transitions"):
                    self.overlay.prepare_scene_transitions()
                self.overlay.prepare()
                self._overlay_prepared = True
            self.guard.write()
            self._auto_pending_epoch = self.controller.source_epoch
            self._auto_pending_deadline = time.monotonic() + 6
            self.controller.reason = "正在准备墨汁转场，并等待 OBS 回退脚本确认"
        except (ValueError, OSError, StorageError, OBSError, TransitionError, BadgeError, HoldFrameError) as exc:
            self._fail_auto_start(exc)
            raise

    def _prepare_recording_directory(self):
        try:
            directory = prepare_recording_directory(self.client, self.cfg)
        except (OSError, StorageError) as exc:
            raise ValueError("录像保存位置尚未就绪：" + str(exc)) from exc
        self.inventory["record_directory"] = str(directory)
        self.inventory.pop("record_directory_error", None)
        self.storage_status = f"录像统一保存到：{directory}；回放助手按整局、片段和收藏归档"

    def _auto_tick(self):
        if self._auto_pending_deadline is None:
            self._auto_buffer_tick()
            return
        if self._auto_pending_epoch != self.controller.source_epoch:
            self._fail_auto_start("输入已改变；请重新识别画面，再启用自动回放")
            return
        try:
            overlay_ready = not self.overlay or self.overlay.ready
            if overlay_ready and self.guard.ack():
                self._auto_pending_deadline = None
                self._auto_preflight()
                self._prepare_recording_directory()
                self.controller.start_auto()
                self._auto_buffer_pending_epoch = self.controller.source_epoch
                self.auto_start_error = ""
                self._auto_buffer_tick()
            elif time.monotonic() >= self._auto_pending_deadline:
                if not overlay_ready:
                    detail = getattr(self.overlay, "error", "")
                    raise ValueError(detail or "墨汁动画未通过后台播放检查；自动运行尚未启用，请检查动画源")
                raise ValueError("请在 OBS 重载新版回退脚本，确认墨汁转场源名称及场景设置")
        except (ValueError, OSError, StorageError, OBSError, TransitionError, BadgeError, HoldFrameError) as exc:
            self._fail_auto_start(exc)
            raise

    @property
    def auto_buffer_preparing(self):
        return self.controller.mode == "auto" and (
            self.controller.buffer_reset is not None or self._auto_buffer_pending_epoch is not None
        )

    def _auto_buffer_tick(self):
        # This marker belongs to one explicit enable operation. Normal per-match
        # buffer resets may show preparation, but cannot publish another success.
        if self._auto_buffer_pending_epoch is None:
            return
        if (self.controller.mode not in {"auto", "replay"}
                or self._auto_buffer_pending_epoch != self.controller.source_epoch):
            self._auto_buffer_pending_epoch = None
            return
        if self.controller.buffer_reset is None and self.controller.buffer_since is not None:
            self._auto_buffer_pending_epoch = None
            self.controller.log("auto_started", mode=self.controller.mode,
                                animation_backend=self.animation_backend,
                                reason="回放缓冲已确认启动，自动运行已启用，等待新的对局信号")

    def _request_review(self, entry=None, *, in_ms=None, out_ms=None):
        if self.storage_busy:
            raise ValueError("正在整理旧回放，请完成后再投放或开始选片")
        if not self.match_recorder.ready:
            raise ValueError("整局录像尚未确认停止，请等待结束写入后再开始选片或投放")
        c = self.controller
        if c.review.active or self._review_pending:
            if entry is not None:
                raise ValueError("手动投放已在准备或播放中，请使用当前复盘控制或先取消")
            return
        if entry is not None and (not entry.available or entry.clip.status != "saved"
                                  or entry.clip.source != self.cfg.source_name):
            raise ValueError("该片段不可投放，请重新选择当前游戏源的已保存片段")
        if entry is not None:
            c.review.validate_cast_range(entry, in_ms, out_ms)
        if (not c.reliable or c.phase in {"in_match", "starting"}
                or c.next_match_pending is not None or c.pending or c.inflight):
            raise ValueError("请在结算后或大厅、片段保存完成后开始选片")
        resume = "auto" if c.mode in {"auto", "replay"} else "observe"
        c.restore_live("正在准备手动选片", mode="observe")
        if c.mode == "fault":
            raise ValueError(c.reason)
        self._auto_preflight(check_guard=False, review=True)
        self._prepare_component_groups()
        if self.hold_frame and self.hold_frame.hide() is False:
            raise HoldFrameError("无法清除上次复盘定格画面，请检查 OBS 连接")
        if self.badge:
            self.badge.prepare(self.cfg.transition_color_theme)
        if self.overlay is None:
            self.overlay = TransitionOverlay(self.cfg, self._component_client or self.client)
            c.overlay = self.overlay
        if not self._overlay_prepared:
            c.reason = "正在准备 OBS 原生转场与选片动画；首次会生成本机素材缓存"
            self._emit()
            if hasattr(self.overlay, "prepare_scene_transitions"):
                self.overlay.prepare_scene_transitions()
            self.overlay.prepare()
            self._overlay_prepared = True
        self.guard.write()
        self._review_pending = {"epoch": c.source_epoch, "generation": c.generation,
                                "deadline": time.monotonic() + 6, "resume": resume, "entry": entry,
                                "in_ms": in_ms, "out_ms": out_ms}
        c.reason = ("正在准备直接投放，并等待 OBS 回退脚本确认" if entry is not None else
                    "正在准备选片等待页，并等待 OBS 回退脚本确认")

    def _review_tick(self):
        pending, c = self._review_pending, self.controller
        if not pending:
            return
        try:
            if pending["epoch"] != c.source_epoch:
                self._review_pending = None
                c.reason = c.review.message = "输入已变化，已取消选片，当前只识别画面。如需自动回放，请重新启用"
                c.log("review_preparation_cancelled", reason=c.reason)
                return
            if c.phase in {"in_match", "starting"} or c.next_match_pending is not None:
                self._review_pending = None
                c.restore_live("下一局开始，已取消选片准备", mode=pending["resume"])
                c.review.message = c.reason
                if pending["resume"] == "auto":
                    c.request_buffer_reset()
                c.log("review_preparation_cancelled", reason=c.reason)
                return
            if pending["generation"] != c.generation:
                self._review_pending = None
                c.reason = c.review.message = "控制状态已变化，已取消选片；请在大厅重新打开"
                c.log("review_preparation_cancelled", reason=c.reason)
                return
            ack = self.guard.ack()
            if (self.match_recorder.ready and self.overlay.ready and ack and ack.get("state") == "idle"
                    and ack.get("state_revision") == self.guard.state_revision):
                self._auto_preflight(review=True)
                self._review_pending = None
                if pending.get("entry") is None:
                    c.review.open(resume_mode=pending["resume"])
                else:
                    c.review.open(resume_mode=pending["resume"], entry=pending["entry"],
                                  in_ms=pending.get("in_ms"), out_ms=pending.get("out_ms"))
            elif time.monotonic() >= pending["deadline"]:
                raise ValueError(getattr(self.overlay, "error", "") or
                                 "等待页或独立回退未就绪，请重新加载新版 OBS 回退脚本")
        except (ValueError, OBSError, TransitionError, BadgeError, HoldFrameError) as exc:
            self._review_pending = None
            c.reason = c.review.message = str(exc)
            c.log("command_rejected", command="review_open", reason=str(exc))
            if c.review.active or pending["resume"] == "auto":
                c.fail("手动选片未启用，自动已停止：" + str(exc))
                c.review.message = c.reason

    def command(self, name, payload=None):
        if name not in {"auto", "observe", "pause", "emergency", "stop", "reset",
                        "review_open", "review_cancel", "review_cast", "review_cast_direct", "review_play", "review_pause",
                        "review_seek", "review_speed", "review_loop", "review_range"}:
            raise ValueError("未知控制指令")
        if payload is not None and not isinstance(payload, dict):
            raise ValueError("控制参数无效")
        item = (name, dict(payload or {}))
        try:
            self._commands.put_nowait(item)
        except queue.Full:
            # Never let a burst of transport requests erase an emergency command.
            if name not in {"stop", "emergency", "pause", "observe", "reset"}:
                raise ValueError("操作过于频繁，请稍后重试") from None
            while not self._commands.empty():
                try:
                    self._commands.get_nowait()
                except queue.Empty:
                    break
            self._commands.put_nowait(item)
        self._command_ready.set()

    def _handle_commands(self):
        self._command_ready.clear()
        with self._storage_lock:
            preference = self._full_record_preference
            self._full_record_preference = None
        if preference is not None and preference != self.cfg.record_full_matches:
            self.cfg.record_full_matches = preference
            if preference and self.controller.match_id and self.controller.phase in {"starting", "in_match"}:
                self.match_recorder.seen_matches.add(self.controller.match_id)
            if self.match_recorder.session is None:
                self.match_recorder.message = "从下一局开场开始整局录制" if preference else "整局录制已关闭"
        while True:
            try:
                command, payload = self._commands.get_nowait()
            except queue.Empty:
                return
            previous_mode = self.controller.mode
            try:
                if command != "auto":
                    self._startup_auto_pending = False
                    self._auto_pending_deadline = None
                    self._auto_buffer_pending_epoch = None
                if command in {"observe", "pause", "emergency", "stop", "reset"}:
                    self._review_pending = None
                    self.match_recorder.cancel("自动控制已停止或输入重建，仅保留实际录得部分")
                if command == "auto":
                    if not self._review_pending:
                        self._request_auto()
                elif command == "review_open":
                    self._request_review()
                elif command == "review_cast_direct":
                    entry = self._library_entry(payload.get("clip_id"))
                    if entry is None:
                        raise ValueError("找不到该片段，请刷新回放资料库后重新选择")
                    self._request_review(entry, in_ms=payload.get("in_ms"), out_ms=payload.get("out_ms"))
                elif command == "review_cancel" and self._review_pending:
                    if payload.get("revision") != self.controller.review.revision:
                        raise ValueError("选片状态已变化，请重新操作")
                    resume = self._review_pending["resume"]
                    self._review_pending = None
                    self.controller.restore_live("已取消选片准备", mode=resume)
                    self.controller.playback_attempted = True
                    if resume == "auto":
                        self.controller.request_buffer_reset()
                elif command.startswith("review_"):
                    entry = None
                    if command == "review_cast":
                        # A GUI sends an ID, never an arbitrary file or source to control.
                        entry = self._library_entry(payload.get("clip_id"))
                    self.controller.review.command(command, payload, entry)
                elif command == "observe":
                    self._auto_pending_deadline = None
                    self.controller.takeover("只识别画面，自动保存和场景切换已关闭")
                    self.controller.mode = "observe"
                elif command == "pause":
                    self._auto_pending_deadline = None
                    self.controller.takeover("人工暂停自动控制")
                elif command == "emergency":
                    self._auto_pending_deadline = None
                    self.controller.invalidate("紧急切回")
                    self.controller.restore_live("已紧急恢复实时画面", mode="paused", force=True)
                elif command == "reset":
                    self._auto_pending_deadline = None
                    self.controller.reset_input("已重新同步输入时间，请重新启用自动回放")
                    self.adapter.reset()
                    self._media_clock = None
                elif command == "stop":
                    self._auto_pending_deadline = None
                    self._running = False
                    return
            except (ValueError, OBSError, TransitionError, BadgeError, HoldFrameError) as exc:
                if command == "auto" and self.overlay:
                    self.overlay.close(restore_overrides=not self.guard.active)
                    self._overlay_prepared = False
                if command.startswith("review_") and (isinstance(exc, (OBSError, TransitionError))
                                                        or command in {"review_open", "review_cast_direct"}
                                                        and self.controller.review.active):
                    self._review_pending = None
                    self.controller.fail("手动复盘操作失败：" + str(exc))
                if (command in {"review_open", "review_cast_direct"} and previous_mode in {"auto", "replay"}
                        and self.controller.mode == "observe"):
                    self.controller.fail("手动选片未启用，自动已停止：" + str(exc))
                message = self.controller.reason if self.controller.mode == "fault" else str(exc)
                if command.startswith("review_"):
                    self.controller.review.message = message
                if command != "auto":
                    self.controller.reason = message
                    self.controller.log("command_rejected", command=command, reason=str(exc))

    def _library_entry(self, clip_id):
        with self._storage_lock:
            if clip_id in self._trash_clip_ids:
                raise ValueError(f"此片段正在移至{TRASH}，请等待处理完成")
        entry = next((entry for group in load_library(self.cfg.path(self.cfg.data_dir), self.cfg.multikill_window,
                     max_clips=self.cfg.max_clips, max_seconds=self.cfg.max_playback_seconds,
                     max_clip_seconds=self.cfg.max_clip_seconds, play_death_fillers=self.cfg.play_death_fillers)
                     for entry in group.clips if entry.clip_id == clip_id), None)
        with self._storage_lock:
            if entry and str(Path(entry.path).resolve()) in self._trash_paths:
                raise ValueError(f"此视频正在移至{TRASH}，请等待处理完成")
        return entry

    def _reserved_for_trash(self, clip_id):
        if clip_id in self._trash_clip_ids:
            return True
        if clip_id and self._trash_paths:
            try:
                index = read_archive_index(self.journal.directory)
                return any(str(Path(index[section].get(clip_id, {}).get("path", "")).resolve()) in self._trash_paths
                           for section in ("owned", "favorites"))
            except (OSError, ValueError, StorageError):
                return True
        return False

    @property
    def storage_busy(self):
        with self._storage_lock:
            return self._storage_token is not None or self._storage_deleting

    def set_preview_clip(self, clip_id):
        """GUI calls BEFORE replacing its local player media; False keeps old media."""
        if clip_id is not None and not isinstance(clip_id, str):
            return False
        with self._storage_lock:
            if self._reserved_for_trash(clip_id):
                return False
            if self._storage_deleting and clip_id != self._preview_clip_id:
                return False
            self._preview_clip_id = clip_id
            return True

    def set_export_clips(self, clip_ids):
        """Lease export sources before a dialog/job opens them, on the GUI thread."""
        try:
            ids = set(clip_ids)
        except TypeError:
            return False
        if any(not isinstance(clip_id, str) for clip_id in ids):
            return False
        with self._storage_lock:
            if any(self._reserved_for_trash(clip_id) for clip_id in ids):
                return False
            if self._storage_deleting and ids - self._export_clip_ids:
                return False
            self._export_clip_ids = ids
        self._command_ready.set()
        return True

    def set_private_preview_clip(self, clip_id):
        """Protect the independent backstage player as well as the main one."""
        if clip_id is not None and not isinstance(clip_id, str):
            return False
        with self._storage_lock:
            if self._reserved_for_trash(clip_id):
                return False
            if self._storage_deleting and clip_id and clip_id != self._private_preview_clip_id:
                return False
            self._private_preview_clip_id = clip_id
        return True

    def reserve_trash(self, clip_ids, paths):
        """Reserve an explicit GUI batch before its worker moves any files."""
        try:
            ids = set(clip_ids)
            files = {str(Path(path).expanduser().resolve()) for path in paths}
        except (TypeError, ValueError, OSError):
            return False
        if not ids or not files or any(not isinstance(value, str) or not value for value in ids):
            return False
        with self._storage_lock:
            if self._storage_token is not None or self._storage_deleting or ids & self._trash_clip_ids:
                return False
            c = self.controller
            active = [*c.playlist]
            if c.playing:
                active.append(c.playing)
            if c.review.active and c.review.clip:
                active.append(c.review.clip)
            if c.mode == "replay":
                active.extend(c.selected_pool)
            if c.mode == "auto" and not c.playback_attempted:
                active.extend(c.clips)
            busy_ids = ({clip.id for clip in active} | self._export_clip_ids
                        | self.highlight_processor.protected_clip_ids
                        | {key for key, _ in self._manual_jobs}
                        | {self._preview_clip_id, self._private_preview_clip_id})
            busy_paths = {str(Path(clip.path).resolve()) for clip in active if clip.path}
            # Two catalogue entries can refer to the same file. Include paths
            # of leases as well as their IDs before approving an explicit move.
            try:
                index = read_archive_index(self.journal.directory)
                for clip_id in busy_ids:
                    for section in ("owned", "favorites"):
                        item = index[section].get(clip_id, {})
                        if item.get("path"):
                            busy_paths.add(str(Path(item["path"]).resolve()))
            except (OSError, ValueError, StorageError):
                return False
            if ids & busy_ids or files & busy_paths:
                return False
            self._trash_clip_ids.update(ids)
            self._trash_paths.update(files)
        return True

    def release_trash(self, clip_ids, paths):
        with self._storage_lock:
            self._trash_clip_ids.difference_update(clip_ids)
            self._trash_paths.difference_update(str(Path(path).expanduser().resolve()) for path in paths)
        self._command_ready.set()

    def set_monitor_enabled(self, enabled):
        self._monitor_enabled = bool(enabled)
        self._command_ready.set()

    def set_full_recording_enabled(self, enabled):
        with self._storage_lock:
            self._full_record_preference = bool(enabled)
        self._command_ready.set()

    def ack_storage_cleanup(self, token, clip_id=None):
        """GUI first disables selection, then acknowledges with its current preview."""
        with self._storage_lock:
            if (token is None or token != self._storage_token or self._storage_deleting
                    or clip_id is not None and not isinstance(clip_id, str)):
                return False
            self._preview_clip_id = clip_id
            self._storage_ack = True
        self._command_ready.set()
        return True

    def _archive_saved(self, clip):
        # Controller has already journaled this exact successful completion. Old
        # journal entries are never enrolled during startup or library browsing.
        if self._closed:
            return
        if clip.kind == "full_match":
            self.highlight_processor.add_source(clip)
        future = self._archive_worker.submit(self.archive.register_saved, copy.deepcopy(clip),
                                             verify_redundant=getattr(self.cfg, "cleanup_merged_cache", True),
                                             cancelled=self._archive_cancel.is_set)
        self._archive_registrations.append(future)
        if (clip.kind in {"kill", "multikill", "death", "manual"} and not clip.selection_parent_id
                and clip.status == "saved" and (self.cfg.auto_favorite_multikill or self.cfg.auto_favorite_manual)):
            self._favorite_candidates.setdefault(clip.match_id, set()).add(clip.candidate_id)
        captured_in_recording = clip.kind == "full_match" and clip.id == self._capture_recording_id
        if captured_in_recording:
            self._capture_recording_id = None
        if clip.kind == "manual" or captured_in_recording:
            job = self._archive_worker.submit(finish_manual_video, self.cfg, self.journal, self.archive,
                                              copy.deepcopy(clip), self._archive_cancel)
            self._manual_jobs.append((clip.id, job))
        self._archive_cleanup_needed = True

    def _equipment_frame(self):
        # Omitting imageWidth asks OBS for the source's native size, including 720p sources.
        try:
            frame, _, cost = screenshot(self.client, self.cfg.source_name, None)
        except (ValueError, OBSError):
            return None
        return frame if cost <= self.cfg.input_timeout else None

    def _equipment_game_frame(self):
        frame = self._equipment_frame()
        if frame is None:
            return None
        return crop(frame, getattr(self.adapter, "game_roi", (0, 0, 1, 1)))

    def _capture_notification(self, frame, at):
        c = self.controller
        if (c.mode != "auto" or not c.reliable or c.current_scene != self.cfg.live_scene
                or c.arming or c.transition or c.review.active):
            self.switch_capture.reset()
            return
        group = c.capture_group()
        context = (group, c.source_epoch, c.generation)
        if context != self._capture_context:
            self.switch_capture.reset()
            self._capture_context = context
        notice = self.switch_capture.sample(crop(frame, self.adapter.game_roi), at)
        if notice is None:
            return
        kind, clean = notice
        if kind == "video":
            session = self.match_recorder.session
            recording_id = (session.id if session and session.owns and not session.stopped
                            and (session.match_id, session.epoch) == context[:2] else "")
            if recording_id:
                self._capture_recording_id = recording_id
            capture_id = c.request_manual_capture(at, recording_id)
            if self.cfg.auto_favorite_manual:
                self._favorite_candidates.setdefault(group, set()).add(capture_id)
        else:
            try:
                photo = save_photo(self.cfg, clean, group, c.source_epoch, at)
                self.journal.clip(photo)
                self._archive_saved(photo)
                c.log("switch_photo_saved", match_id=group, path=photo.path, observed_at=at)
            except (ValueError, OSError, StorageError) as exc:
                c.log("switch_capture_failed", reason=str(exc))

    def _storage_safe(self):
        c = self.controller
        return (c.mode in {"observe", "auto", "paused"} and not c.arming and not c.playing
                and not c.transition and not c.review.active and not c.pending and not c.inflight
                and not self._review_pending and self._auto_pending_deadline is None
                and self._auto_buffer_pending_epoch is None and not self._startup_auto_pending
                and not self.guard.active and not c.audio
                and not self.match_recorder.busy
                and not self.highlight_processor.busy
                and not self._manual_jobs
                and not self._trash_clip_ids
                and (c.mode != "auto" or c.reliable))

    def _storage_protection(self):
        c = self.controller
        clips = [*c.clips, *c.selected_pool, *c.playlist, *(c.prepared_playlist or [])]
        if c.playing:
            clips.append(c.playing)
        ids = {clip.id for clip in clips}
        ids.update(self._export_clip_ids)
        ids.update(self.highlight_processor.protected_clip_ids)
        ids.update(self._trash_clip_ids)
        if self._preview_clip_id:
            ids.add(self._preview_clip_id)
        if self._private_preview_clip_id:
            ids.add(self._private_preview_clip_id)
        return {"protected_clip_ids": ids,
                "protected_match_ids": {c.match_id} if c.match_id else set(),
                "protected_paths": {clip.path for clip in clips if clip.path} | self._trash_paths}

    def _redundant_protection(self, *, selections=False):
        # Superseded raw buffers no longer belong to selection, but a queued
        # fallback playlist or a preview/export may still reference them.
        # Saved cuts in c.clips are metadata; their active references are below.
        c = self.controller
        clips = [*c.selected_pool, *c.playlist, *(c.prepared_playlist or [])]
        clips.extend(clip for clip in c.clips if clip.status != "superseded"
                     and (not selections or not clip.selection_parent_id))
        if c.playing:
            clips.append(c.playing)
        if c.review.active and c.review.clip:
            clips.append(c.review.clip)
        ids = {clip.id for clip in clips} | self._export_clip_ids | self._trash_clip_ids
        ids.update(self.highlight_processor.protected_clip_ids)
        ids.update(key for key in (self._preview_clip_id, self._private_preview_clip_id) if key)
        return {"protected_clip_ids": ids, "protected_match_ids": set(),
                "protected_paths": {clip.path for clip in clips if clip.path} | self._trash_paths}

    @staticmethod
    def _protection_signature(protection):
        return tuple(frozenset(protection[key]) for key in sorted(protection))

    def _selection_media_path(self):
        """Return the current OBS file, or None when its reference is unconfirmed."""
        if (not self.client.connected or not self.cfg.media_input
                or self.cfg.media_input == self.cfg.source_name or self.guard.active):
            return None
        try:
            settings = self.client.request("GetInputSettings", {"inputName": self.cfg.media_input})["inputSettings"]
            path = settings.get("local_file", "") if isinstance(settings, dict) else None
            return path if isinstance(path, str) else None
        except (KeyError, OSError, OBSError):
            return None

    def _start_storage_cleanup(self, *, obs_media_path):
        with self._storage_lock:
            if not self._storage_ack or self._storage_token is None:
                return
            protection = self._storage_protection()
            redundant = self._redundant_protection()
            self._last_redundant_protection = self._protection_signature(redundant)
            selections = self._redundant_protection(selections=True)
            self._last_selection_protection = self._protection_signature(selections)
            selections.pop("protected_match_ids")
            if obs_media_path:
                for references in (selections, protection, redundant):
                    references["protected_paths"].add(obs_media_path)
            self._storage_deleting = True
        self.storage_status = "正在释放已完整覆盖的原缓存，并按保留规则整理；整局与收藏不参与冗余清理"
        self._archive_cleanup_needed = False
        self._archive_future = self._archive_worker.submit(
            self.archive.maintain, cleanup_merged_cache=getattr(self.cfg, "cleanup_merged_cache", True),
            redundant_protection=redundant, selection_protection=selections if obs_media_path is not None else None,
            max_matches=self.cfg.retention_matches, max_gb=self.cfg.retention_gb,
            max_days=self.cfg.retention_days, policy=self.cfg.retention_policy,
            cancelled=self._archive_cancel.is_set, **protection)

    def _flush_auto_favorites(self, *, closing=False):
        # Wait for the final version, including a longer manual cut from the full
        # recording. The archive worker runs manual rendering, then favorites,
        # then retention in FIFO order, even when disconnecting.
        c = self.controller
        processor = self.highlight_processor
        if not closing and (any(not job.done() for job in self._archive_registrations)
                            or any(not job.done() for _, job in self._manual_jobs)):
            return
        for match_id in tuple(self._favorite_candidates):
            if not closing:
                recording = self.match_recorder.session
                if recording and recording.match_id == match_id:
                    continue
                if processor.job and processor.job["context"][0] == match_id:
                    continue
                context = (match_id, self.cfg.source_name, c.source_epoch)
                if (match_id == c.match_id and c.mode == "auto" and not c.playback_attempted
                        and (c.phase in {"starting", "in_match"}
                             or (c.phase == "ended" and context not in processor.finished_contexts))):
                    continue
            candidates = self._favorite_candidates.pop(match_id)
            self._favorite_jobs.append(self._archive_worker.submit(
                save_match_favorites, self.cfg, self.journal, match_id, candidates))

    def _storage_tick(self):
        self._flush_auto_favorites()
        pending_favorites = []
        for future in self._favorite_jobs:
            if not future.done():
                pending_favorites.append(future)
                continue
            try:
                message = future.result()
            except Exception as exc:
                message = "自动收藏未完成：" + str(exc)
                self.journal.event("auto_favorite_failed", reason=str(exc))
            if message:
                self.storage_status = message
        self._favorite_jobs = pending_favorites
        pending_manual = []
        for key, job in self._manual_jobs:
            if not job.done():
                pending_manual.append((key, job))
                continue
            try:
                job.result()
            except Exception as exc:
                self.controller.log("switch_capture_failed", reason=str(exc))
        self._manual_jobs = pending_manual
        pending = []
        for future in self._archive_registrations:
            if not future.done():
                pending.append(future)
                continue
            try:
                future.result()
            except Exception as exc:
                self.storage_status = "片段已保留，但未加入自动清理：" + str(exc)
                self.journal.event("archive_registration_failed", reason=self.storage_status)
        self._archive_registrations = pending
        if self._archive_future is not None:
            if not self._archive_future.done():
                return
            try:
                report = self._archive_future.result()
                reduced = report.get("redundant", {})
                selections = report.get("selections", {})
                self._redundant_deferred = bool(reduced.get("deferred"))
                self._selection_deferred = bool(selections.get("deferred"))
                self.storage_status = (f"已清理 {len(report['deleted'])} 段缓存"
                                       f"（含 {len(reduced.get('deleted', []))} 段冗余原片），"
                                       f"释放 {report['bytes_freed'] / 1024 ** 2:.1f} MB")
                if report["skipped"] or report["over_limit"]:
                    self.storage_status += "；使用中或身份变化的文件已保留"
                self.journal.event("archive_cleanup", report=report)
            except Exception as exc:
                self.storage_status = "自动清理未完成，现有文件已保留：" + str(exc)
                self.journal.event("archive_cleanup_failed", reason=self.storage_status)
            self._archive_future = None
            with self._storage_lock:
                self._storage_deleting = False
                self._storage_token = None
                self._storage_ack = False
        if self._closed:
            return
        if self._redundant_deferred and self._protection_signature(self._redundant_protection()) != self._last_redundant_protection:
            self._archive_cleanup_needed = True
        if (self._selection_deferred and self._protection_signature(self._redundant_protection(selections=True))
                != self._last_selection_protection):
            self._archive_cleanup_needed = True
        if not self._archive_cleanup_needed or pending or not self._storage_safe():
            # A window disappeared before UI acknowledgement. A late ack cannot
            # start deletion in a newly active review session.
            if not self._storage_safe():
                with self._storage_lock:
                    self._storage_token = None
                    self._storage_ack = False
            return
        with self._storage_lock:
            if self._storage_token is None:
                self._storage_token = uuid.uuid4().hex
                self._storage_ack = not self._storage_ui_ack
                self.storage_status = "正在准备整理旧回放，当前预览将被保留"
                # GUI gets a full tick to disable selection and acknowledge.
                if self._storage_ui_ack:
                    return
        if self._storage_ack:
            self._start_storage_cleanup(obs_media_path=self._selection_media_path())

    def _check_source_timeline(self):
        name = self.cfg.source_name
        kinds = {x["inputName"]: x["inputKind"] for x in self.inventory.get("inputs", [])}
        if kinds.get(name) != "ffmpeg_source":
            return
        state = self.client.request("GetMediaInputStatus", {"inputName": name})
        cursor_ms = state.get("mediaCursor")
        if type(cursor_ms) not in (int, float) or not math.isfinite(cursor_ms):
            if self._media_clock is not None:
                self.controller.reset_input("测试媒体失去有效播放位置；请重新识别画面，再启用自动回放")
                self.adapter.reset()
                self._media_clock = None
            raise ValueError("测试媒体暂无有效播放位置")
        now, cursor = time.monotonic(), cursor_ms / 1000
        settings = self.client.request("GetInputSettings", {"inputName": name})["inputSettings"]
        identity = (settings.get("local_file"), settings.get("speed_percent", 100))
        changed = self._source_settings is not None and identity != self._source_settings
        if self._media_clock:
            previous_now, previous_cursor, previous_state = self._media_clock
            expected = now - previous_now
            changed |= previous_state != state["mediaState"]
            if state["mediaState"] == "OBS_MEDIA_STATE_PLAYING" and previous_state == state["mediaState"]:
                changed |= abs(cursor - previous_cursor - expected) > .65
        self._media_clock = (now, cursor, state["mediaState"])
        self._source_settings = identity
        if changed or identity[1] != 100:
            self.controller.reset_input("测试媒体暂停、跳转、重播、变速或来源改变；请重新识别画面，再启用自动回放")
            self.adapter.reset()
        if state["mediaState"] != "OBS_MEDIA_STATE_PLAYING":
            raise ValueError("测试媒体未以 1 倍速连续播放")

    def _emit(self):
        c, target = self.controller, None
        if self._monitor_enabled and self.client.connected and not self._closed:
            if c.review.active:
                kind = "waiting" if c.review.stage in {"arming", "waiting_loading", "waiting"} else "live"
                target = ((c.generation, c.review.revision, c.review.stage),
                          c.review.clip.id if c.review.clip else "", kind)
            elif c.mode == "replay":
                target = ((c.generation, "auto"), c.playing.id if c.playing else "", "auto")
        if c.snapshot().get("native_transition"):
            self.output_monitor.tick(target, transitioning=True)
        else:
            self.output_monitor.tick(target)
        self._snapshot = {"connected": self.client.connected, **self.controller.snapshot(),
                          "battle_sample_debug": self.battle_samples is not None,
                          "player_weapon": self._last_player_weapon,
                          "cast_preview": c.cast_preview(),
                          **self.output_monitor.snapshot(),
                          "scores": dict(self.scores), "frame": self.frame, "raw_frame": self.raw_frame, "input_reason": self.input_reason,
                          "capture_ms": self.capture_ms, "calibrated": self.adapter.ready,
                          "sampling_tier": self.sampling.rate.name, "target_fps": self.sampling.rate.live,
                          "auto_start_error": self.auto_start_error,
                          "auto_start_pending": self._auto_pending_deadline is not None or self._startup_auto_pending,
                          "auto_buffer_preparing": self.auto_buffer_preparing,
                          "review_preparing": self._review_pending is not None,
                          "review_direct_preparing": bool(self._review_pending and self._review_pending.get("entry")),
                          "input_reliable": self.controller.reliable,
                          "next_match_pending": self.controller.next_match_pending is not None,
                          "animation_backend": self.animation_backend,
                          "storage_busy": self.storage_busy, "storage_cleanup_token": self._storage_token,
                          "storage_status": self.storage_status,
                          "full_recording": self.match_recorder.snapshot(),
                          "highlights_processing": self.highlight_processor.busy,
                          "highlight_status": self.highlight_processor.message,
                          "stats": self.inventory.get("stats", {})}
        if self.on_update:
            self.on_update(self._snapshot)

    def snapshot(self):
        return dict(self._snapshot)

    def run(self, mode="observe"):
        self.sampling = SamplingClock(self.cfg.effective_sampling_mode, self.cfg.sample_fps)
        if mode not in {"observe", "auto"}:
            raise ValueError("运行模式必须是 observe 或 auto")
        try:
            if not self.client.connected:
                self.connect()
            if not self.cfg.source_name:
                raise ValueError("尚未选择原始游戏源")
            input_names = {item["inputName"] for item in self.inventory.get("inputs", [])}
            if self.cfg.source_name not in input_names:
                raise ValueError(f"原始游戏源「{self.cfg.source_name}」不在 OBS 当前输入列表中，可能已改名或删除。"
                                 "请重新测试连接，在「原始游戏源」中选择当前名称，再点“只识别画面”。")
            self._running = True
            self._favorite_jobs.append(self._archive_worker.submit(retry_pending_favorites, self.cfg, self.journal))
            self._archive_cleanup_needed = True
            self.guard.write()  # inactive handshake, no OBS mutation
            self._startup_auto_pending = mode == "auto"
            startup_epoch = self.controller.source_epoch
            auto_deadline = time.monotonic() + 3
            next_capture = 0.
            while self._running:
                started = time.monotonic()
                if not self.client.connected:
                    raise OBSError("OBS 连接中断；重新连接后只识别画面，自动回放需重新启用")
                # Scene takeover/new buffer completions are processed before new commands to OBS.
                deferred_media = []
                for event in self.client.drain():
                    self.match_recorder.on_event(event)
                    if event.name == "CurrentProgramSceneChanged":
                        self._startup_auto_pending = False
                        self._auto_pending_deadline = None
                        self._auto_buffer_pending_epoch = None
                    if (event.name in {"MediaInputActionTriggered", "MediaInputPlaybackStarted", "MediaInputPlaybackEnded"}
                            and event.data.get("inputName") == self.cfg.source_name):
                        self.controller.reset_input("测试媒体播放动作发生变化，旧任务已失效")
                        self.adapter.reset()
                        self._media_clock = None
                        continue
                    if event.name == "MediaInputPlaybackEnded":
                        deferred_media.append(event)
                        continue
                    if (event.name in {"InputSettingsChanged", "InputRemoved"} and event.data.get("inputName") == self.cfg.source_name
                            or event.name == "InputNameChanged" and event.data.get("oldInputName") == self.cfg.source_name):
                        reason = ("原始游戏源已改名，请停止并断开后重新选择" if event.name == "InputNameChanged"
                                  else "原始输入源设置发生变化")
                        self.controller.reset_input(reason)
                        self.adapter.reset()
                    elif event.name in {"CurrentSceneCollectionChanging", "ExitStarted"}:
                        self.controller.reset_input("OBS 正在退出或更换场景集合")
                    else:
                        self.controller.on_event(event)
                self._handle_commands()
                if not self._running:
                    break
                if time.monotonic() >= next_capture or deferred_media:
                    # Transport can tick at 20 Hz while CV stays at the configured
                    # sampling rate. A media-ended callback still forces a fresh
                    # observation first so a new match always takes precedence.
                    capture_started = time.monotonic()
                    next_capture = capture_started + 1 / self.sampling.rate.live
                    frame = None
                    try:
                        self._check_source_timeline()
                        frame, observed_at, cost = screenshot(self.client, self.cfg.source_name, self.cfg.capture_width)
                        self.capture_ms = cost * 1000
                        if cost > self.cfg.input_timeout:
                            frame = None
                            raise ValueError("OBS 截图耗时过长")
                        observation = self.adapter.process(frame, observed_at)
                        if time.monotonic() - observed_at > self.cfg.input_timeout:
                            raise ValueError("截图与识别总耗时过长，拒绝使用陈旧画面")
                        self.raw_frame = frame
                        self.frame = draw_debug(frame, self.adapter, observation)
                        self.sampling.observe((time.monotonic() - capture_started) * 1000)
                        self.scores, self.input_reason = observation.scores, observation.reason
                    except (ValueError, OBSError) as exc:
                        observation = Observation("unknown", [], {}, str(exc))
                        self.input_reason = str(exc)
                    self.controller.observation(observation)
                    scope = (self.controller.match_id, self.controller.source_epoch)
                    if scope != self.wipe_match:
                        self.wipe_tracker = WipeTracker()
                        self.wipe_match = scope
                    score_frame = None
                    if frame is not None and observation.status != "unknown" and self.controller.phase == "in_match":
                        game_frame = crop(frame, getattr(self.adapter, "game_roi", (0, 0, 1, 1)))
                        if observation.issue != "game_replay":
                            score_frame = game_frame
                        wipe = self.wipe_tracker.observe(hud_strip(game_frame), observed_at)
                        if wipe:
                            self.controller.log("team_wipe", observed_at=wipe[0], side=wipe[1])
                    try:
                        if score_frame is not None or self.controller.phase == "ended":
                            self._live_scores.observe(scope, self.controller.phase, score_frame, time.monotonic()
                                                      if score_frame is None else observed_at)
                    except (OSError, ValueError, cv2.error):
                        # Score observations are optional and never stall OBS automation.
                        pass
                    if (frame is not None and observation.status != "unknown" and scope[0]
                            and self.controller.phase == "ended" and self.controller.team_seen):
                        game_frame = crop(frame, getattr(self.adapter, "game_roi", (0, 0, 1, 1)))
                        team_result = any(e.kind == "results_team" and not e.uncertain for e in observation.events)
                        weapon = self._weapon_reader.observe(scope, game_frame, observed_at, team_result,
                                                             native_frame=self._equipment_game_frame)
                        if weapon:
                            self._last_player_weapon = {"match_id": scope[0], "name": weapon, "recorded_at": time.time()}
                            self.controller.log("player_weapon_recognized", main_weapon=weapon)
                    samples = self.battle_samples
                    if samples and frame is not None and observation.issue != "game_replay":
                        samples.rate = self.sampling.rate
                        samples.offer(frame, observed_at, self.controller.match_id, self.controller.source_epoch,
                                      self.controller.phase, observation.events, native_frame=self._equipment_frame)
                        if samples.error:
                            self.controller.log("battle_samples_failed", reason=samples.error)
                            samples.close()
                            self.battle_samples = None
                    if observation.status != "unknown":
                        self._capture_notification(frame, observed_at)
                    else:
                        self.switch_capture.clean = None
                for event in deferred_media:
                    self.controller.on_event(event)
                if startup_epoch != self.controller.source_epoch:
                    self._startup_auto_pending = False
                if self._startup_auto_pending:
                    # Allow the Lua inactive handshake to be observed; explicit CLI auto
                    # still goes through all gates, never silently relaxes checks.
                    if self.controller.reliable:
                        self._request_auto()
                        self._startup_auto_pending = False
                    elif time.monotonic() > auto_deadline:
                        raise ValueError("未收到有效画面，不能启用自动")
                try:
                    self._auto_tick()
                except (ValueError, OBSError, TransitionError, BadgeError, HoldFrameError):
                    if self.overlay:
                        self.overlay.close(restore_overrides=not self.guard.active)
                        self._overlay_prepared = False
                if self.controller.mode not in {"auto", "replay"}:
                    if not self.controller.audio:
                        self.guard.write()
                self.match_recorder.tick(self.controller)
                self.highlight_processor.tick(self.controller, recording_pending=self.match_recorder.busy)
                self._review_tick()
                self.controller.tick()
                self._auto_buffer_tick()
                self._storage_tick()
                if (self._overlay_prepared and self.controller.mode not in {"auto", "replay"}
                        and self._auto_pending_deadline is None and self._review_pending is None
                        and not self.guard.active):
                    self.overlay.close()
                    self._overlay_prepared = False
                if time.monotonic() - self._last_stats > 10:
                    self.inventory["stats"] = self.client.request("GetStats")
                    self.sampling.observe_obs(self.inventory["stats"])
                    self.journal.event("metrics", at=time.monotonic(), capture_ms=self.capture_ms,
                                       sampling_tier=self.sampling.rate.name, target_fps=self.sampling.rate.live,
                                       assistant_cpu_seconds=time.process_time(),
                                       assistant_peak_rss_bytes=peak_rss_bytes(),
                                       pending_saves=len(self.controller.pending), stats=self.inventory["stats"])
                    self._last_stats = time.monotonic()
                self._emit()
                fast = (self.controller.review.active and (self.controller.review.busy
                        or self.controller.review.loop or getattr(self.controller.review, "range_enabled", False))
                        or self.controller.transition or self._review_pending)
                interval = min(.05, 1 / self.sampling.rate.live) if fast else 1 / self.sampling.rate.live
                delay = max(0., min(interval - (time.monotonic() - started), next_capture - time.monotonic()))
                if delay:
                    self._command_ready.wait(delay)
        except Exception as exc:
            if (self._startup_auto_pending or self._auto_pending_deadline is not None
                    or self._auto_buffer_pending_epoch is not None) and not self.auto_start_error:
                self._fail_auto_start(exc)
            self.controller.fail(str(exc) if isinstance(exc, (ValueError, OBSError, TransitionError, BadgeError, HoldFrameError))
                                 else f"运行异常：{type(exc).__name__}")
            self._emit()
            raise
        finally:
            self.close()

    def close(self):
        if self._closed:
            return self.close_report
        self._running = False
        self._startup_auto_pending = False
        self._auto_pending_deadline = None
        self._auto_buffer_pending_epoch = None
        errors = []
        # Keep the live scene and websocket until our own recording has stopped.
        # Completed files are journaled/enrolled before _closed rejects new work.
        try:
            if not self.match_recorder.close():
                errors.append(self.match_recorder.message)
        except Exception:
            errors.append("整局录制关闭未确认，请检查 OBS 普通录制状态")
        # Stop disk-only producers while the archive registration worker is
        # still open; completed outputs remain associated with their old match.
        self.highlight_processor.close()
        self._closed = True
        guard_before = {key: copy.deepcopy(value) for key, value in vars(self.guard).items()
                        if key not in {"cfg", "path", "ack_path"}}
        owned = (self.controller.mode in {"auto", "replay"} or self.controller.audio
                 or self.controller.arming or self.controller.review.active or self.guard.active)
        if owned:
            try:
                if self.guard.active and not self.controller.audio:
                    self.controller.audio = copy.deepcopy(self.guard.audio)
                self.controller.takeover("程序停止，恢复实时画面")
                if self.controller.mode == "fault" or self.controller.audio or self.guard.active:
                    errors.append("实时画面或音源恢复未确认")
            except Exception:
                errors.append("恢复请求未完成")
        if self.overlay:
            try:
                if self.overlay.close(restore_overrides=not self.guard.active) is False:
                    errors.append("转场清理未确认")
                elif getattr(self.overlay, "error", ""):
                    errors.append(str(self.overlay.error))
            except Exception:
                errors.append("转场清理失败")
        if self.badge and (self.badge.prepared or getattr(self.badge, "needs_cleanup", False)):
            try:
                if self.badge.close() is False:
                    errors.append("回放角标清理未确认")
            except Exception:
                errors.append("回放角标清理失败")
        if self.hold_frame and (self.hold_frame.prepared or self.hold_frame.needs_cleanup):
            try:
                if self.hold_frame.close() is False:
                    errors.append("定格画面清理未确认")
            except Exception:
                errors.append("定格画面清理失败")
        if errors and guard_before.get("active") and not self.guard.active:
            # A later cleanup failure must not erase the last known recovery
            # payload merely because an earlier restore request succeeded.
            try:
                vars(self.guard).update(guard_before)
                self.guard.write()
            except Exception:
                errors.append("独立回退记录未确认")
        obs_media_path = self._selection_media_path() if not errors else None
        try:
            self.client.close()
        except Exception:
            errors.append("连接关闭未确认")
        finally:
            self.output_monitor.close()
            if self.battle_samples:
                self.battle_samples.close()
                self.battle_samples = None
            self._analysis_worker.close(timeout=0)
            if self._lock_file:
                try:
                    unlock_file(self._lock_file)
                except Exception:
                    errors.append("连接锁释放未确认")
                finally:
                    try:
                        self._lock_file.close()
                    except Exception:
                        errors.append("连接锁关闭未确认")
                    self._lock_file = None
        # Disk cleanup runs after releasing OBS. A preview lease prevents new
        # local media loads until the last cleanup finishes or is cancelled.
        try:
            self._flush_auto_favorites(closing=True)
            if not errors and (self._archive_cleanup_needed or self._selection_deferred) and self._archive_future is None:
                with self._storage_lock:
                    self._storage_token = uuid.uuid4().hex
                    self._storage_ack = True
                self._start_storage_cleanup(obs_media_path=obs_media_path)
            self._archive_cleanup_needed = False
            if not self._archive_worker.close(timeout=2.):
                self._archive_cancel.set()
                self.storage_status = "连接已关闭；存储整理已停止继续删除，未完成部分保留"
            else:
                self._storage_tick()
        except Exception:
            self._archive_cancel.set()
            self.storage_status = "连接已关闭；存储整理未完成，未处理文件已保留"
        self.close_report = {
            "closed": not self.client.connected, "recovery_confirmed": not errors,
            "message": ("已断开连接；恢复未确认，请检查 OBS 的实时画面与回退脚本" if errors else
                        "已恢复实时画面并断开连接" if owned else "已断开连接，自动控制已停止"),
            "details": errors, "storage_status": self.storage_status}
        try:
            self.journal.event("connection_closed", **self.close_report)
        except Exception:
            pass
        return self.close_report
