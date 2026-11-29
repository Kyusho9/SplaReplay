"""Chinese presentation for monitoring; raw detection and journal data stay intact."""
from __future__ import annotations

import math
from numbers import Real
import re
from typing import Mapping


KIND_LABELS = {
    "death": "本人阵亡", "kill": "本人击倒", "multikill": "连续击倒",
    "match_start": "匹配成功", "match_intro": "地图／队伍登场",
    "match_end": "对局结束", "match_active": "对局画面",
    "results_personal": "个人成绩", "results_team": "团队战绩",
    "results_skip": "挑战结算",
    "results_exit": "离开结算", "player_alive": "本人存活", "lobby": "大厅画面",
}

# These are actual calibrated rules, not guessed meanings of arbitrary IDs.
RULES = {
    "death_respawn_countdown": ("阵亡 · 复活倒计时", "检测复活倒计时文字，辅助确认本人阵亡。"),
    "death_early_control": ("阵亡 · 左下角提示", "检测阵亡时的左下角提示，较早发现本人阵亡。"),
    "death_environment_respawn": ("阵亡 · 环境掉落复活", "需近期本人存活、复活背景与全灭字样同时成立；当前已核对散步坠崖样本。"),
    "death_environment_battle_respawn": ("阵亡 · 对局中坠落复活", "刚看到本人存活提示和比赛计时器，随后连续看到两处复活底纹。"),
    "player_alive_control": ("存活 · 左下角提示", "确认本人已恢复操作，避免把同一次阵亡重复计数。"),
    "match_start_notice": ("匹配成功提示", "检测匹配成功提示，准备在下一局登场时返回游戏。"),
    "match_end_finish_tapes": ("结束 · 交叉横幅", "检测结束画面的交叉横幅，判断本局是否结束。"),
    "match_end_wide_rising_tape": ("结束 · 宽幅横幅", "检测另一种结束横幅布局，补充对局结束识别。"),
    "results_personal_awards": ("结算 · 个人奖牌页", "检测个人成绩／奖牌页，等待后续团队战绩。"),
    "results_team_postmatch": ("结算 · 团队战绩页", "检测双方团队战绩页，决定何时开始赛后回放。"),
    "results_skip_challenge_end": ("结算 · 挑战结束页", "本局结束后核对挑战结束与总分两个标题。确认挑战汇总页后按设定秒数回放。"),
    "results_exit_lobby_menu": ("结算后 · 大厅菜单", "确认已经回到大厅；缺少团队页时以个人成绩页为准。"),
    "results_exit_matching_hud": ("结算后 · 匹配界面", "确认已离开结算并重新匹配，辅助个人成绩页后的回放判断。"),
    "match_intro_ranked_rule": ("开场 · 塔楼介绍", "检测塔楼模式开场介绍，及时结束回放并返回游戏。"),
    "match_intro_rainmaker_rule": ("开场 · 鱼虎介绍", "检测鱼虎模式开场介绍，及时结束回放并返回游戏。"),
    "match_intro_zones_rule": ("开场 · 区域介绍", "检测区域模式的规则文字与完整模式标题，及时返回实时游戏。"),
    "match_intro_clam_rule": ("开场 · 蛤蜊介绍", "检测蛤蜊模式的规则文字与完整模式标题，及时返回实时游戏。"),
    "match_intro_turf_rule": ("开场 · 涂地介绍", "检测占地对战的规则文字与完整模式标题，及时返回实时游戏。"),
}

EVIDENCE_LABELS = {
    "respawn_text_variants": "倒计时文字", "primary": "主要特征",
    "descending_tape": "下斜横幅", "ascending_tape": "上斜横幅",
    "wide_rising_finish_text": "宽幅结束文字", "personal_bottom_left_control": "左下角操作提示",
    "awards_heading": "奖牌标题", "team_win_heading": "胜方标题",
    "team_lose_heading": "负方标题", "team_confirm_button": "确认按钮",
    "lobby_challenge_tile": "大厅对战入口", "matching_heading": "匹配提示",
    "intro_rule": "规则标题", "intro_ranked_title": "塔楼模式标题",
    "rainmaker_title_layout": "鱼虎模式标题",
    "zones_title": "区域模式标题", "clam_title": "蛤蜊模式标题", "turf_title": "占地模式标题",
    "lower_respawn_texture": "复活画面右下底纹", "battle_timer": "比赛计时器",
    "respawn_backdrop": "复活背景", "wipeout_banner": "全灭字样（需复活背景）",
    "challenge_end_heading": "挑战结束标题", "challenge_total_heading": "挑战总分标题",
}


def calibration_coverage(profile: Mapping | None) -> str:
    """Describe installed intro evidence, without claiming accuracy for unseen modes."""
    rules = (profile or {}).get("rules", [])
    names = {rule.get("name") for rule in rules if isinstance(rule, Mapping)
             and rule.get("kind") == "match_intro"}
    known = {"match_intro_ranked_rule": "塔楼", "match_intro_rainmaker_rule": "鱼虎",
             "match_intro_zones_rule": "区域", "match_intro_clam_rule": "蛤蜊",
             "match_intro_turf_rule": "涂地"}
    installed = [label for name, label in known.items() if name in names]
    missing = [label for name, label in known.items() if name not in names]
    return ("已有开场模板：" + ("、".join(installed) or "暂无已识别的模式模板") + "。"
            + ("待补素材验证：" + "、".join(missing) + "。" if missing else "")
            + "死亡、击倒通知与结算识别另使用通用模板；有模板不等于已覆盖所有地图和画面。")


def _number(value):
    return float(value) if isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value) else None


def _chinese(value):
    """Custom Chinese descriptions may replace defaults; raw identifiers do not."""
    return value.strip() if isinstance(value, str) and re.search(r"[\u3400-\u9fff]", value) else ""


def score_rows(scores: Mapping, profile: Mapping | None = None) -> list[list[str]]:
    """Return [item, result, explanation] with calibrated thresholds when known.

    Profile rule/evidence ``label`` and ``description`` are optional Chinese
    display metadata. Missing metadata never exposes internal English IDs.
    """
    profile = profile or {}
    rules = {r.get("name"): r for r in profile.get("rules", []) if isinstance(r, Mapping)}
    rows = []
    for key, value in scores.items():
        number = _number(value)
        if number is None:
            continue
        if key == "kill_notifications_visible":
            rows.append(["本人击倒通知区", "已确认" if number >= 1 else "未确认",
                         "确认本人通知区域可见；地图、结算等遮挡时暂停统计，避免重复计数。"])
            continue
        if key == "kill_notifications":
            title, description = "本人击倒通知", "检测本人新增的击倒通知；需确认通知是新出现的，才会计入击倒次数。"
            threshold = (profile.get("kill_notifications") or {}).get("threshold")
        else:
            rule_name, _, evidence_name = str(key).partition("/")
            rule = rules.get(rule_name, {})
            evidence = next((e for index, e in enumerate(rule.get("evidence", []))
                             if isinstance(e, Mapping) and str(e.get("name", index)) == evidence_name), {})
            fallback = KIND_LABELS.get(rule.get("kind"), "其他画面特征")
            title, description = RULES.get(rule_name, (fallback, "用于识别画面中的一个特征，分数越高表示越接近已校准的样本。"))
            title = _chinese(rule.get("label")) or title
            description = _chinese(evidence.get("description")) or _chinese(rule.get("description")) or description
            label = _chinese(evidence.get("label")) or EVIDENCE_LABELS.get(evidence_name)
            # A row remains identifiable even for newly added evidence groups.
            if evidence_name:
                title += " · " + (label or "辅助特征")
            threshold = evidence.get("threshold")
        if (limit := _number(threshold)) is not None:
            description += f" 参考门槛：{limit:.3f}。"
        rows.append([title, f"{number:.3f}", description])
    return rows


def clip_status_label(status) -> str:
    return {"saved": "已保存，可回放", "not_playable": "已保存，暂不可回放",
            "pending": "等待保存", "queued": "等待保存", "saving": "正在保存",
            "failed": "保存失败", "cancelled": "已取消"}.get(status, "状态待确认")


def _timestamp(event):
    observed = _number(event.get("observed_at"))
    return observed if observed is not None else _number(event.get("at"))


def _count(value, default=1):
    number = _number(value)
    return int(number) if number is not None and number.is_integer() and number > 0 else default


def _clip_summary(clip):
    kind = clip.get("kind")
    if kind == "death":
        return "死亡复盘片段"
    if kind == "manual":
        return "手动记录片段"
    if kind == "multikill":
        return f"{_count(clip.get('count'))} 次连续击倒片段"
    if kind == "kill":
        return f"{_count(clip.get('count'))} 次击倒片段"
    return "回放片段"


def _valid_event(event):
    if not isinstance(event, Mapping) or not isinstance(event.get("type"), str):
        return False
    for key in ("kind", "source", "source_epoch", "clip_id", "capture_id"):
        if key in event and event[key] is not None and not isinstance(event[key], str):
            return False
    clip = event.get("clip")
    return not isinstance(clip, Mapping) or isinstance(clip.get("id", ""), str)


def _event_text(event, clips):
    if not _valid_event(event):
        return None
    kind, event_type = event.get("kind"), event.get("type")
    if event_type == "team_wipe" and event.get("side") in ("ally", "enemy"):
        return ("我方被团灭" if event["side"] == "ally" else "对方被团灭"), "同队四名玩家的阵亡标记同时出现。"
    if event_type == "detection":
        confidence = _number(event.get("confidence"))
        if event.get("uncertain") or confidence is None or confidence <= 0:
            return None
        if kind == "death":
            return "本人阵亡", "识别到一次本人阵亡。"
        if kind == "kill":
            if _count(event.get("count"), 0) < 1:
                return None
            return "本人击倒", f"新增 {_count(event.get('count'))} 次击倒。"
        return {
            "multikill": ("连续击倒", f"识别到 {_count(event.get('count'))} 次连续击倒。"),
            "match_end": ("对局结束", "已识别到本局结束画面。"),
            "match_start": ("匹配成功", "下一局准备中，等待地图或队伍登场。"),
            "match_intro": ("地图／队伍登场", "已识别到下一局开场。"),
            "results_personal": ("个人成绩已展示", "等待团队战绩；未出现团队页时以个人页为准。"),
            "results_team": ("团队战绩已展示", "已识别到双方团队战绩。"),
            "results_skip": ("挑战结算已展示", "已识别到挑战结束汇总页。"),
            "results_exit": ("已离开结算", "已回到大厅或匹配界面。"),
        }.get(kind)
    if event_type == "switch_photo_saved":
        return "已保存手柄截图", "在回放资料库的时间轴标记或“视图 → 本局截图”中查看。"
    if event_type == "switch_video_requested":
        return "手柄长按记录", "已标记这一刻，优先保留此前 30 秒的可用画面。"
    if event_type == "switch_capture_failed":
        return "手动记录未完成", str(event.get("reason", "请检查保存位置。"))
    if event_type == "save_completed":
        clip = event.get("clip") if isinstance(event.get("clip"), Mapping) else {}
        summary = _clip_summary(clip)
        if clip.get("status") == "saved":
            return "片段已保存", summary + "，可在回放资料库查看。"
        return "片段暂不可回放", summary + "已保存，但内容覆盖或保存状态未通过确认。"
    if event_type in {"play_started", "play_finished"}:
        summary = _clip_summary(clips.get(event.get("clip_id"), {}))
        return ("开始回放", "正在播放" + summary + "。") if event_type == "play_started" else (
            "片段播放完成", summary + "已播完。")
    if event_type == "playlist_loop":
        return "循环本局精选", f"开始第 {_count(event.get('cycle'))} 轮播放。"
    if event_type == "save_skipped":
        reason = str(event.get("reason", ""))
        description = ("缓冲尚未填满，当前片段可能不完整。" if "缓冲未填满" in reason else
                       "该片段已超出可保存范围，或本局已经切换。")
        return "跳过本次保存", description
    if event_type == "restore":
        if "恢复未确认" in str(event.get("reason", "")):
            return "画面恢复待确认", "自动回放已停止，请查看上方提示。"
        return "回放控制已结束", "已结束当前回放流程。"
    return {
        "match_start": ("对局开场", "开始记录新一局。"),
        "match_ended": ("对局结束", "本局结束，等待个人成绩和团队战绩。"),
        "next_match_pending": ("匹配成功", "下一局准备中，等待地图或队伍登场。"),
        "results_ready": ("已满足回放时机", "结算已确认，等待片段与播放准备完成。"),
        "results_skip_wait": ("等待赛后回放", "已确认本局结束和挑战汇总页，按设定的延迟开始回放。"),
        "save_cancelled": ("保存已取消", "当前候选已撤销，不再自动播放。"),
        "save_timeout": ("保存未完成", "未及时收到保存完成通知，请查看上方提示。"),
        "save_rejected": ("片段无法读取", "本次保存结果未通过文件检查，请查看上方提示。"),
        "transition_failed": ("转场未完成", "动画未及时完成，已停止本轮回放流程。"),
        "command_rejected": ("操作未执行", "请查看上方提示，修正后重试。"),
        "intro_fallback": ("提前返回游戏", "下一局已匹配成功，等待登场确认超时。"),
        "review_opened": ("开始手动选片", "等待选择并确认投放片段。"),
        "review_cast": ("投放手动片段", "已确认选中的片段，正在准备播出。"),
        "review_closed": ("手动复盘结束", "已退出当前手动选片或讲解。"),
        "review_failed": ("手动复盘已停止", "播放操作未完成，请查看上方提示。"),
    }.get(event_type)


def presented_events(events, match_id):
    """Keep useful current-match milestones without technical requests or IDs.

    Times count from the match's recorded opening, not the in-game timer. When
    the bounded log no longer contains that opening, ``记录+`` explicitly
    counts from the first retained record instead of pretending to know it.
    """
    if not match_id:
        return []
    current = [e for e in events if _valid_event(e) and e.get("match_id") == match_id]
    times = [at for e in current if (at := _timestamp(e)) is not None]
    if not current:
        return []
    starts = [at for e in current if e.get("type") == "match_start" and (at := _timestamp(e)) is not None]
    baseline = min(starts) if starts else min(times) if times else None
    prefix = "本局+" if starts else "记录+"
    clips = {e["clip"]["id"]: e["clip"] for e in current
             if isinstance(e.get("clip"), Mapping) and e["clip"].get("id")}
    confirmed_end = any(e.get("type") == "match_ended" for e in current)
    rows, seen_pages = [], set()
    one_per_match = {"match_end", "results_personal", "results_team", "results_exit", "results_skip", "match_intro"}
    for event in sorted(current, key=lambda item: value if (value := _timestamp(item)) is not None else math.inf):
        kind = event.get("kind")
        if event.get("type") == "detection":
            if confirmed_end and kind == "match_end":
                continue
            if kind in one_per_match and kind in seen_pages:
                continue
        content = _event_text(event, clips)
        if content is None:
            continue
        if event.get("type") == "detection" and kind in one_per_match:
            seen_pages.add(kind)
        at = _timestamp(event)
        if at is None or baseline is None:
            shown_time = "时间未记录"
        else:
            delta = max(0, math.floor(at - baseline + 1e-6))
            shown_time = f"{prefix}{delta // 60:02d}:{delta % 60:02d}"
        rows.append((event, shown_time, *content))
    return rows


def event_rows(events, match_id) -> list[list[str]]:
    return [list(row[1:]) for row in presented_events(events, match_id)[-200:]]
