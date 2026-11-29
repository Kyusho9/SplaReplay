"""Read-only setup evidence: changing frames and OBS post-fader audio meters.

The probe never switches scenes, starts outputs, unmutes a source or claims to
have heard the user's speakers. It is run on its own short-lived connection.
"""
from __future__ import annotations

import math
import time

import cv2
import numpy as np

from .obs import OBSError, screenshot


def _check(label, ok, detail):
    return {"label": label, "ok": bool(ok), "detail": detail}


def _audio_state(client, name):
    try:
        muted = client.request("GetInputMute", {"inputName": name}).get("inputMuted")
        volume = client.request("GetInputVolume", {"inputName": name}).get("inputVolumeMul")
        tracks = client.request("GetInputAudioTracks", {"inputName": name}).get("inputAudioTracks", {})
        if muted is not False:
            return False, "当前被静音"
        if type(volume) not in (float, int) or not math.isfinite(volume) or volume <= 0:
            return False, "音量为零或无法确认"
        if not isinstance(tracks, dict) or not any(value is True for value in tracks.values()):
            return False, "未启用任何音轨"
        return True, "未静音，已启用音轨"
    except OBSError:
        return False, "无法读取音频状态；可能不是音频源、源已改名，或 OBS 不支持音轨检查"


def _post_fader_peak(row):
    # Official OBS volume meter channels are [magnitude*gain, peak*gain, raw_peak].
    # Never use raw_peak: a muted input can still report an incoming signal.
    values = []
    channels = row.get("inputLevelsMul", []) if isinstance(row, dict) else []
    if not isinstance(channels, (list, tuple)):
        return 0.
    for channel in channels:
        if isinstance(channel, (list, tuple)) and len(channel) >= 2:
            peak = channel[1]
            if type(peak) in (int, float) and math.isfinite(peak) and peak >= 0:
                values.append(float(peak))
    return max(values, default=0.)


def probe_sources(client, cfg, *, seconds=5., clock=time.monotonic, sleep=time.sleep, frame_reader=screenshot):
    from .setup_obs import _scene_contains

    current = client.request("GetCurrentProgramScene").get("currentProgramSceneName")
    def has_game_sources():
        try:
            return (cfg.live_scene != cfg.replay_scene
                    and _scene_contains(client, cfg.live_scene, cfg.source_name)
                    and _scene_contains(client, cfg.replay_scene, cfg.source_name))
        except OBSError:
            return False
    layout_ok = current == cfg.live_scene and has_game_sources()
    names = list(dict.fromkeys(cfg.live_audio_inputs))
    states = {name: _audio_state(client, name) for name in names}
    peaks, signals, received = dict.fromkeys(names, 0.), dict.fromkeys(names, 0), set()
    frames, moving, previous, image_error = 0, 0, None, ""
    started = clock()
    next_frame = started
    client.drain()  # Do not count queued samples from before this test.
    while clock()-started < seconds:
        now = clock()
        if now >= next_frame:
            next_frame = now+.55
            try:
                frame, _, _ = frame_reader(client, cfg.source_name, 320)
                gray = cv2.cvtColor(cv2.resize(frame, (160, 90)), cv2.COLOR_BGR2GRAY)
                gray = cv2.GaussianBlur(gray, (5, 5), 0)
                if previous is not None:
                    difference = cv2.absdiff(gray, previous)
                    moving += bool(float(np.mean(difference > 8)) > .015)
                previous = gray
                frames += 1
            except (OBSError, ValueError, cv2.error):
                image_error = "无法读取连续游戏画面，请检查采集卡、游戏源名称和主机开机状态"
        for event in client.drain():
            if event.name != "InputVolumeMeters":
                continue
            rows = event.data.get("inputs", [])
            for row in rows if isinstance(rows, list) else []:
                if not isinstance(row, dict):
                    continue
                name = row.get("inputName")
                if name in peaks:
                    received.add(name)
                    peak = _post_fader_peak(row)
                    peaks[name] = max(peaks[name], peak)
                    signals[name] += peak > .001
        sleep(.08)
    final_scene = client.request("GetCurrentProgramScene").get("currentProgramSceneName")
    layout_ok = layout_ok and final_scene == current and has_game_sources()
    image_ok = frames >= 3 and moving >= 2 and not image_error
    checks = [
        _check("画面连续性", image_ok,
               f"采样 {frames} 帧，观察到 {moving} 次明显变化" if image_ok else image_error or
               "未观察到足够变化；请开机并移动角色或切换游戏菜单，再检测"),
        _check("回放期间保留游戏输入", layout_ok,
               "两个场景均已启用原始游戏源；本次未切换播出画面" if layout_ok else
               "请先自动准备，并保持 OBS 显示所选实时游戏场景后重新检测"),
    ]
    audio_ok = bool(names)
    if not names:
        checks.append(_check("游戏声音", False, "尚未选择游戏声音源，请回上一步从 OBS 选择"))
    for name in names:
        current_state = _audio_state(client, name)
        route_ok = states[name][0] and current_state[0]
        ok = route_ok and signals[name] >= 2
        audio_ok = audio_ok and ok
        if not route_ok:
            detail = states[name][1] if not states[name][0] else current_state[1]
        elif name not in received:
            detail = "未收到电平事件；让游戏发声后重试，确认该源在 OBS 中处于活动状态"
        elif not ok:
            detail = "未检测到有效游戏声音；请播放菜单音效，并核对所选音源"
        else:
            detail = f"收到声音信号，峰值 {20*math.log10(max(peaks[name], 1e-9)):.0f} dB；未静音、有启用的音轨"
        checks.append(_check(f"声音 · {name}", ok, detail))
    return {"checks": checks, "source_verified": image_ok and layout_ok,
            "audio_signal_ok": bool(audio_ok), "samples": frames,
            "warnings": ["电平检测不能判断耳机里的听感或回声；请试听单份游戏声音后确认。"]}
