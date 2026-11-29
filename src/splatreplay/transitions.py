"""A cancellable browser/native overlay; scene changes use per-scene Cut.

The controller owns sequencing: begin -> covered -> change media/scene -> reveal
-> finished. Cover requires a browser ACK or a verified native opaque frame.
Only prepare() mutates OBS setup. HTTP threads never issue OBS requests.
"""
from __future__ import annotations

import json
import math
import secrets
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .native_transition_assets import load_assets, load_theme_assets
from .native_scene_transition import NativeSceneError
from .replay_phrases import category, choose_phrase
from .transition_caption import TransitionCaption
from .transition_voice import TransitionVoice
from .voice_bank import effective_sound_mode
from .waiting_entrance import WaitingEntrance
from .visual_themes import DEFAULT_THEME, THEMES, choose_theme


class TransitionError(RuntimeError):
    pass


class _LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False


class TransitionOverlay:
    MAX_SECONDS = 2.7
    READY_SECONDS = 2.0
    COVER_VALID_SECONDS = 2.4
    # The native movie's built-in cue ends at 701 ms. Give OBS the
    # remainder of the normal 1.1 s clip hold to mix it before PAUSE/seek.
    BUILTIN_AUDIO_HOLD_MS = 1100
    NATIVE_POLL_INTERVAL = .08
    NATIVE_START_CURSOR_MAX_MS = 600
    NATIVE_START_RESTARTS = 1
    NATIVE_UNKNOWN_DURATION_MS = -9223372036854775
    WAITING_SECONDS = 600.0
    WAITING_READY_SECONDS = 2.8
    KINDS = {"intro", "next", "return"}

    def __init__(self, cfg, obs):
        self.cfg, self.obs = cfg, obs
        self._clock = time.monotonic
        self._lock = threading.RLock()
        self._actions = threading.RLock()
        self._stop = threading.Event()
        self._server = self._server_thread = self._watcher = None
        self._secret = secrets.token_urlsafe(32)
        self._prefix = f"/{self._secret}/"
        self._origin = self.url = ""
        self._prepared = False
        self._last_seen: float | None = None
        self._current: dict | None = None
        self._items: dict[str, list[int]] = {}
        self._selected: dict[str, int] = {}
        self._overrides: dict[str, dict] = {}
        self._applied_overrides: dict[str, dict] = {}
        self._page = b""
        self.backup_path: Path | None = None
        self.error = ""
        self.backend = "browser"
        self._clips = {}
        self._theme_clips = {}
        self.theme_id = getattr(cfg, "transition_color_theme", DEFAULT_THEME)
        self._previous_theme = None
        self._native_ready = False
        self._probe: dict | None = None
        self._native_owned = False
        self._audio_owned = False
        self._native_diagnostic = {}
        self._caption = None
        self._waiting_entrance = None
        self._voice = None
        self._phrase_category = "general"
        self._previous_phrase = None
        self._scene = None
        self._scene_assets = None
        self._scene_voice_started = False
        self._scene_overlay_hidden = False

    @property
    def diagnostic(self) -> dict:
        """Last native observation, without private tokens, URLs or file paths."""
        with self._lock:
            if self._scene and self._scene.current:
                return self._scene.diagnostic
            return dict(self._native_diagnostic)

    def prepare_scene_transitions(self):
        """Prepare the native entry/return backend before any replay is armed.

        Kept separate from overlay preparation: the latter is also used by
        offline tools and by the looping selection screen. Native Stingers
        require the managed Lua bridge, not a browser-source plugin.
        """
        with self._actions:
            if self._scene is not None:
                return
            kinds = self.obs.request("GetTransitionKindList").get("transitionKinds", [])
            if not isinstance(kinds, list) or "obs_stinger_transition" not in kinds:
                raise TransitionError("当前 OBS 没有可用的“插入视频”原生转场，混合转场尚未启用")
            from .native_scene_assets import StingerAssets
            from .native_scene_transition import NativeSceneTransition
            assets = StingerAssets(self.cfg)
            assets.prepare()
            self._scene_assets = assets
            self._scene = NativeSceneTransition(self.cfg, clock=lambda: self._clock())

    @property
    def scene_available(self):
        return self._scene is not None and self._scene_assets is not None

    def _verify_scene_overrides(self):
        # Native output eventually synchronizes the frontend through its Cut
        # overrides. A changed override could append a second user transition.
        # Respect that change: fail rather than writing our old value back.
        for scene, applied in self._applied_overrides.items():
            actual = self.obs.request("GetSceneSceneTransitionOverride", {"sceneName": scene})
            if any(actual.get(key) != applied.get(key) for key in ("transitionName", "transitionDuration")):
                raise TransitionError("场景转场覆盖已被更改，请停止并重新启用自动模式")

    def scene_prepare(self, kind, target_scene, guard, *, short=False):
        with self._actions:
            if not self.scene_available:
                raise TransitionError("OBS 原生转场尚未准备")
            if kind not in {"intro", "return"}:
                raise TransitionError("原生转场只用于进入回放和返回游戏")
            if short and kind != "return":
                raise TransitionError("短版墨汁转场只用于下一局开场返场")
            self._verify_scene_overrides()
            self._select_palette()
            phrase = choose_phrase(self._phrase_category, self._previous_phrase) if kind == "intro" else None
            if phrase:
                self._previous_phrase = phrase
            asset_kind = "return_short" if short else kind
            asset = self._scene_assets.assets[self.theme_id, asset_kind, phrase]
            self._scene_voice_started = self._scene_overlay_hidden = False
            self.error = ""
            try:
                return self._scene.prepare(kind, target_scene, asset, guard)
            except NativeSceneError as exc:
                raise TransitionError(str(exc)) from exc

    def scene_prepared(self, token):
        with self._actions:
            result = self._scene.prepared(token) if self._scene else False
            if self._scene and self._scene.error:
                self.error = self._scene.error
            return result

    def scene_start(self, token, guard):
        with self._actions:
            if not self._scene:
                raise TransitionError("OBS 原生转场尚未准备")
            self._verify_scene_overrides()
            try:
                self._scene.start(token, guard)
            except NativeSceneError as exc:
                raise TransitionError(str(exc)) from exc

    def _poll_scene(self, token):
        if not self._scene:
            return {}
        status = self._scene.poll(token) or {}
        if self._scene.error:
            self.error = self._scene.error
            return status
        if status.get("phase") == "playing" and not self._scene_voice_started:
            if self._voice:
                self._voice.play()
            self._scene_voice_started = True
        if status.get("cut") and not self._scene_overlay_hidden:
            # Keep the old waiting picture until the native movie is opaque.
            # Only hide scene items here: cancelling would also abort the
            # native Stinger and silence its independently playing voice.
            self._current = None
            if not self._hide_items(keep_voice=True):
                raise TransitionError(self.error)
            self._scene_overlay_hidden = True
        return status

    def scene_covered(self, token):
        with self._actions:
            return bool(self._poll_scene(token).get("cut"))

    def scene_finished(self, token):
        with self._actions:
            return self._poll_scene(token).get("phase") == "finished"

    def scene_cancel(self):
        with self._actions:
            if self._scene and not self._scene.cancel():
                self.error = self._scene.error
                return False
            return True

    @property
    def ready(self) -> bool:
        if self.backend == "native":
            with self._actions:
                if self._prepared and not self._native_ready and self._probe:
                    self._poll_probe()
                return self._prepared and self._native_ready
        with self._lock:
            return (self._prepared and self._last_seen is not None
                    and 0 <= self._clock() - self._last_seen <= self.READY_SECONDS)

    def _load_palettes(self):
        """Verify files before playback, never hash or encode inside a transition."""
        try:
            ids = (THEMES if self.cfg.transition_color_mode == "random"
                   else [self.cfg.transition_color_theme])
            self._theme_clips = {key: (load_assets() if key == DEFAULT_THEME else load_theme_assets(key))
                                 for key in ids}
            if self.theme_id not in self._theme_clips:
                self.theme_id = self.cfg.transition_color_theme
            self._clips = self._theme_clips[self.theme_id]
        except (OSError, ValueError, KeyError) as exc:
            raise TransitionError(f"原生墨汁动画不可用：{exc}") from exc

    def set_clip_context(self, clip, summary=None):
        self._phrase_category = category(clip, summary)

    def _select_palette(self):
        self.theme_id = choose_theme(self.cfg.transition_color_mode,
                                     self.cfg.transition_color_theme, self._previous_theme)
        self._previous_theme = self.theme_id
        if self.backend == "native":
            self._clips = self._theme_clips[self.theme_id]
        return dict(THEMES[self.theme_id])

    def prepare(self) -> None:
        """Create/update only our owned input, hidden in both configured scenes.

        Call only after the user enables automatic operation or opens manual selection. Loading
        is asynchronous: ready requires page contact or native decode/seek proof.
        """
        with self._actions:
            if self._prepared:
                return
            scenes = list(dict.fromkeys((self.cfg.live_scene, self.cfg.replay_scene)))
            if not all(scenes) or not self.cfg.overlay_input.strip():
                raise TransitionError("墨汁转场需要有效的实时场景、回放场景和独立源名称")
            if self.cfg.overlay_input in {self.cfg.source_name, self.cfg.media_input}:
                raise TransitionError("墨汁转场不能占用游戏或回放媒体源")

            kinds = self.obs.request("GetInputKindList", {"unversioned": True})["inputKinds"]
            inputs = self.obs.request("GetInputList")["inputs"]
            existing = next((i for i in inputs if i["inputName"] == self.cfg.overlay_input), None)
            # New hybrid setups can verify both Stingers and clip overlays with
            # the OBS media decoder, without needing a live embedded browser.
            prefer_native = self.scene_available and existing is None and "ffmpeg_source" in kinds
            if "browser_source" in kinds and not prefer_native:
                self.backend, input_kind = "browser", "browser_source"
            elif "ffmpeg_source" in kinds:
                self.backend, input_kind = "native", "ffmpeg_source"
                self._load_palettes()
            else:
                raise TransitionError("当前 OBS 未提供浏览器源或媒体源，无法播放墨汁转场")
            old_settings = {}
            if existing is not None:
                settings = self.obs.request("GetInputSettings", {"inputName": self.cfg.overlay_input})
                old_settings = settings.get("inputSettings", {})
                kind = existing.get("unversionedInputKind", existing.get("inputKind"))
                if (kind == "ffmpeg_source" and "ffmpeg_source" in kinds
                        and old_settings.get("splatreplay_owned") is True):
                    # A later OBS upgrade may add the browser plugin. Keep the
                    # existing owned native source; input kinds cannot mutate.
                    self.backend, input_kind = "native", "ffmpeg_source"
                    if not self._clips:
                        self._load_palettes()
                if kind != input_kind or old_settings.get("splatreplay_owned") is not True:
                    raise TransitionError("同名墨汁转场源不是本程序创建的兼容源，请更换转场源名称")

            cursor = self.obs.request("GetCurrentSceneTransitionCursor").get("transitionCursor")
            if (isinstance(cursor, bool) or not isinstance(cursor, (int, float))
                    or not math.isfinite(cursor) or cursor not in {0, 1}):
                raise TransitionError("OBS 当前转场尚未结束，请等画面稳定后再启用自动模式")

            transitions = self.obs.request("GetSceneTransitionList")["transitions"]
            cut = next((t["transitionName"] for t in transitions
                        if t.get("transitionKind") == "cut_transition"), None)
            if not cut:
                raise TransitionError("OBS 未提供 Cut 转场，无法保证新局立即切回")
            original = {s: self.obs.request("GetSceneSceneTransitionOverride", {"sceneName": s}) for s in scenes}
            scene_items = {s: self.obs.request("GetSceneItemList", {"sceneName": s})["sceneItems"] for s in scenes}
            video = self.obs.request("GetVideoSettings")
            width, height = video.get("baseWidth"), video.get("baseHeight")
            if (not isinstance(width, int) or not isinstance(height, int)
                    or not 16 <= width <= 16384 or not 16 <= height <= 16384):
                raise TransitionError("OBS 基础画布尺寸无效")
            self._page = (Path(__file__).parent / "assets" / "ink_transition.html").read_bytes()
            self.error = ""
            try:
                self._backup_overrides(original, cut)
                if self.backend == "browser":
                    self._start_server()
                else:
                    self._start_watchdog()
                browser_settings = {
                    "splatreplay_owned": True, "splatreplay_component": "ink_transition_v1",
                    "is_local_file": False, "url": self.url, "width": width, "height": height,
                    "fps": 60, "shutdown": False, "restart_when_active": False,
                    "reroute_audio": True,
                    "css": "html,body{background:rgba(0,0,0,0)!important;margin:0;overflow:hidden}",
                }
                if self.backend == "native":
                    # A different file starts the decoder while hidden; OBS's
                    # RESTART alone does not start an inactive media source.
                    probe_kind = next(k for k, clip in self._clips.items()
                                      if str(clip.path) != old_settings.get("local_file"))
                    clip = self._clips[probe_kind]
                    browser_settings = self._native_settings(clip, "selftest")
                    self._probe = {"clip": clip, "started": self._clock(), "last_cursor": -1,
                                   "advances": 0, "phase": "playing", "ended": 0, "last_poll": None}
                if existing is None:
                    result = self.obs.request("CreateInput", {
                        "sceneName": scenes[0], "inputName": self.cfg.overlay_input,
                        "inputKind": input_kind, "inputSettings": browser_settings,
                        "sceneItemEnabled": False,
                    })
                    scene_items[scenes[0]].append({"sourceName": self.cfg.overlay_input,
                                                 "sceneItemId": result["sceneItemId"]})
                    self._native_owned = self.backend == "native"
                    self._audio_owned = True
                else:
                    # Hide existing owned items before refreshing their page.
                    for scene, items in scene_items.items():
                        self._items[scene] = [i["sceneItemId"] for i in items
                                              if i["sourceName"] == self.cfg.overlay_input]
                    if not self._hide_items():
                        raise TransitionError(self.error)
                    self.obs.request("SetInputSettings", {"inputName": self.cfg.overlay_input,
                                     "inputSettings": browser_settings, "overlay": True})
                    self._native_owned = self.backend == "native"
                    self._audio_owned = True
                self._set_sound(False)
                self._prepare_audio_route()
                for scene in scenes:
                    ids = [i["sceneItemId"] for i in scene_items[scene]
                           if i["sourceName"] == self.cfg.overlay_input]
                    if not ids:
                        result = self.obs.request("CreateSceneItem", {"sceneName": scene,
                            "sourceName": self.cfg.overlay_input, "sceneItemEnabled": False})
                        ids = [result["sceneItemId"]]
                        scene_items[scene].append({"sourceName": self.cfg.overlay_input,
                                                  "sceneItemId": ids[0]})
                    self._items[scene], self._selected[scene] = ids, ids[-1]
                    for item_id in ids:
                        self.obs.request("SetSceneItemEnabled", {"sceneName": scene,
                                         "sceneItemId": item_id, "sceneItemEnabled": False})
                    data = {"sceneName": scene, "sceneItemId": ids[-1]}
                    self.obs.request("SetSceneItemTransform", {**data, "sceneItemTransform": {
                        "positionX": 0, "positionY": 0, "rotation": 0, "scaleX": 1, "scaleY": 1,
                        "alignment": 5,
                        "boundsType": "OBS_BOUNDS_STRETCH" if self.backend == "native" else "OBS_BOUNDS_NONE",
                        "boundsWidth": width, "boundsHeight": height,
                        "cropLeft": 0, "cropRight": 0, "cropTop": 0, "cropBottom": 0,
                    }})
                    self.obs.request("SetSceneItemBlendMode", {**data, "sceneItemBlendMode": "OBS_BLEND_NORMAL"})
                    self.obs.request("SetSceneItemIndex", {**data, "sceneItemIndex": len(scene_items[scene]) - 1})
                    # Save before issuing the mutation: an OBS timeout can mean
                    # the request succeeded despite its missing response.
                    self._overrides[scene] = original[scene]
                    self._applied_overrides[scene] = {"transitionName": cut, "transitionDuration": 50}
                    self.obs.request("SetSceneSceneTransitionOverride", {"sceneName": scene,
                                     **self._applied_overrides[scene]})
                    applied = self.obs.request("GetSceneSceneTransitionOverride", {"sceneName": scene})
                    if applied.get("transitionName") != cut:
                        raise TransitionError("场景转场设置已变化，请重新启用自动模式")
                    self._applied_overrides[scene] = applied
                if self.backend == "native":
                    self._caption = TransitionCaption(self.cfg, self.obs)
                    self._caption.prepare(self._theme_clips)
                    self._waiting_entrance = WaitingEntrance(self.cfg, self.obs, self._clock)
                    self._waiting_entrance.prepare(self._theme_clips)
                if (effective_sound_mode(self.cfg) in {"voices", "bundled", "pack"}
                        and self.cfg.transition_sound_enabled):
                    if "ffmpeg_source" not in kinds:
                        raise TransitionError("当前 OBS 未提供媒体源，无法播放本地转场语音")
                    self._voice = TransitionVoice(self.cfg, self.obs, self._clock)
                    self._voice.prepare()
                with self._lock:
                    self._prepared = True
            except Exception:
                try:
                    self.close()
                except Exception:
                    pass  # Preserve the original setup failure for its caller.
                raise

    def _backup_overrides(self, overrides: dict, cut: str) -> None:
        """Keep a human-readable recovery record before writing any override."""
        directory = self.cfg.path(self.cfg.data_dir) / "obs-backups"
        directory.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc)
        path = directory / f"scene-overrides-{now:%Y%m%dT%H%M%S}-{secrets.token_hex(4)}.json"
        record = {"schema": 1, "created_at_utc": now.isoformat(),
                  "purpose": "SplaReplay 转场覆盖原设置；程序异常退出后可在 OBS 各场景的转场覆盖中手动恢复",
                  "overlay_input": self.cfg.overlay_input, "temporary_cut_transition": cut,
                  "original_scene_overrides": overrides}
        with path.open("x", encoding="utf-8") as stream:
            json.dump(record, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        self.backup_path = path

    def _start_server(self) -> None:
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass  # The private URL/token must not be written to logs.

            def do_GET(self):
                self.respond("GET", b"")

            def do_POST(self):
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = -1
                if not 0 < length <= 2048:
                    self.send_error(400)
                    return
                self.respond("POST", self.rfile.read(length))

            def respond(self, method, body):
                status, mime, content = owner._http(method, self.path, self.headers, body)
                self.send_response(status)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                                 "style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
                self.end_headers()
                try:
                    self.wfile.write(content)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self._stop = threading.Event()
        self._secret = secrets.token_urlsafe(32)
        self._prefix = f"/{self._secret}/"
        self._server = _LocalServer(("127.0.0.1", 0), Handler)
        self._origin = f"http://127.0.0.1:{self._server.server_address[1]}"
        self.url = self._origin + self._prefix
        self._server_thread = threading.Thread(target=self._server.serve_forever,
                                               kwargs={"poll_interval": .05}, daemon=True,
                                               name="splatreplay-overlay-http")
        self._server_thread.start()
        self._start_watchdog()

    def _start_watchdog(self) -> None:
        self._stop = threading.Event()
        self._watcher = threading.Thread(target=self._watch, args=(self._stop,), daemon=True,
                                        name="splatreplay-overlay-timeout")
        self._watcher.start()

    def _http(self, method, target, headers, body=b"") -> tuple[int, str, bytes]:
        path = urlsplit(target).path
        mime = "application/json; charset=utf-8"
        if headers.get("Host") != self._origin.removeprefix("http://"):
            return 403, mime, b"{}"
        origin = headers.get("Origin")
        if origin and origin != self._origin:
            return 403, mime, b"{}"
        if method == "GET" and path == self._prefix:
            return 200, "text/html; charset=utf-8", self._page
        if method == "GET" and path == self._prefix + "state":
            with self._lock:
                self._last_seen = self._clock()
                current = self._current
                if current and current["phase"] in {"cover", "reveal", "waiting"}:
                    limit = self.WAITING_SECONDS if current["phase"] == "waiting" else self.MAX_SECONDS
                    remaining = max(0, limit - (self._clock() - current["started"]))
                    data = {"token": current["token"], "kind": current["kind"],
                            "phase": current["phase"], "remaining_ms": round(remaining * 1000),
                            "palette": current["palette"], "caption": current.get("caption"),
                            "sound": bool(self.cfg.transition_sound_enabled and
                                          effective_sound_mode(self.cfg) == "builtin"),
                            "sound_volume": float(getattr(self.cfg, "transition_sound_volume", .35))}
                else:
                    data = {"token": None, "phase": "idle"}
            return 200, mime, json.dumps(data).encode()
        if method == "POST" and path == self._prefix + "ack":
            if headers.get("Content-Type", "").split(";")[0] != "application/json" or len(body) > 2048:
                return 400, mime, b"{}"
            try:
                data = json.loads(body)
                token, phase = data["token"], data["phase"]
            except (ValueError, TypeError, KeyError):
                return 400, mime, b"{}"
            with self._lock:
                current = self._current
                limit = self.WAITING_SECONDS if current and current["phase"] == "waiting" else self.MAX_SECONDS
                if (not current or token != current["token"] or
                        self._clock() - current["started"] >= limit):
                    return 409, mime, b"{}"
                if phase == "covered" and current["phase"] == "cover":
                    current["covered"] = True
                elif phase == "finished" and current["phase"] == "reveal" and current["covered"]:
                    current["phase"] = "done"
                elif phase == "waiting" and current["phase"] == "waiting":
                    current["covered"] = True
                else:
                    return 409, mime, b"{}"
            return 200, mime, b"{}"
        return 404, mime, b"{}"

    def _native_settings(self, clip, token, *, looping=False):
        return {"splatreplay_owned": True, "splatreplay_component": "ink_transition_native_v1",
                "splatreplay_animation_token": token, "is_local_file": True,
                "local_file": str(clip.path), "looping": looping, "restart_on_activate": False,
                "clear_on_media_end": False, "close_when_inactive": False,
                "hw_decode": False, "speed_percent": 100}

    def _media_action(self, action):
        self.obs.request("TriggerMediaInputAction", {"inputName": self.cfg.overlay_input,
                         "mediaAction": f"OBS_WEBSOCKET_MEDIA_INPUT_ACTION_{action}"})

    def _prepare_audio_route(self):
        # Our dedicated effect source should reach whichever output track is used.
        tracks = {str(n): True for n in range(1, 7)}
        monitor = ("OBS_MONITORING_TYPE_MONITOR_AND_OUTPUT" if
                   getattr(self.cfg, "transition_sound_monitor", True) else "OBS_MONITORING_TYPE_NONE")
        name = {"inputName": self.cfg.overlay_input}
        self.obs.request("SetInputAudioTracks", {**name, "inputAudioTracks": tracks})
        self.obs.request("SetInputAudioMonitorType", {**name, "monitorType": monitor})
        if (self.obs.request("GetInputAudioTracks", name).get("inputAudioTracks") != tracks
                or self.obs.request("GetInputAudioMonitorType", name).get("monitorType") != monitor):
            raise TransitionError("转场音效输出或本机监听未得到确认")

    def _set_sound(self, playing: bool) -> None:
        if not self._audio_owned:
            return
        enabled = (playing and bool(getattr(self.cfg, "transition_sound_enabled", True))
                   and effective_sound_mode(self.cfg) == "builtin")
        if enabled:
            volume = float(getattr(self.cfg, "transition_sound_volume", .35))
            self.obs.request("SetInputVolume", {"inputName": self.cfg.overlay_input,
                             "inputVolumeMul": max(0., min(1., volume))})
        self.obs.request("SetInputMute", {"inputName": self.cfg.overlay_input, "inputMuted": not enabled})

    def _set_waiting_overlay_audio(self):
        # The browser synthesizes its entry cue at the requested volume.
        # Native entry cues and custom waiting tracks use separate OBS sources.
        cue = (self.backend == "browser" and self.cfg.transition_sound_enabled
               and effective_sound_mode(self.cfg) == "builtin")
        if cue:
            self.obs.request("SetInputVolume", {"inputName": self.cfg.overlay_input, "inputVolumeMul": 1.})
        self.obs.request("SetInputMute", {"inputName": self.cfg.overlay_input, "inputMuted": not cue})

    def waiting_begin(self) -> None:
        """Animate into a looping selection screen after the caller arms guard.

        This has its own fixed 600-second lifetime. Neither polling nor browser
        traffic renews that deadline; the Lua guard also owns heartbeat expiry.
        Program scene changes remain the controller's responsibility.
        """
        with self._actions:
            if not self.ready:
                raise TransitionError("墨汁选片页尚未就绪")
            if not self.cancel():
                raise TransitionError(self.error)
            try:
                token = secrets.token_urlsafe(24)
                palette = self._select_palette()
                current = {"token": token, "kind": "waiting", "phase": "waiting", "covered": False,
                           "palette": palette,
                           "started": self._clock(), "hidden": False, "last_poll": self._clock(),
                           "last_cursor": -1, "advances": 0, "start_seen": False, "startup_restarts": 0,
                           "last_progress": self._clock()}
                if self.backend == "native":
                    current["clip"] = self._clips["waiting"]
                    self._set_waiting_overlay_audio()
                    self.obs.request("SetInputSettings", {"inputName": self.cfg.overlay_input,
                                     "inputSettings": self._native_settings(current["clip"], token, looping=True),
                                     "overlay": True})
                for scene, applied in self._applied_overrides.items():
                    actual = self.obs.request("GetSceneSceneTransitionOverride", {"sceneName": scene})
                    if any(actual.get(k) != applied.get(k) for k in ("transitionName", "transitionDuration")):
                        raise TransitionError("场景转场已被更改，已停止墨汁选片页")
                for scene, item_id in self._selected.items():
                    items = self.obs.request("GetSceneItemList", {"sceneName": scene})["sceneItems"]
                    if not any(i.get("sceneItemId") == item_id and i.get("sourceName") == self.cfg.overlay_input
                               for i in items):
                        raise TransitionError("墨汁选片场景项已变化")
                    self.obs.request("SetSceneItemIndex", {"sceneName": scene, "sceneItemId": item_id,
                                     "sceneItemIndex": len(items) - 1})
                    self.obs.request("SetSceneItemEnabled", {"sceneName": scene, "sceneItemId": item_id,
                                     "sceneItemEnabled": self.backend == "browser"})
                if self.backend == "native":
                    self._waiting_entrance.begin(self.theme_id)
                else:
                    self._set_waiting_overlay_audio()
                with self._lock:
                    self._current = current
                    self.error = ""
                if self.backend == "native":
                    self._media_action("RESTART")
                if self._voice:
                    # One cue belongs to this entrance token. The waiting
                    # movie may loop for minutes without replaying the cue.
                    self._voice.play()
            except Exception:
                self.cancel()
                raise

    @property
    def waiting_ready(self) -> bool:
        self._expire()
        with self._actions:
            current = self._current
            if not current or current["phase"] != "waiting":
                return False
            now = self._clock()
            if self.backend == "browser":
                return bool(current["covered"] and self._last_seen is not None and now - self._last_seen <= .5)
            if now - current["last_poll"] < self.NATIVE_POLL_INTERVAL:
                return current["covered"]
            current["last_poll"] = now
            try:
                entrance_ready = current["covered"] or self._waiting_entrance.ready
                state, cursor = self._media_status(current["clip"], current["token"], looping=True,
                                                   opening=not current["covered"])
                if not current["covered"] and now - current["started"] >= self.WAITING_READY_SECONDS:
                    raise TransitionError("墨汁选片页启动超时")
                if state == "OBS_MEDIA_STATE_PLAYING":
                    if not current["start_seen"]:
                        if cursor <= self.NATIVE_START_CURSOR_MAX_MS:
                            current.update(start_seen=True, last_cursor=cursor, advances=0, last_progress=now)
                        else:
                            self._retry_native_start(current)
                        return False
                    if cursor > current["last_cursor"] or (current["covered"] and cursor < current["last_cursor"]):
                        current["advances"] += 1
                        current["last_progress"] = now
                    elif cursor < current["last_cursor"]:
                        current.update(start_seen=cursor <= self.NATIVE_START_CURSOR_MAX_MS, advances=0)
                    current["last_cursor"] = cursor
                    if current["advances"] >= 2 and entrance_ready:
                        if not current["covered"]:
                            if "shown_at" not in current:
                                for scene, item_id in self._selected.items():
                                    self.obs.request("SetSceneItemEnabled", {"sceneName": scene,
                                        "sceneItemId": item_id, "sceneItemEnabled": True})
                                current["shown_at"] = now
                            # A hidden ffmpeg source only uploads its texture
                            # on activation. Keep the opaque entrance above it
                            # for two video ticks instead of revealing a blank.
                            elif now-current["shown_at"] >= .1:
                                self._waiting_entrance.hide()
                                current["covered"] = True
                    if now - current["last_progress"] > 2:
                        raise TransitionError("墨汁选片页停止推进")
                elif state in {"OBS_MEDIA_STATE_STOPPED", "OBS_MEDIA_STATE_ENDED"} and not current["covered"]:
                    self._retry_native_start(current)
                elif current["covered"] or state == "OBS_MEDIA_STATE_PAUSED":
                    raise TransitionError("墨汁选片页播放中断")
                else:
                    current.update(start_seen=False, last_cursor=-1, advances=0)
                return current["covered"]
            except Exception as exc:
                self.cancel()
                self.error = str(exc)
                return False

    def waiting_cancel(self) -> bool:
        return self.cancel()

    def _media_status(self, clip, token, *, looping=False, opening=False):
        settings = self.obs.request("GetInputSettings", {"inputName": self.cfg.overlay_input})["inputSettings"]
        if (settings.get("splatreplay_owned") is not True
                or settings.get("local_file") != str(clip.path)
                or settings.get("splatreplay_animation_token") != token
                or settings.get("looping") is not looping
                or settings.get("clear_on_media_end") is not False
                or settings.get("restart_on_activate") is not False
                or settings.get("close_when_inactive") is not False
                or settings.get("is_local_file") is not True
                or settings.get("speed_percent") != 100):
            raise TransitionError("墨汁媒体设置已变化，已停止转场")
        status = self.obs.request("GetMediaInputStatus", {"inputName": self.cfg.overlay_input})
        state = status.get("mediaState")
        if state == "OBS_MEDIA_STATE_ERROR":
            raise TransitionError("OBS 无法解码原生墨汁动画")
        cursor, duration = status.get("mediaCursor"), status.get("mediaDuration")
        if (opening and state == "OBS_MEDIA_STATE_PLAYING"
                and duration == self.NATIVE_UNKNOWN_DURATION_MS):
            # OBS can briefly publish FFmpeg's AV_NOPTS_VALUE/1000 at
            # startup. It is not duration or progress evidence; keep the
            # original deadline and require the normal fresh decoder proof.
            return "OBS_MEDIA_STATE_OPENING", None
        if (state == "OBS_MEDIA_STATE_PLAYING"
                and (cursor is None or duration is None or duration == 0)):
            # FFmpeg may announce PLAYING before its decoder publishes metadata.
            # Treat that as still opening; only the existing bounded deadline
            # may end this wait, and it never counts as progress or cover proof.
            return "OBS_MEDIA_STATE_OPENING", None
        if state in {"OBS_MEDIA_STATE_PLAYING", "OBS_MEDIA_STATE_PAUSED"}:
            if (isinstance(cursor, bool) or not isinstance(cursor, (int, float))
                    or not math.isfinite(cursor) or cursor < 0
                    or isinstance(duration, bool) or not isinstance(duration, (int, float))
                    or not math.isfinite(duration) or duration <= 0):
                raise TransitionError("原生墨汁动画时长或播放位置异常")
            if abs(duration - clip.duration_ms) > 120:
                # Settings/token update synchronously; the decoder changes on
                # a later video tick. A previous packaged waiting movie has a
                # different duration. Only before confirmed new progress may
                # that specific old metadata be treated as still opening.
                old_packaged_duration = any(abs(duration - other.duration_ms) <= 120
                                             for other in self._clips.values())
                if opening and state == "OBS_MEDIA_STATE_PLAYING" and old_packaged_duration:
                    return "OBS_MEDIA_STATE_OPENING", None
                raise TransitionError("原生墨汁动画时长或播放位置异常")
        # obs-websocket returns null cursor/duration for ENDED and STOPPED.
        return state, cursor

    def _poll_probe(self):
        probe = self._probe
        if (not probe or (probe["last_poll"] is not None
                          and self._clock() - probe["last_poll"] < self.NATIVE_POLL_INTERVAL)):
            return
        probe["last_poll"] = self._clock()
        try:
            if self._clock() - probe["started"] >= 5.5:
                raise TransitionError("原生墨汁动画自检超时，请检查媒体源解码")
            state, cursor = self._media_status(probe["clip"], "selftest",
                                               opening=probe["phase"] == "playing" and probe["advances"] < 2)
            if probe["phase"] == "playing" and state == "OBS_MEDIA_STATE_PLAYING":
                if cursor > 0 and cursor > probe["last_cursor"]:
                    probe["advances"] += 1
                probe["last_cursor"] = cursor
                if probe["advances"] >= 2:
                    self.obs.request("SetMediaInputCursor", {"inputName": self.cfg.overlay_input,
                                     "mediaCursor": probe["clip"].opaque_last_ms})
                    probe["phase"] = "ending"
            elif probe["phase"] == "playing" and state in {"OBS_MEDIA_STATE_OPENING", "OBS_MEDIA_STATE_BUFFERING"}:
                probe.update(last_cursor=-1, advances=0)
            elif probe["phase"] == "ending" and state == "OBS_MEDIA_STATE_ENDED":
                probe["ended"] += 1
                if probe["ended"] >= 2:
                    self._media_action("STOP")
                    self._native_ready, self._probe, self.error = True, None, ""
        except Exception as exc:
            self._probe = None
            self.cancel()
            self.error = str(exc)

    def _poll_native(self, token):
        current = self._current
        if (not current or current["token"] != token or current["phase"] == "done"
                or (current.get("last_poll") is not None
                    and self._clock() - current["last_poll"] < self.NATIVE_POLL_INTERVAL)):
            return
        current["last_poll"] = self._clock()
        clip = current["clip"]
        try:
            state, cursor = self._media_status(clip, token,
                opening=current["phase"] == "cover" and current["advances"] < 2 and not current["pause_requested"])
            self._native_diagnostic = {
                "backend": self.backend, "kind": current["kind"], "phase": current["phase"],
                "state": state, "cursor_ms": cursor,
                "elapsed_seconds": round(self._clock() - current["started"], 3),
                "restarts": current["startup_restarts"], "advances": current["advances"],
                "start_seen": current["start_seen"],
            }
            if current["phase"] == "cover":
                if state == "OBS_MEDIA_STATE_PLAYING" and not current["pause_requested"]:
                    # RESTART is queued by libobs, and STOP's decoder callback
                    # can arrive after it. Neither settings' new token nor a
                    # stale PLAYING cursor proves this generation has started.
                    if not current["start_seen"]:
                        if cursor <= self.NATIVE_START_CURSOR_MAX_MS:
                            current.update(start_seen=True, last_cursor=cursor, advances=0)
                        else:
                            self._retry_native_start(current)
                        return
                    if cursor < current["last_cursor"]:
                        # A deferred restart/file update reset the timeline.
                        # Discard progress across that boundary entirely.
                        current.update(start_seen=cursor <= self.NATIVE_START_CURSOR_MAX_MS,
                                       last_cursor=cursor, advances=0)
                        return
                    if cursor > current["last_cursor"]:
                        current["advances"] += 1
                    current["last_cursor"] = cursor
                    if cursor >= clip.opaque_start_ms and self._caption and current.get("caption"):
                        self._caption.show()
                    if cursor > clip.opaque_last_ms:
                        raise TransitionError("墨汁动画错过完整遮盖区间")
                    if cursor >= current["pause_at_ms"] and current["advances"] >= 2:
                        self._media_action("PAUSE")
                        current["pause_requested"] = True
                elif state == "OBS_MEDIA_STATE_PAUSED" and current["pause_requested"]:
                    if current["pause_at_ms"] <= cursor <= clip.opaque_last_ms and current["advances"] >= 2:
                        current["covered"] = True
                    else:
                        raise TransitionError("墨汁动画未停在完整遮盖画面")
                elif state in {"OBS_MEDIA_STATE_ENDED", "OBS_MEDIA_STATE_STOPPED"}:
                    if current["advances"] < 2 and not current["pause_requested"]:
                        self._retry_native_start(current)
                        return
                    raise TransitionError("墨汁动画在已确认播放推进后停止")
                elif current["pause_requested"]:
                    raise TransitionError("墨汁动画暂停状态已变化")
                else:
                    # OPENING/BUFFERING (including incomplete metadata) may
                    # straddle a deferred decoder replacement. Progress before
                    # that gap cannot prove the new decoder's cover frame.
                    current.update(start_seen=False, last_cursor=-1, advances=0)
            elif current["phase"] == "reveal":
                if state == "OBS_MEDIA_STATE_ENDED" and current["advances"] >= 2:
                    current["ended"] += 1
                    if current["ended"] >= 2:
                        current["phase"] = "done"
                elif state == "OBS_MEDIA_STATE_PLAYING":
                    current["ended"] = 0
                elif state in {"OBS_MEDIA_STATE_STOPPED", "OBS_MEDIA_STATE_PAUSED"}:
                    raise TransitionError("墨汁揭幕动画意外停止")
        except Exception as exc:
            self.cancel()
            self.error = str(exc)

    def _retry_native_start(self, current):
        """One state-triggered retry, never a new token or a new deadline.

        OBS 32 queues media actions before deferred settings updates. Its media
        thread may report an old stop after RESTART. Only before proven progress
        may that terminal state be corrected; later stops remain hard failures.
        """
        current.update(start_seen=False, last_cursor=-1, advances=0, covered=False)
        if current["startup_restarts"] < self.NATIVE_START_RESTARTS:
            current["startup_restarts"] += 1
            self._media_action("RESTART")
        self._native_diagnostic.update(restarts=current["startup_restarts"], advances=0, start_seen=False)

    def begin(self, kind: str) -> str:
        if kind not in self.KINDS:
            raise ValueError("未知墨汁转场类型")
        with self._actions:
            if not self.ready:
                raise TransitionError("墨汁转场尚未就绪或已失去响应")
            if not self.cancel():
                raise TransitionError(self.error)
            try:
                token = secrets.token_urlsafe(24)
                palette = self._select_palette()
                phrase = choose_phrase(self._phrase_category, self._previous_phrase) if kind != "return" else None
                if phrase:
                    self._previous_phrase = phrase
                    if self._caption:
                        self._caption.select(self.theme_id, phrase)
                started = self._clock()
                if self.backend == "native":
                    clip = self._clips[kind]
                    # Decoder audio can be submitted before the first video poll.
                    # Unmute this authorized, freshly cancelled source before
                    # loading so the short cue cannot be consumed while muted.
                    self._set_sound(True)
                    self.obs.request("SetInputSettings", {"inputName": self.cfg.overlay_input,
                                     "inputSettings": self._native_settings(clip, token), "overlay": True})
                    # cancel() already hid/stopped the previous generation.
                    # A changed file auto-starts on the video thread. Issuing a
                    # second STOP here races that new decoder and its RESTART.
                for scene, applied in self._applied_overrides.items():
                    current = self.obs.request("GetSceneSceneTransitionOverride", {"sceneName": scene})
                    if any(current.get(k) != applied.get(k) for k in ("transitionName", "transitionDuration")):
                        raise TransitionError("场景转场已被更改，已停止墨汁转场；请重新启用自动模式")
                for scene, item_id in self._selected.items():
                    # A user may have inserted a source since prepare().
                    items = self.obs.request("GetSceneItemList", {"sceneName": scene})["sceneItems"]
                    if not any(i.get("sceneItemId") == item_id and
                               i.get("sourceName") == self.cfg.overlay_input for i in items):
                        raise TransitionError("墨汁转场场景项已变化，请重新启用自动模式")
                    self.obs.request("SetSceneItemIndex", {"sceneName": scene, "sceneItemId": item_id,
                                     "sceneItemIndex": len(items) - 1})
                    self.obs.request("SetSceneItemEnabled", {"sceneName": scene, "sceneItemId": item_id,
                                     "sceneItemEnabled": True})
                with self._lock:
                    self._current = {"token": token, "kind": kind, "phase": "cover",
                                     "palette": palette, "caption": phrase,
                                     "covered": False, "started": started, "hidden": False}
                    if self.backend == "native":
                        pause_at_ms = clip.cover_ready_ms
                        if self.cfg.transition_sound_enabled and effective_sound_mode(self.cfg) == "builtin":
                            pause_at_ms = max(pause_at_ms, self.BUILTIN_AUDIO_HOLD_MS)
                        self._current.update(clip=clip, last_cursor=-1, advances=0, last_poll=None,
                                             pause_at_ms=pause_at_ms, pause_requested=False, ended=0, start_seen=False,
                                             startup_restarts=0, sound_started=False)
                        self._native_diagnostic = {"backend": "native", "kind": kind, "phase": "cover",
                                                   "state": "starting", "cursor_ms": None,
                                                   "elapsed_seconds": 0, "restarts": 0, "advances": 0,
                                                   "start_seen": False}
                    self.error = ""
                if self.backend == "native":
                    self._media_action("RESTART")
                    # A controller may poll covered() in this very same tick.
                    # Start the ordinary polling cadence at dispatch, so an
                    # unchanged pre-command STOPPED value cannot consume the
                    # sole recovery restart in the same libobs action batch.
                    self._current["last_poll"] = self._clock()
                else:
                    self._set_sound(True)
                if self._voice:
                    self._voice.play()
                return token
            except Exception:
                self.cancel()
                raise

    def covered(self, token: str) -> bool:
        self._expire()
        if self.backend == "native":
            with self._actions:
                self._poll_native(token)
                current = self._current
                return bool(current and current["token"] == token and current["covered"]
                            and current["phase"] == "cover"
                            and self._clock() - current["started"] < self.COVER_VALID_SECONDS)
        with self._lock:
            current = self._current
            return bool(current and token == current["token"] and current["covered"]
                        and current["phase"] in {"cover", "reveal"}
                        and self._clock() - current["started"] < self.COVER_VALID_SECONDS
                        and self._last_seen is not None and self._clock() - self._last_seen <= .5)

    def reveal(self, token: str) -> bool:
        if self.backend == "native":
            with self._actions:
                if not self.covered(token):
                    return False
                current = self._current
                try:
                    # Same decoder/file and an identical opaque seek target:
                    # pause/seek/play never calls obs_source_output_video(NULL).
                    if self._caption:
                        self._caption.hide()
                    self.obs.request("SetMediaInputCursor", {"inputName": self.cfg.overlay_input,
                                     "mediaCursor": current["clip"].opaque_last_ms})
                    self._media_action("PLAY")
                    current["phase"] = "reveal"
                    current["last_poll"] = self._clock()
                    return True
                except Exception as exc:
                    self.cancel()
                    self.error = str(exc)
                    return False
        # Stop authorizing scene/media changes before the browser's independent
        # transparency deadline, and reject a cover ACK after contact is lost.
        if not self.covered(token):
            return False
        with self._lock:
            current = self._current
            if not current or token != current["token"] or not current["covered"]:
                return False
            if current["phase"] not in {"cover", "reveal"}:
                return False
            current["phase"] = "reveal"
            return True

    def finished(self, token: str) -> bool:
        self._expire()
        with self._actions:
            if self.backend == "native":
                self._poll_native(token)
            with self._lock:
                current = self._current
                finished = bool(current and token == current["token"] and current["phase"] == "done")
            # The revealed frame is already transparent. Let the short audio
            # source drain its bounded mixer tail before controller cleanup
            # mutes it; fast return animations otherwise truncate a spoken cue.
            if finished and self._voice and self._voice.current:
                return False
            if finished and not current["hidden"]:
                if not self._hide_items():
                    return False
                current["hidden"] = True
            return finished

    def _expire(self) -> None:
        with self._actions:
            with self._lock:
                current = self._current
                limit = self.WAITING_SECONDS if current and current["phase"] == "waiting" else self.MAX_SECONDS
                if current and current["phase"] == "waiting" and not current["covered"]:
                    limit = self.WAITING_READY_SECONDS
                expired = (current and current["phase"] in {"cover", "reveal", "waiting"}
                           and self._clock() - current["started"] >= limit)
                if expired:
                    self._current = None
            if expired:
                if self._hide_items():
                    self.error = "选片等待超时，已清除覆盖" if current["phase"] == "waiting" else "墨汁转场超时，已清除覆盖"
            elif self._voice and self._voice.current:
                try:
                    self._voice.tick()
                except Exception as exc:
                    self.cancel()
                    self.error = str(exc)

    def _watch(self, stop) -> None:
        # Unlike the HTTP handlers, this worker may issue OBS cleanup requests.
        # OBSClient supports concurrent requests; _actions serializes our writes.
        while not stop.wait(.05):
            self._expire()

    def _hide_items(self, *, keep_voice=False) -> bool:
        hidden = True
        if self._voice and not keep_voice:
            try:
                self._voice.hide()
            except Exception:
                hidden = False
        if self._waiting_entrance:
            try:
                self._waiting_entrance.hide()
            except Exception:
                hidden = False
        if self._caption:
            try:
                self._caption.hide()
            except Exception:
                hidden = False
        if self._audio_owned:
            try:
                self._set_sound(False)
            except Exception:
                hidden = False
        for scene, ids in self._items.items():
            for item_id in ids:
                try:
                    self.obs.request("SetSceneItemEnabled", {"sceneName": scene, "sceneItemId": item_id,
                                     "sceneItemEnabled": False})
                except Exception:
                    # Continue hiding the other scene even if this one was removed
                    # or the connection failed. The page also expires independently.
                    hidden = False
        if self.backend == "native" and self._native_owned:
            try:
                self._media_action("STOP")
            except Exception:
                # Successful scene hides are sufficient; a failed STOP cannot
                # expose a frame. A later begin always issues STOP again.
                pass
        self.error = "" if hidden else "无法确认墨汁覆盖已隐藏；请保留独立回退保护"
        return hidden

    def cancel(self) -> bool:
        """Clear the token immediately; False means some OBS hides were unconfirmed.

        On False the controller must retain the Lua recovery payload. The page's
        own transparency deadline remains active. A later successful cancel
        clears any earlier cleanup error.
        """
        with self._actions:
            native_hidden = self.scene_cancel()
            native_error = self.error if not native_hidden else ""
            with self._lock:
                self._current = None
            hidden = self._hide_items()
            if native_error:
                self.error = native_error
            return native_hidden and hidden

    def close(self, *, restore_overrides: bool = True) -> bool:
        with self._actions:
            hidden = self.cancel()  # Hide before shutting down the page's control channel.
            with self._lock:
                self._prepared = False
                self._last_seen = None
                self._native_ready = False
                self._probe = None
            self._stop.set()
            for scene, previous in self._overrides.items() if restore_overrides and hidden else ():
                try:
                    current = self.obs.request("GetSceneSceneTransitionOverride", {"sceneName": scene})
                    applied = self._applied_overrides.get(scene, {})
                    keys = ("transitionName", "transitionDuration")
                    if all(current.get(k) == applied.get(k) for k in keys):
                        self.obs.request("SetSceneSceneTransitionOverride", {"sceneName": scene,
                                         **{k: previous.get(k) for k in keys}})
                except Exception:
                    self.error = "无法恢复场景原转场设置，请在 OBS 检查场景转场覆盖"
            self._overrides.clear()
            self._applied_overrides.clear()
            if self._server is not None:
                self._server.shutdown()
                self._server.server_close()
                self._server = None
            # The timeout worker may be waiting on _actions; do not join it
            # while holding this lock. It is a daemon and sees _stop next.
            if self._server_thread is not None:
                self._server_thread.join(timeout=.5)
                self._server_thread = None
            self._items.clear()
            self._selected.clear()
            self._native_owned = False
            self._audio_owned = False
            if hidden:
                self._scene = self._scene_assets = None
            return hidden
