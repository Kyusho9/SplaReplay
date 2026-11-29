"""Shared validation for user-selected live game audio names."""
from __future__ import annotations


def parse_live_audio_inputs(text: str) -> list[str]:
    return [name.strip() for name in text.replace("，", "、").split("、") if name.strip()]


def live_audio_error(names, media_input, inputs):
    """Name missing inputs separately from selecting the replay player's audio."""
    available = {row["inputName"] for row in inputs}
    selected = list(dict.fromkeys(names))
    problems = []
    if media_input in selected:
        problems.append(f"游戏声音源误选了回放媒体「{media_input}」，它不能作为实时游戏声音源")
    missing = [name for name in selected if name != media_input and name not in available]
    if missing:
        problems.append("游戏声音源" + "、".join(f"「{name}」" for name in missing)
                        + "在 OBS 中已不存在，可能已删除或改名")
    if not problems:
        return ""
    return "；".join(problems) + "。请在「设置 → OBS 连接 → 场景与来源」或配置向导的「游戏声音源」中重新选择。"
