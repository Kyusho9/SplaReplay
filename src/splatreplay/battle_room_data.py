"""Prepare a local, match-scoped view of the evidence on the replay vault's clock."""
from collections import defaultdict, deque
from pathlib import Path
from urllib.parse import urlsplit

from .file_locks import lock_file, open_lock

from .battle_scores import _scope_ids, backfill_recorded_scores, backfill_score_clock, needs_clock_backfill, score_chart_data
from .battle_attribution import annotated_encounters, matchup_tags
from .battle_story import build_story, number, story_for_display
from .config import Config
from .match_timeline import MatchTimeline
from .replay_library import encounter_media_order, thumbnail_cache_path


RULE_NAMES = {"zones": "真格区域", "tower": "真格塔楼", "rainmaker": "真格鱼虎", "clams": "真格蛤蜊", "turf": "占地对战"}


def upgrade_room_evidence(group, history, directory, *, include_badges=True):
    """Backfill an older sampled archive on a worker without holding up its first paint."""
    mid = group.match_id
    game = getattr(history, "analysis_dirs", {}).get(mid)
    report = history.analyses.get(mid) if game else None
    if not report or not game.is_dir():
        return _backfill_room_recording(group, history, directory)
    has_frames = (game / "frames.jsonl").is_file()
    from .battle_player_art import needs_badge_refresh
    need_art = (include_badges and has_frames and bool(report.get("players"))
                and needs_badge_refresh(game, report.get("source_epoch"), report["players"]))
    chart = score_chart_data(directory, mid, report.get("source_epoch"))
    need_scores = chart is None and has_frames
    need_clock = chart is not None and needs_clock_backfill(chart, report)
    if not (need_art or need_scores or need_clock):
        return _backfill_room_recording(group, history, directory) if chart is None else False
    with open_lock(game / ".analysis.lock") as lock:
        try:
            lock_file(lock, blocking=False)
        except BlockingIOError:
            return False
        if need_art:
            from .battle_player_art import refresh_player_art
            refresh_player_art(game)
        scores = None
        if need_scores:
            from .battle_scores import build_score_chart
            check = {**(report.get("backtest") or {}), "match_id": mid,
                     "source_epoch": report.get("source_epoch"), "media_path": report.get("media_path")}
            scores = build_score_chart(directory, game, report, check=check)
        elif need_clock:
            # Re-read after taking the archive lock in case another view just finished the upgrade.
            current = score_chart_data(directory, mid, report.get("source_epoch"))
            if current is not None and needs_clock_backfill(current, report):
                return backfill_score_clock(directory, game, report, current) or need_art
        if scores is None and chart is None:
            return _backfill_room_recording(group, history, directory) or need_art
        return need_art or scores is not None


def _backfill_room_recording(group, history, directory):
    timeline = MatchTimeline.for_group(group, history)
    full = timeline.full
    if full is None or not _scope_ids(full.match_id, full.clip.source_epoch):
        return False
    scope = full.match_id, full.clip.source_epoch
    if score_chart_data(directory, *scope) is not None:
        return False
    origin = timeline.origin + timeline.span(full).start_ms / 1000.
    end = next((row.get("observed_at", row.get("at")) for row in (history.events.get(full.match_id, ()) if history else ())
                if row.get("type") == "match_ended" and row.get("source_epoch") == scope[1]), None)
    stop = end - origin if number(end) and end > origin else full.clip.duration
    cache = Path(directory) / "cache" / "battle-scores" / scope[1]
    cache.mkdir(parents=True, exist_ok=True)
    with open_lock(cache / (scope[0] + ".lock")) as lock:
        try:
            lock_file(lock, blocking=False)
        except BlockingIOError:
            return False
        if score_chart_data(directory, *scope) is not None:
            return False
        return backfill_recorded_scores(directory, full, origin, stop) is not None


def _score_series(chart, delta):
    if not chart:
        return None
    age = chart.get("sample_period", 1)
    age = min(1., age) if number(age) and age > 0 else 1.
    samples = []
    for sample in chart["samples"]:
        if not number(sample.get("at")):
            continue
        at = round(sample["at"] + delta, 3)
        if at < 0:
            continue
        samples.append({"at": at, "ally": sample.get("ally"), "enemy": sample.get("enemy"),
                        "allyPenalty": sample.get("ally_penalty"), "enemyPenalty": sample.get("enemy_penalty"),
                        "until": round(at + age, 3)})
        if sample.get("zone_control") in ("ally", "enemy", "neutral"):
            samples[-1]["zoneControl"] = sample["zone_control"]
        if type(sample.get("remaining_sec")) is int:
            samples[-1]["remainingSec"] = sample["remaining_sec"]
        if sample.get("overtime") is True:
            samples[-1]["overtime"] = True
    return {"mode": chart["mode"], "penaltyApplicable": chart.get("penalty_applicable", False),
            "maxAge": age, "samples": samples}


def _highlight_features(events):
    """One entry per distinct story worth jumping to, retaining the actual evidence index."""
    choices = {}
    for i, event in enumerate(events):
        tags = event["tags"]
        streak = max((int(tag.split()[0]) for tag in tags if tag.endswith(" 连杀") and tag.split()[0].isdigit()), default=0)
        if streak:
            title = f"{streak} 连杀" + (" · 同归于尽" if "同归于尽" in tags else "")
            if streak > choices.get("streak", (0,))[0]:
                choices["streak"] = (streak, i, title)
        if event["kind"].startswith("wipe_"):
            choices.setdefault("wipe", (1, i, event["label"]))
        if "复仇" in tags:
            choices.setdefault("revenge", (1, i, "复仇 · " + event["label"]))
        if "同归于尽" in tags:
            choices.setdefault("trade", (1, i, "同归于尽"))
    result, seen = [], set()
    for kind in ("streak", "wipe", "revenge", "trade"):
        if kind in choices:
            _, i, title = choices[kind]
            if i not in seen:
                seen.add(i)
                result.append({"event": i, "title": title, "detail": events[i]["label"]})
    return result[:3]


def _frame_evidence(events, report, game_dir):
    if not game_dir:
        return
    batch = game_dir.parent.resolve()
    evidence = defaultdict(deque)
    for row in report.get("events", []):
        evidence[row.get("kind"), row.get("at"), row.get("opponent")].append(row.get("evidence", []))
    for event in events:
        bucket = evidence[event["kind"], event["at"], event.get("opponent")]
        for name in bucket.popleft() if bucket else ():
            if not isinstance(name, str):
                continue
            path = (batch / name).resolve()
            if path.is_relative_to(batch) and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"} and path.is_file():
                event["frame"] = path.as_uri()
                break


def _art_url(value):
    if not isinstance(value, str) or not value:
        return None
    if value.startswith(("data:image/png;base64,", "data:image/webp;base64,")):
        return value
    if urlsplit(value).scheme == "file":
        return value if not urlsplit(value).netloc else None
    path = Path(value)
    return path.as_uri() if path.is_absolute() and path.is_file() else None


def _link_event_media(events, timeline, cache_dir, clip_settings):
    # Reading an existing preview never starts a decoder or creates a thumbnail.
    sources = []
    for span in timeline.spans:
        try:
            path = span.entry.path.resolve()
            if not path.is_file():
                continue
        except OSError:
            continue
        cover = None
        try:
            image = span.entry.thumbnail_path
            if not image or not image.is_file():
                image = thumbnail_cache_path(span.entry, cache_dir)
            if image.is_file():
                cover = image.resolve().as_uri()
        except OSError:
            pass  # An unavailable thumbnail does not invalidate an otherwise playable clip.
        sources.append((span, path, cover))
    for event in events:
        position = round(event["at"] * 1000)
        covering = [row for row in sources if row[0].start_ms <= position < row[0].end_ms]
        if not covering:
            continue
        span, path, cover = min(covering, key=lambda row: encounter_media_order(row[0].entry, event["kind"]))
        offset = position - span.start_ms
        full = span.entry.clip.kind == "full_match"
        duration = span.end_ms - span.start_ms
        start, end = 0, duration
        if full:
            before = clip_settings.death_pre_roll if event["kind"] == "death" else clip_settings.highlight_pre_roll
            start = max(0, offset - round(before * 1000))
            # Include the event instant even when no post-roll was requested.
            end = min(duration, offset + max(1, round(clip_settings.post_roll * 1000)))
        event.update(mediaId=span.entry.clip_id, mediaOffsetMs=offset, video=path.as_uri(),
                     mediaFullMatch=full, previewStartMs=start, previewEndMs=end,
                     previewMatchStartMs=span.start_ms + start, previewMatchEndMs=span.start_ms + end)
        if cover:
            event["cover"] = cover
    return [{"mediaId": span.entry.clip_id, "startMs": span.start_ms, "endMs": span.end_ms,
             "fullMatch": span.entry.clip.kind == "full_match"} for span, _, _ in sources]


def match_evidence(group, history, directory):
    """Resolve the same source clock, players and encounters for both review pages on a worker."""
    mid = group.match_id
    report = dict(history.analyses.get(mid, {})) if history else {}
    records = [*history.events.get(mid, ()), *history.story_signals.get(mid, ())] if history else []
    timeline = MatchTimeline.for_group(group, history)
    anchor = timeline.full or next(iter(timeline.entries), None)
    media_epoch = anchor.clip.source_epoch if anchor else next((p.source_epoch for p in timeline.photos), "")
    record_epochs = {row.get("source_epoch") for row in records if row.get("source_epoch")}
    if report and (report.get("match_id") != mid or media_epoch and report.get("source_epoch") != media_epoch
                   or record_epochs and report.get("source_epoch") not in record_epochs):
        report = {}
    epoch = report.get("source_epoch") or media_epoch or next((r.get("source_epoch") for r in records if r.get("type") == "match_start"), None)
    records = [row for row in records if row.get("source_epoch") == epoch]
    clock_times = [r.get("observed_at", r.get("at")) for r in records]
    start = next((r.get("observed_at", r.get("at")) for r in records if r.get("type") == "match_start"), None)
    zero = report.get("first_observed_at", start)
    if not number(zero):
        zero = min((t for t in clock_times if number(t)), default=timeline.origin)
    if not report.get("players"):
        roster = next((r["players"] for r in reversed(records) if r.get("type") == "equipment_roster"
                       and isinstance(r.get("players"), list)), [])
        if number(start) and timeline.full and timeline.full.clip.source_epoch == epoch:
            from .battle_analysis import recorded_matchups
            recorded = recorded_matchups(timeline.full, records, start, directory, roster)
            report["players"] = recorded.get("players", [])
            if "events" in recorded and ("events" not in report or report.get("journal_only_events")):
                rows = recorded["events"]
                choices = history.attributions.get(mid, {}).get(epoch, {})
                report["events"] = list(annotated_encounters(rows, start, choices, records)) if choices else rows
        if not report.get("players") and roster:
            from .battle_analysis import bind_loadouts
            report["players"], _ = bind_loadouts(roster, {}, {})
    report.update(match_id=mid, source_epoch=epoch, first_observed_at=zero)
    return report, records, timeline


def room_match(group, history, directory, *, window=8, artwork_pack=None, clip_settings=None):
    mid = group.match_id
    report, records, timeline = match_evidence(group, history, directory)
    epoch, zero = report["source_epoch"], report["first_observed_at"]
    game_dir = (getattr(history, "analysis_dirs", {}).get(mid)
                if history and history.analyses.get(mid, {}).get("source_epoch") == epoch else None)
    if report.get("players"):
        from .battle_player_art import local_player_art
        full = timeline.full
        recording = full.path if full and full.clip.source_epoch == epoch else None
        report["players"] = local_player_art(game_dir, report["players"], epoch, artwork_pack, recording=recording)
    # An archive may consist only of footage, with no event metadata. It still has a real clock.
    result = build_story(mid, records, report, window=window, wipes=report.get("wipes", ()), include_empty=True)
    result = story_for_display(result, report.get("players", ()))
    delta = zero - timeline.origin if timeline.duration_ms else 0.
    _frame_evidence(result["events"], report, game_dir)
    for event in result["events"]:
        event["at"] = round(event["at"] + delta, 3)
    result["events"] = [e for e in result["events"] if e["at"] >= 0]
    result["mediaRanges"] = _link_event_media(result["events"], timeline, directory / "cache" / "replay-thumbnails",
                                              clip_settings or Config())
    result["duration"] = max(timeline.duration_ms / 1000., result["duration"] + delta, 1.)
    for lane in result["lanes"]:
        lane["weaponIcon"] = _art_url(lane.get("weaponIcon"))
        lane["portraitIcon"] = _art_url(lane.get("portraitIcon"))
        badges = []
        for badge in lane.get("badges", [])[:3]:
            if badge.get("source") == "capture":
                badges.append({"slot": badge["slot"], "source": "capture", "label": "已佩戴徽章，图案尚未辨认"})
            elif url := _art_url(badge.get("icon")):
                badges.append({**badge, "icon": url})
        lane["badges"] = badges
    chart = score_chart_data(directory, mid, epoch)
    chart_origin = (chart or {}).get("observed_origin")
    score_delta = chart_origin - timeline.origin if number(chart_origin) else delta
    meta = {"playedAt": group.created_at or None, "rule": RULE_NAMES.get(chart["mode"]) if chart else None}
    verdict = (chart or {}).get("result")
    if verdict and isinstance(verdict.get("won"), bool):
        meta["result"] = verdict["won"]
        if number(verdict.get("ally")) and number(verdict.get("enemy")):
            meta["score"] = ("完胜结算 " if verdict.get("knockout") else "结算 ") + f"{verdict['ally']} : {verdict['enemy']}"
    result["rivals"].extend(matchup_tags(result["events"], result["lanes"][1:], meta.get("result")))
    result.update(shortId=mid[:6], sourceEpoch=epoch, features=_highlight_features(result["events"]),
                  scoreTimeline=_score_series(chart, score_delta), meta=meta)
    return result
