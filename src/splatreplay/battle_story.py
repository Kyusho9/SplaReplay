"""Build a single game's five-lane timeline from confirmed, match-scoped evidence."""
from bisect import bisect_right
from collections import Counter
from .battle_attribution import OPPONENTS, annotated_encounters, journal_encounters, number, opponent_label
from .clips import TRADE_CONFIRM_SECONDS


def _duel_label(kind, opponent):
    return f"击倒{opponent}" if kind == "kill" else f"被{opponent}击倒"


def story_for_display(story, players):
    """Project the same display names into the room and reports, including previously saved stories."""
    roster = {p.get("id") or f"enemy-{p.get('slot')}": p.get("name") for p in players
              if isinstance(p, dict) and p.get("team") == "enemy"}
    labels = {}
    for lane in story.get("lanes", ()):
        pid = lane["id"]
        if pid in OPPONENTS:
            # Older exports may only have a lane label. A numbered placeholder alone isn't a nickname.
            fallback = opponent_label(None, pid)
            name = roster.get(pid) or (lane.get("label") if lane.get("label") != fallback else None)
            labels[pid] = opponent_label(name, pid)
    events = []
    for e in story.get("events", ()):
        name = labels.get(e.get("opponent"))
        if name and e["kind"] in ("kill", "death") and not e.get("environment"):
            e = {**e, "label": _duel_label(e["kind"], name)}
        events.append(e)
    return {
        **story,
        "lanes": [{**lane, "label": labels.get(lane["id"], lane["label"])} for lane in story.get("lanes", ())],
        "rivals": [{**rival, "name": labels.get(rival["id"], rival.get("name", ""))} for rival in story.get("rivals", ())],
        "events": events,
    }


def build_story(match_id, records, analysis=None, *, window=8, wipes=(), include_empty=False):
    analysis = analysis if analysis and analysis.get("match_id") == match_id else {}
    records = [r for r in records if r.get("match_id") == match_id and not r.get("uncertain")]
    start = next((r for r in records if r.get("type") == "match_start"), {})
    epoch = analysis.get("source_epoch", start.get("source_epoch"))
    records = [r for r in records if r.get("source_epoch") == epoch]
    def stamp(r):
        return r.get("observed_at", r.get("at"))
    times = [stamp(r) for r in records if number(stamp(r))]
    zero = analysis.get("first_observed_at", stamp(start))
    if not number(zero):
        if not times:
            return None
        zero = min(times)
    players = analysis.get("players", [])
    me = next((p for p in players if p.get("self")), {})
    def lane(identity, player, fallback):
        return {"id": identity, "label": player.get("name") or fallback, "weapon": player.get("main_weapon"),
                "species": player.get("species"), "weaponIcon": player.get("weaponIcon"),
                "portraitIcon": player.get("portraitIcon"), "badges": player.get("badges", []),
                "badgeStatus": player.get("badgeStatus", "unknown")}

    lanes = [lane("self", me, "本人")]
    for index in range(1, 5):
        player = next((p for p in players if p.get("team") == "enemy" and p.get("slot") == index), {})
        lanes.append(lane(f"enemy-{index}", player, f"对手 {index}"))
    names = {p["id"]:p["label"] for p in lanes[1:]}
    encounters = analysis.get("events")
    if encounters is None:
        encounters = journal_encounters(records, zero)
    events = []
    for r in annotated_encounters(encounters, zero, {}, records):
        at, kind, opponent = r.get("at"), r.get("kind"), r.get("opponent")
        if not number(at) or at < 0 or kind not in {"kill", "death"}:
            continue
        environment = kind == "death" and r.get("cause_type") == "environment"
        pid = opponent if not environment and opponent in names else None
        other = names.get(pid, "未知对手")
        label = (r.get("cause") or "环境阵亡") if environment else _duel_label(kind, other)
        events.append({"at": round(at, 3), "kind": kind, "opponent": pid, "label": label, "environment": environment,
                       "attributionKey": r["attributionKey"], "manualAttribution": r.get("manualAttribution", ""),
                       "editableAttribution": bool(epoch and r["editableAttribution"]),
                       "from": "self" if kind == "kill" else pid, "to": pid if kind == "kill" else "self", "tags": []})
    events.sort(key=lambda e: (e["at"], e["kind"] != "kill"))
    alive = sorted(stamp(r)-zero for r in records if r.get("kind") == "player_alive" and number(stamp(r)))
    kills, deaths = Counter(), Counter()
    last_kill = last_death = last_life = None
    chain = 0
    death_events = [e for e in events if e["kind"] == "death"]
    death_times = [e["at"] for e in death_events]
    for e in events:
        pid, at = e["opponent"], e["at"]
        if e["kind"] == "death":
            last_death = e
            if pid:
                deaths[pid] += 1
            continue
        if pid:
            kills[pid] += 1
        trade = next((d for d in death_events if pid and d["opponent"] == pid and
                      abs(d["at"]-at) <= TRADE_CONFIRM_SECONDS), None)
        if trade is not None:
            for pair in (trade, e):
                if "同归于尽" not in pair["tags"]:
                    pair["tags"].append("同归于尽")
        # A notification arriving just after death can finish the previous life's
        # streak. A later life cannot inherit that streak through the trade.
        life = bisect_right(death_times, at-TRADE_CONFIRM_SECONDS-1e-6)
        chain = chain + 1 if last_kill and last_life == life and at-last_kill["at"] <= window else 1
        if chain >= 2:
            e["tags"].append(f"{chain} 连杀")
        if last_death is not None and pid and last_death["opponent"] == pid and trade is None:
            i = bisect_right(alive, last_death["at"])
            if i < len(alive) and alive[i] <= at and "同归于尽" not in last_death["tags"]:
                e["tags"].append("复仇")
                last_death = None
        last_kill, last_life = e, life
    # Hottest opponent is attributed only among the encounters with a readable player.
    rivals = []
    for source, label, action in ((deaths, "本局死敌", "对方击倒你"), (kills, "主要突破口", "你击倒对方")):
        top = max(source.values(), default=0)
        leaders = [p for p in names if top >= 2 and source[p] == top]
        rank = "与其他对手并列最多" if len(leaders) > 1 else "是本局对手中最多的"
        for pid in leaders:
            rivals.append({"id": pid, "name": names[pid], "label": label + ("（并列）" if len(leaders)>1 else ""),
                           "description": f"本局已确认{action} {top} 次，{rank}。",
                           "kills": kills[pid], "deaths": deaths[pid]})
    wipe_rows = [*wipes, *({"at": stamp(r)-zero, "side": r.get("side")} for r in records
                 if r.get("type") == "team_wipe" and number(stamp(r)))]
    last_wipes = {}
    for w in sorted((w for w in wipe_rows if number(w.get("at"))), key=lambda w: w["at"]):
        side, at = w.get("side"), w["at"]
        if side not in {"ally", "enemy"} or at < 0 or at-last_wipes.get(side, -100) < 3:
            continue
        last_wipes[side] = at
        events.append({"at": round(at, 3), "kind": "wipe_"+side, "opponent": None, "from": None, "to": None,
                       "label": "我方被团灭" if side == "ally" else "对方被团灭", "tags": ["四个阵亡标记"],
                       "movie_second": w.get("movie_second")})
    if not events and not include_empty:
        return None
    events.sort(key=lambda e:e["at"])
    ends = [stamp(r)-zero for r in records if r.get("type") == "match_ended" and number(stamp(r))]
    return {"duration": max(1, max(ends, default=0), events[-1]["at"] if events else 0), "lanes": lanes, "events": events,
            "rivals": rivals, "unknown_deaths": sum(not e["opponent"] and not e["environment"] for e in death_events)}
