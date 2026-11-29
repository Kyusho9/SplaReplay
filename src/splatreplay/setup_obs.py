"""Explicit OBS setup through public requests; never starts an output."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from .file_locks import lock_file, obs_port_lock_path, open_lock, unlock_file

from .config import DEFAULT_RECORDING_DIR
from .obs import inspect_obs
from contextlib import contextmanager
import copy
import hashlib
import math
import os
from pathlib import Path
import shutil
import time

from .obs import OBSError, screenshot
from .audio_sources import live_audio_error



def create_test_scene(client, cfg) -> dict:
    before = inspect_obs(client)
    if before["stream_active"]:
        raise ValueError("正在直播，拒绝创建联动测试对象；请先停止直播")
    if not cfg.source_name or cfg.source_name not in {i["inputName"] for i in before["inputs"]}:
        raise ValueError("请先选择实际存在的原始游戏/测试录像源")
    tag = uuid.uuid4().hex[:8]
    scene, media = f"SplatReplay-Test-{tag}", f"SplatReplay-Media-{tag}"
    directory = cfg.path(cfg.data_dir) / "obs-backups"
    directory.mkdir(parents=True, exist_ok=True)
    manifest = {"created_at": datetime.now(timezone.utc).isoformat(), "before": before,
                "created_scene": scene, "created_input": media, "source_name": cfg.source_name,
                "operations_completed": [], "note": "仅新增独立对象；未修改原场景/音轨/输出设置。回退请删除这两个新增对象。"}
    path = directory / f"test-{tag}.json"

    def save():
        path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    save()
    client.request("CreateScene", {"sceneName": scene})
    manifest["operations_completed"].append("CreateScene")
    save()
    # Keep the original input referenced in the replay scene behind the opaque
    # media image. Actual device activity still requires a moving-source test.
    client.request("CreateSceneItem", {"sceneName": scene, "sourceName": cfg.source_name, "sceneItemEnabled": True})
    manifest["operations_completed"].append("CreateSceneItem")
    save()
    result = client.request("CreateInput", {"sceneName": scene, "inputName": media, "inputKind": "ffmpeg_source",
                                           "inputSettings": {"is_local_file": True, "local_file": "", "looping": False,
                                                             "close_when_inactive": False, "restart_on_activate": False},
                                           "sceneItemEnabled": True})
    manifest["operations_completed"].append("CreateInput")
    save()
    video = before["video"]
    client.request("SetSceneItemTransform", {"sceneName": scene, "sceneItemId": result["sceneItemId"],
                                             "sceneItemTransform": {"positionX": 0, "positionY": 0,
                                                "boundsType": "OBS_BOUNDS_SCALE_INNER", "boundsAlignment": 0,
                                                "boundsWidth": video["baseWidth"], "boundsHeight": video["baseHeight"]}})
    client.request("SetInputAudioMonitorType", {"inputName": media, "monitorType": "OBS_MONITORING_TYPE_NONE"})
    manifest["operations_completed"].append("SetSceneItemTransform/SetInputAudioMonitorType")
    save()
    return {"replay_scene": scene, "media_input": media, "backup": str(path),
            "live_scene": before["current_scene"], "note": "未切换当前场景；请在配置中填入新名称，并实测固定源更新和音轨。"}

# First-run setup uses only the public OBS protocol. No frontend config files
# are edited and no request here starts streaming, recording or changes scenes.


@contextmanager
def _setup_lock(cfg):
    path = obs_port_lock_path(cfg.obs_port)
    with open_lock(path) as handle:
        try:
            lock_file(handle, blocking=False)
        except BlockingIOError as exc:
            raise ValueError("请先停止并断开回放助手，再运行配置向导") from exc
        try:
            yield
        finally:
            unlock_file(handle)


def _check(label, ok, detail, manual=False):
    return {"label": label, "ok": bool(ok), "detail": detail, "manual": manual}


def _profile(client, category, name):
    value = client.request("GetProfileParameter", {"parameterCategory": category, "parameterName": name})
    return value.get("parameterValue") if value.get("parameterValue") is not None else value.get("defaultParameterValue")


def _buffer_preferences(client):
    mode = _profile(client, "Output", "Mode")
    if mode not in {"Simple", "Advanced"}:
        raise ValueError("OBS 输出模式无法确认，请先在 OBS 保存一次输出设置")
    category = "SimpleOutput" if mode == "Simple" else "AdvOut"
    return category, _profile(client, category, "RecRB"), _profile(client, category, "RecRBTime")


def _buffer_matches(enabled, seconds, expected):
    try:
        return str(enabled).lower() in {"true", "1"} and abs(float(seconds)-expected) < .001
    except (ValueError, TypeError):
        return False


def _idle(client):
    for request, label in (("GetStreamStatus", "直播"), ("GetRecordStatus", "普通录制"),
                           ("GetReplayBufferStatus", "回放缓冲")):
        try:
            value = client.request(request).get("outputActive")
        except OBSError as error:
            if request == "GetReplayBufferStatus" and error.code == 604:
                continue
            raise
        if value is not False:
            raise ValueError(f"OBS 的{label}正在运行或状态不明；请停止后再自动准备，当前输出未改动")


def sync_buffer_settings(client, cfg, available, *, change=None, previous=None, rollback_failed=None):
    """Read the active output mode on every preparation; never restart an encoder to apply preferences."""
    if "GetProfileParameter" not in available:
        return None  # Only installations without readback may use manual verification.
    category, enabled, seconds = _buffer_preferences(client)
    if _buffer_matches(enabled, seconds, cfg.buffer_seconds):
        return True
    if not cfg.sync_obs_buffer or "SetProfileParameter" not in available:
        return False
    if cfg.buffer_seconds != int(cfg.buffer_seconds):
        raise ValueError("OBS 回放缓存使用整数秒，请先选择整数秒数")
    original = {"RecRB": enabled, "RecRBTime": seconds}
    desired = {"RecRB": "true", "RecRBTime": str(int(cfg.buffer_seconds))}
    if previous:
        previous({"category": category, **original})
    write = change or client.request
    applied = []
    def set_value(key, value):
        _idle(client)
        if _buffer_preferences(client)[0] != category:
            raise ValueError("OBS 输出模式已改变，请重新同步缓存")
        write("SetProfileParameter", {"parameterCategory": category, "parameterName": key, "parameterValue": value})
    try:
        for key, value in desired.items():
            if (str(original[key]).lower() in {"true", "1"} if key == "RecRB" else str(original[key]) == value):
                continue
            applied.append(key)  # A timeout may arrive after OBS committed the write.
            set_value(key, value)
        current, on, duration = _buffer_preferences(client)
        if current != category or not _buffer_matches(on, duration, cfg.buffer_seconds):
            raise ValueError("回放缓冲设置读回不一致")
    except Exception:
        for key in reversed(applied):
            try:
                if _profile(client, category, key) == desired[key]:
                    set_value(key, original[key])
            except (OBSError, ValueError):
                if rollback_failed:
                    rollback_failed()
        raise
    return True


def _scene_contains(client, scene, source, seen=None):
    seen = set() if seen is None else seen
    if scene in seen or len(seen) > 20:
        return False
    seen.add(scene)
    items = client.request("GetSceneItemList", {"sceneName": scene}).get("sceneItems", [])
    groups = set()
    def contains(items):
        for item in items:
            if not item.get("sceneItemEnabled"):
                continue
            name = item.get("sourceName")
            if name == source:
                return True
            if item.get("isGroup"):
                if name in groups or len(groups) >= 20:
                    continue
                groups.add(name)
                group = client.request("GetGroupSceneItemList", {"sceneName": name}).get("sceneItems", [])
                if contains(group):
                    return True
            elif item.get("sourceType") == "OBS_SOURCE_TYPE_SCENE" and _scene_contains(client, name, source, seen):
                return True
        return False
    return contains(items)


def discover_setup(client, cfg):
    """Read-only inventory and suggestions; never guesses a capture device ID."""
    inventory = inspect_obs(client)
    options, audio = [], []
    audio_kinds = {"coreaudio_input_capture", "coreaudio_output_capture", "wasapi_input_capture",
                   "wasapi_output_capture", "pulse_input_capture", "pulse_output_capture", "alsa_input_capture"}
    for row in inventory["inputs"]:
        name, kind = row["inputName"], row.get("unversionedInputKind", row["inputKind"])
        if kind not in audio_kinds and name not in {cfg.media_input, cfg.overlay_input} and not name.startswith("SplaReplay "):
            options.append({"name": name, "label": name, "kind": kind, "uuid": row.get("inputUuid", "")})
        live_candidate = name not in {cfg.media_input, cfg.overlay_input} and not name.startswith("SplaReplay ")
        if live_candidate and (name == cfg.source_name or
                (kind in audio_kinds and any(word in name.lower() for word in ("game", "游戏", "采集卡", "capture")))):
            audio.append(name)
    source = cfg.source_name if any(x["name"] == cfg.source_name for x in options) else (
        options[0]["name"] if len(options) == 1 else "")
    if source and source not in audio:
        audio.insert(0, source)
    audio_error = live_audio_error(cfg.live_audio_inputs, cfg.media_input, inventory["inputs"])
    warnings = ([] if source else ["请选择带有游戏画面的采集卡或录像源"])
    if audio_error:
        warnings.append(audio_error)
    return {"inventory": inventory, "source_options": options, "suggested_source": source,
            "suggested_live_scene": cfg.live_scene if cfg.live_scene in inventory["scenes"] else inventory["current_scene"],
            "suggested_audio": list(cfg.live_audio_inputs) or audio,
            "checks": [_check("OBS 连接", True, "连接成功；尚未改变场景或输出")],
            "warnings": warnings}


def _unique_name(base, used):
    name, number = base, 2
    while name in used:
        name, number = f"{base} {number}", number+1
    return name


def _recover_setup_scene(client, cfg, directory, scenes):
    """Resume a partial preparation only when OBS confirms the same object."""
    candidates = sorted(directory.glob("setup-*.json"), key=lambda path: path.stat().st_mtime, reverse=True)[:64]
    current = None
    for path in candidates:
        try:
            if path.stat().st_size > 1024*1024:
                continue
            previous = json.loads(path.read_text(encoding="utf-8"))
            if (previous.get("completed") or previous.get("obs_endpoint") != [cfg.obs_host, cfg.obs_port]
                    or previous.get("source_name") != cfg.source_name or previous.get("live_scene") != cfg.live_scene):
                continue
            for operation in previous.get("operations", []):
                if operation.get("request") != "CreateScene":
                    continue
                name = operation.get("data", {}).get("sceneName")
                if name not in scenes or name == cfg.live_scene:
                    continue
                if operation.get("status") != "confirmed" or not operation.get("scene_uuid"):
                    raise ValueError(f"上次准备已留下场景「{name}」，但创建回执不完整；请在设置中选择它作为回放场景后重试，不会重复创建")
                if current is None:
                    current = {row["sceneName"]: row.get("sceneUuid") for row in
                               client.request("GetSceneList")["scenes"]}
                if current.get(name) == operation["scene_uuid"]:
                    return name
        except (OSError, json.JSONDecodeError, TypeError, AttributeError):
            continue
    return ""


def _lua_string(text):
    # Lua decimal byte escapes avoid quote/newline/long-bracket injection and
    # preserve UTF-8 source names without depending on a JSON library.
    return '"' + ''.join(f"\\{byte:03d}" for byte in text.encode("utf-8")) + '"'


def write_configured_guard(cfg):
    """Install a portable managed script and its current machine's data file.

    OBS only needs the generated Lua once. Its sidecar is JSON data and is
    refreshed while idle; the script resolves its heartbeat from its own path.
    """
    repository = Path(__file__).resolve().parents[2] / "obs" / "splatreplay_guard.lua"
    source = repository if repository.is_file() else Path(__file__).parent / "assets" / "splatreplay_guard.lua"
    values = {"version": 1, "heartbeat_relative": "../heartbeat.json",
              "live_scene": cfg.live_scene, "replay_scene": cfg.replay_scene,
              "media_input": cfg.media_input, "overlay_input": cfg.overlay_input,
              "audio_sources": "\n".join(dict.fromkeys([*cfg.live_audio_inputs, cfg.media_input])),
              "heartbeat_timeout": 3, "hard_limit": math.ceil(cfg.replay_session_seconds)}
    values["revision"] = hashlib.sha256(json.dumps(values, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]
    directory = cfg.path(cfg.data_dir).resolve() / "setup"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "SplaReplay-自动配置守护.lua"
    config_path = directory / "SplaReplay-守护配置.json"
    header = ("-- Managed SplaReplay setup. No passwords are included.\n"
              "function splatreplay_managed_config_path()\n"
              "    return script_path() .. "+_lua_string(config_path.name)+"\nend\n")
    payloads = {path: header+source.read_text(encoding="utf-8"),
                config_path: json.dumps(values, ensure_ascii=False, indent=2)+"\n"}
    for destination, payload in payloads.items():
        if not destination.exists() or destination.read_text(encoding="utf-8") != payload:
            temporary = destination.with_suffix(".tmp")
            with temporary.open("w", encoding="utf-8") as handle:
                os.chmod(temporary, 0o600)
                handle.write(payload)
            temporary.replace(destination)
    return path


def _install_builtin_profile(cfg):
    """Seed absent calibration only; preserve every user-selected profile."""
    if cfg.path(cfg.calibration_path).exists():
        return False
    from .vision import BUILTIN_MODEL
    digest = hashlib.sha256(BUILTIN_MODEL.read_bytes()).hexdigest()[:12]
    destination = cfg.path(cfg.data_dir).resolve() / "setup" / f"识别模型-{digest}.npz"
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.exists():
        temporary = destination.with_suffix(f".{uuid.uuid4().hex}.tmp")
        try:
            shutil.copy2(BUILTIN_MODEL, temporary)
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)
    cfg.calibration_path = str(destination)
    return True


def _guard_diagnostic(cfg, *, session=None):
    path = cfg.path(cfg.data_dir) / "heartbeat.json.ack"
    def result(code, detail, ok=False):
        return {"ok": ok, "code": code, "detail": detail}
    try:
        if path.stat().st_size > 16384:
            return result("invalid_ack", "脚本回执格式无效，请在 OBS 重新加载向导给出的脚本")
        data = json.loads(path.read_text(encoding="utf-8"))
        from .guard import Guard
        if not isinstance(data, dict):
            raise ValueError("ack")
        stamp = data.get("updated_at", 0)
        if isinstance(stamp, bool) or not isinstance(stamp, (int, float)) or not math.isfinite(stamp):
            raise ValueError("ack timestamp")
        if abs(time.time()-stamp) > 2:
            return result("stale_ack", "脚本没有继续回应；请确认 OBS 已打开，并重新加载向导给出的 Lua")
        capabilities = data.get("capabilities", {})
        if (data.get("schema") != Guard.PROTOCOL or data.get("protocol") != Guard.PROTOCOL
                or not isinstance(capabilities, dict)
                or not all(capabilities.get(key) is True for key in Guard.CAPABILITIES)):
            return result("old_script", "OBS 加载的脚本版本较旧；请移除旧条目，再添加向导给出的 Lua")
        if cfg.transitions_enabled and (capabilities.get("native_scene_transition") is not True
                                        or capabilities.get("scene_loading") is not True):
            return result("native_transition_unavailable", "原生转场尚未就绪；请重新加载向导生成的 Lua。"
                          "若仍未通过，当前 OBS 可能缺少原生转场脚本接口")
        if data.get("managed_error"):
            return result("managed_config", str(data["managed_error"])[:300])
        if any(data.get(key) != getattr(cfg, key) for key in
               ("live_scene", "replay_scene", "media_input", "overlay_input")):
            return result("mapping_mismatch", "脚本的场景或媒体源与当前选择不同；新版会自动同步，旧脚本需在 OBS 重新加载一次")
        required_audio = set([*cfg.live_audio_inputs, cfg.media_input])
        if not required_audio.issubset(set(str(data.get("audio_sources", "")).splitlines())):
            return result("audio_mismatch", "脚本尚未同步游戏声音源；新版会自动同步，旧脚本需在 OBS 重新加载一次")
        limit = data.get("hard_limit", 0)
        if isinstance(limit, bool) or not isinstance(limit, (int, float)) or not math.isfinite(limit) or limit < cfg.replay_session_seconds:
            return result("limit_mismatch", "脚本接管时限小于当前设置；新版会自动同步，旧脚本需在 OBS 重新加载一次")
        if data.get("ready") is not True:
            return result("not_ready", "脚本已加载，但指定的实时场景、回放场景或回放媒体不存在；请重新自动准备")
        if session is not None and (data.get("session") != session or data.get("generation") != 0
                                    or data.get("state_revision") != 0):
            return result("no_probe_reply", "脚本尚未收到本次检查；请确认加载的是向导给出的文件，并重新加载一次")
        if data.get("state") != "idle":
            return result("not_idle", "脚本尚未确认空闲握手："+str(data.get("reason", "等待回执"))[:180])
        return result("ready", "脚本已回应本次检查，场景、音源与接管时限均匹配", True)
    except FileNotFoundError:
        return result("missing_ack", "未收到脚本回执；请在 OBS「工具 → 脚本」添加本页给出的 Lua，无需填写脚本参数")
    except (OSError, ValueError, TypeError, AttributeError):
        return result("invalid_ack", "脚本回执无法读取，请在 OBS 重新加载向导给出的 Lua")


def _guard_health(cfg):
    return _guard_diagnostic(cfg)["ok"]


def probe_guard(cfg, *, timeout=1.75):
    """Confirm a fresh inactive handshake without taking control of OBS.

    Runtime uses the same endpoint lock. Thus an initial setup check cannot
    overwrite an active controller's heartbeat or disarm another playback.
    """
    from .guard import Guard
    try:
        with _setup_lock(cfg):
            script = write_configured_guard(cfg)
            probe = Guard(cfg)
            probe.overlay_enabled = False  # Overlay components are created on first use.
            probe.write()
            deadline = time.monotonic()+timeout
            while True:
                diagnostic = _guard_diagnostic(cfg, session=probe.session)
                if diagnostic["ok"] or time.monotonic() >= deadline:
                    return {**diagnostic, "guard_script": str(script)}
                time.sleep(.1)
                probe.write()
    except ValueError as error:
        return {"ok": False, "code": "controller_active", "detail": str(error)}
    except OSError:
        return {"ok": False, "code": "local_write_failed", "detail": "无法写入自动配置或检查心跳，请检查回放助手的数据目录权限"}


def check_setup(client, cfg):
    """Check current OBS state without changing outputs or trusting a checkbox alone."""
    inventory = inspect_obs(client)
    checks, updates = [], {}
    inputs = {r["inputName"]: r.get("unversionedInputKind", r["inputKind"]) for r in inventory["inputs"]}
    checks.append(_check("OBS 接口", not inventory["missing_requests"],
                         "所需接口齐全" if not inventory["missing_requests"] else "OBS 缺少所需接口，请更新到支持 WebSocket 5 的版本"))
    mapped = (cfg.source_name in inputs and cfg.live_scene in inventory["scenes"]
              and cfg.replay_scene in inventory["scenes"] and cfg.live_scene != cfg.replay_scene
              and cfg.media_input != cfg.source_name and inputs.get(cfg.media_input) == "ffmpeg_source")
    if mapped:
        mapped = all(_scene_contains(client, scene, source) for scene, source in (
            (cfg.live_scene, cfg.source_name), (cfg.replay_scene, cfg.source_name),
            (cfg.replay_scene, cfg.media_input)))
    checks.append(_check("场景与回放媒体", mapped, "映射有效" if mapped else "请先选择游戏源并完成自动准备"))
    current_ok = inventory["current_scene"] == cfg.live_scene
    checks.append(_check("当前实时场景", current_ok, "当前显示实时游戏场景" if current_ok else "请在 OBS 切回所选实时游戏场景"))
    audio_error = live_audio_error(cfg.live_audio_inputs, cfg.media_input, inventory["inputs"])
    checks.append(_check("游戏声音源", not audio_error, audio_error or "已配置音源均存在"))
    settings_ok = cfg.guard_required and (not cfg.transitions_enabled or cfg.recognition_fps >= 5)
    checks.append(_check("自动运行设置", settings_ok, "设置有效" if settings_ok else "请开启独立回退守护，并将转场采样频率设为至少每秒 5 次"))
    stream_ok = not inventory["stream_active"] or cfg.allow_streaming
    checks.append(_check("直播接管条件", stream_ok, "当前允许启用自动" if stream_ok else "OBS 正在直播；先停止直播，或在设置中明确允许直播期间自动控制"))
    if inputs.get(cfg.source_name) == "ffmpeg_source":
        settings = client.request("GetInputSettings", {"inputName": cfg.source_name}).get("inputSettings", {})
        checks.append(_check("测试录像速度", settings.get("speed_percent", 100) == 100, "用于识别的录像源需保持 1 倍速"))
    image_ok = False
    if mapped:
        try:
            frame, _, _ = screenshot(client, cfg.source_name, min(640, cfg.capture_width))
            image_ok = bool(frame.size and frame.shape[0] > 0 and frame.shape[1] > 0)
        except (ValueError, OBSError):
            pass
    checks.append(_check("游戏画面", image_ok, "已读取游戏源画面" if image_ok else "未读到游戏画面，请检查采集卡或录像输入"))
    can_read = "GetProfileParameter" in inventory["version"].get("availableRequests", ())
    buffer_ok = bool(not can_read and cfg.buffer_duration_verified and inventory.get("replay_available", True))
    if can_read:
        try:
            _, enabled, seconds = _buffer_preferences(client)
            buffer_ok = _buffer_matches(enabled, seconds, cfg.buffer_seconds) and inventory.get("replay_available", True)
        except (ValueError, OBSError):
            pass
    updates["buffer_duration_verified"] = buffer_ok
    checks.append(_check("回放缓冲", buffer_ok,
                         (f"已自动核对 {cfg.buffer_seconds:g} 秒缓冲设置" if can_read else
                          f"已按用户确认采用 {cfg.buffer_seconds:g} 秒缓冲") if buffer_ok else
                         ("缓冲未就绪，请点自动准备；首次启用若提示重开 OBS，请重开再检查" if can_read else
                          f"当前 OBS 未提供秒数读回接口。请在 OBS 设置 → 输出 → 回放缓存启用并设为 {cfg.buffer_seconds:g} 秒，在向导中确认。")))
    actual = inventory.get("record_directory")
    directory_ok = bool(actual and (cfg.recording_directory is None or cfg.recording_directory == Path(actual).resolve()))
    checks.append(_check("录像保存位置", directory_ok, str(actual or "请先设置录像目录并自动准备")))
    from .vision import open_adapter
    adapter = open_adapter(cfg.path(cfg.calibration_path))
    required = ({"results_personal", "results_team", "results_exit"} if cfg.results_required else set())
    if cfg.wait_for_intro:
        required.add("match_intro")
    calibrated = adapter.ready and required.issubset({r["kind"] for r in adapter.rules})
    checks.append(_check("游戏识别", calibrated, adapter.reason if calibrated else "缺少识别配置，请前往「维护与排障」选择校准文件或重新校准"))
    guard_status = probe_guard(cfg)
    checks.append(_check("独立回退守护", guard_status["ok"], guard_status["detail"]))
    checks += [_check("持续采集确认", cfg.source_activity_verified, "已确认原始游戏源连续更新，且在实时和回放场景内启用" if cfg.source_activity_verified else "请运行画面检测：游戏中移动后应读到连续变化的画面，并确认两场景中的原始游戏源均启用", True),
               _check("声音确认", cfg.audio_verified, "已试听确认游戏声音清楚、无重复回声" if cfg.audio_verified else "先检测游戏音源有信号、未静音且音轨可用，再试听确认声音清楚、无重复回声", True),
               _check("片段保存独占", cfg.buffer_exclusive_verified, "已确认仅本回放助手自动保存缓冲" if cfg.buffer_exclusive_verified else "请确认没有其他插件或热键同时保存回放缓冲", True)]
    return {"inventory": inventory, "checks": checks, "ready": all(c["ok"] for c in checks),
            "config_updates": updates, "warnings": [], "guard_diagnostic": guard_status,
            "guard_script": guard_status.get("guard_script", "")}


def prepare_setup(client, cfg):
    """Explicit wizard action; append/reuse isolated objects and verify settings.

    Any failure leaves a durable manifest. Retry reuses only marked objects;
    no ambiguous timeout is answered by deleting a possibly user-owned source.
    """
    cfg = copy.deepcopy(cfg)
    cfg.validate()
    if cfg.buffer_seconds != int(cfg.buffer_seconds):
        raise ValueError("OBS 回放缓冲时长需要整秒，请先选择整数秒数")
    with _setup_lock(cfg):
        before = inspect_obs(client)
        _idle(client)
        audio_error = live_audio_error(cfg.live_audio_inputs, cfg.media_input, before["inputs"])
        if audio_error:
            raise ValueError(audio_error)
        if cfg.source_name not in {r["inputName"] for r in before["inputs"]}:
            raise ValueError("请先选择 OBS 中实际存在的游戏采集源；向导不会猜测采集卡设备")
        if cfg.live_scene not in before["scenes"] or not _scene_contains(client, cfg.live_scene, cfg.source_name):
            raise ValueError("所选实时场景中没有启用这个游戏源，请选择正在显示游戏的场景")
        if "ffmpeg_source" not in before["input_kinds"]:
            raise ValueError("OBS 缺少媒体源组件，无法建立回放播放器")
        available = set(before["version"].get("availableRequests", []))
        required = {"CreateScene", "CreateInput", "CreateSceneItem", "SetSceneItemTransform", "SetSceneItemEnabled",
                    "SetSceneItemIndex", "GetInputSettings", "SetInputAudioMonitorType"}
        if required-available:
            raise ValueError("OBS 缺少自动准备所需接口：" + ", ".join(sorted(required-available)))
        directory = cfg.path(cfg.data_dir).resolve() / "setup"
        directory.mkdir(parents=True, exist_ok=True)
        manifest_path = directory / f"setup-{uuid.uuid4().hex}.json"
        manifest = {"created_at": datetime.now(timezone.utc).isoformat(), "operations": [],
                    "previous_scene": before["current_scene"], "previous_directory": before.get("record_directory"),
                    "obs_endpoint": [cfg.obs_host, cfg.obs_port], "source_name": cfg.source_name,
                    "live_scene": cfg.live_scene}
        def save():
            temporary = manifest_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
            temporary.replace(manifest_path)
        def change(request, data):
            _idle(client)
            manifest["operations"].append({"request": request, "data": data, "status": "requested"})
            save()
            result = client.request(request, data)
            manifest["operations"][-1]["status"] = "confirmed"
            if request == "CreateScene" and result.get("sceneUuid"):
                manifest["operations"][-1]["scene_uuid"] = result["sceneUuid"]
            save()
            return result
        save()
        names = {r["inputName"] for r in before["inputs"]}
        kinds = {r["inputName"]: r.get("unversionedInputKind", r["inputKind"]) for r in before["inputs"]}
        scenes = set(before["scenes"])
        owner = hashlib.sha256(str(cfg.path(cfg.data_dir).resolve()).encode()).hexdigest()[:24]
        owned_media = {}
        for name in names:
            if name.startswith("SplaReplay ") and kinds[name] == "ffmpeg_source":
                settings = client.request("GetInputSettings", {"inputName": name}).get("inputSettings", {})
                if settings.get("splatreplay_setup_owner") == owner and settings.get("splatreplay_component") == "replay_media_v1":
                    owned_media[name] = settings
        if not cfg.media_input:
            cfg.media_input = next(iter(sorted(owned_media)), "") or _unique_name("SplaReplay 回放媒体", names | scenes)
        audio_error = live_audio_error(cfg.live_audio_inputs, cfg.media_input, before["inputs"])
        if audio_error:
            raise ValueError(audio_error)
        if cfg.media_input == cfg.source_name or cfg.media_input in scenes:
            raise ValueError("回放媒体源必须与游戏源、场景分别独立")
        if cfg.media_input in kinds and kinds[cfg.media_input] != "ffmpeg_source":
            raise ValueError("已选择的回放输入不是媒体源，请重新选择")
        remembered_scene = owned_media.get(cfg.media_input, {}).get("splatreplay_setup_scene", "")
        if not cfg.replay_scene:
            cfg.replay_scene = (remembered_scene if remembered_scene in scenes else
                                _recover_setup_scene(client, cfg, directory, scenes) or
                                _unique_name("SplaReplay 回放", scenes | names))
        if cfg.replay_scene == cfg.live_scene or cfg.replay_scene in names:
            raise ValueError("回放场景与实时场景、输入必须分别独立")
        if cfg.replay_scene not in scenes:
            change("CreateScene", {"sceneName": cfg.replay_scene})
        items = client.request("GetSceneItemList", {"sceneName": cfg.replay_scene})["sceneItems"]
        if not any(i["sourceName"] == cfg.source_name and i.get("sceneItemEnabled") for i in items):
            old_game = next((i for i in items if i["sourceName"] == cfg.source_name), None)
            if old_game:
                change("SetSceneItemEnabled", {"sceneName": cfg.replay_scene, "sceneItemId": old_game["sceneItemId"], "sceneItemEnabled": True})
            else:
                change("CreateSceneItem", {"sceneName": cfg.replay_scene, "sourceName": cfg.source_name, "sceneItemEnabled": True})
        created_media = cfg.media_input not in kinds
        if created_media:
            result = change("CreateInput", {"sceneName": cfg.replay_scene, "inputName": cfg.media_input,
                     "inputKind": "ffmpeg_source", "inputSettings": {"is_local_file": True, "local_file": "",
                     "looping": False, "close_when_inactive": False, "restart_on_activate": False,
                     "clear_on_media_end": True, "splatreplay_setup_owner": owner,
                     "splatreplay_component": "replay_media_v1", "splatreplay_setup_scene": cfg.replay_scene},
                     "sceneItemEnabled": True})
            media_id = result["sceneItemId"]
        else:
            media = next((i for i in items if i["sourceName"] == cfg.media_input), None)
            if media:
                media_id = media["sceneItemId"]
                if not media.get("sceneItemEnabled"):
                    change("SetSceneItemEnabled", {"sceneName": cfg.replay_scene, "sceneItemId": media_id, "sceneItemEnabled": True})
            else:
                media_id = change("CreateSceneItem", {"sceneName": cfg.replay_scene,
                           "sourceName": cfg.media_input, "sceneItemEnabled": True})["sceneItemId"]
        if not created_media:
            from .replay_media import release_replay_reference
            release_replay_reference(client, cfg, repair_missing=True, only_missing=True)
        if created_media or cfg.media_input in owned_media:
            video = before["video"]
            change("SetSceneItemTransform", {"sceneName": cfg.replay_scene, "sceneItemId": media_id,
                   "sceneItemTransform": {"positionX": 0, "positionY": 0, "boundsType": "OBS_BOUNDS_SCALE_INNER",
                   "boundsAlignment": 0, "boundsWidth": video["baseWidth"], "boundsHeight": video["baseHeight"]}})
            count = len(client.request("GetSceneItemList", {"sceneName": cfg.replay_scene})["sceneItems"])
            change("SetSceneItemIndex", {"sceneName": cfg.replay_scene, "sceneItemId": media_id, "sceneItemIndex": count-1})
            change("SetInputAudioMonitorType", {"inputName": cfg.media_input, "monitorType": "OBS_MONITORING_TYPE_NONE"})
        warnings = []
        actual = before.get("record_directory")
        target = cfg.recording_directory or (Path(actual).resolve() if actual else DEFAULT_RECORDING_DIR)
        target.mkdir(parents=True, exist_ok=True)
        if not actual or Path(actual).resolve() != target:
            if "SetRecordDirectory" not in available:
                raise ValueError(f"请在 OBS 设置 → 输出 → 录像，将录像路径设为 {target}。保存后重新点击自动准备。")
            change("SetRecordDirectory", {"recordDirectory": str(target)})
        from .storage import read_record_directory
        if read_record_directory(client) != target:
            raise ValueError("OBS 保存位置读回不一致，未完成配置")
        cfg.replay_save_dir = str(target)
        def previous_buffer(values):
            manifest["previous_buffer"] = values
            save()
        def rollback_failed():
            manifest["rollback_incomplete"] = True
            save()
        buffer_verified = sync_buffer_settings(client, cfg, available, change=change,
                                               previous=previous_buffer, rollback_failed=rollback_failed)
        if buffer_verified and not before.get("replay_available", True):
            buffer_verified = False
            warnings.append("首次启用回放缓冲的设置已写入；请重开 OBS 后点重新检查，无需重新填写这些参数")
        elif not buffer_verified:
            warnings.append(f"请在 OBS 设置 → 输出 → 回放缓存启用缓存并设为 {cfg.buffer_seconds:g} 秒，再重新检查。"
                            "支持读写的版本可开启自动同步。")
        buffer_verified = bool(buffer_verified)
        cfg.buffer_duration_verified = buffer_verified
        if _install_builtin_profile(cfg):
            warnings.append("已采用内置简体中文 16:9 识别模板。其他语言、黑边或裁切布局可在「维护与排障」中校准")
        script = write_configured_guard(cfg)
        from .scene_groups import SourceGroups
        try:
            SourceGroups(cfg, client).prepare()
        except (OBSError, OSError, ValueError) as error:
            warnings.append(f"转场源整理待完成：{error}。可在 OBS 空闲时重新自动准备。")
        manifest.update(config_updates={key: getattr(cfg, key) for key in
                        ("live_scene", "replay_scene", "media_input", "replay_save_dir", "buffer_duration_verified", "calibration_path")},
                        guard_script=str(script), completed=True)
        save()
        return {"config_updates": manifest["config_updates"], "inventory": inspect_obs(client),
                "guard_script": str(script), "manifest": str(manifest_path), "warnings": warnings,
                "checks": [_check("回放助手场景", True, "回放场景和媒体已准备；没有切换当前画面"),
                           _check("录像目录", True, str(target)),
                           _check("回放缓冲", buffer_verified, f"{cfg.buffer_seconds:g} 秒" if buffer_verified else "请按上方提示重开 OBS 后检查")]}
