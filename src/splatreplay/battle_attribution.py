"""Keep a player's corrections independent of regenerated recognition reports."""
from collections import Counter, defaultdict
from math import isfinite


OPPONENTS = tuple(f"enemy-{slot}" for slot in range(1, 5))
RECORD_TYPE = "battle_attribution"


def opponent_label(name, slot=None):
    """Format a known nickname for display; anonymous slots and causes aren't names."""
    if isinstance(name, str) and (name := name.strip()):
        return name if name.startswith("「") and name.endswith("」") else f"「{name}」"
    return f"对手 {slot[-1]}" if slot in OPPONENTS else "未知对手"


def number(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and isfinite(value)


def valid_choice(kind, choice):
    return kind in ("kill", "death") and (
        choice in OPPONENTS or choice == "reset" or (kind == "death" and choice == "environment"))


def journal_encounters(records, zero):
    encounters, seen = [], set()
    for record in records:
        kind = record.get("kind")
        at = record.get("observed_at", record.get("at"))
        if (record.get("uncertain") or record.get("type") != "detection" or kind not in ("death", "kill")
                or not number(at) or (kind, at) in seen):
            continue
        seen.add((kind, at))
        count = record.get("count", 1)
        for _ in range(max(1, min(4, int(count) if number(count) else 1))):
            encounters.append({"at": round(at-zero, 3), "kind": kind, "cause_type":
                               "environment" if "death_environment" in (record.get("reason") or "") else None})
    return encounters


def annotated_encounters(rows, zero, choices, records):
    """An event keeps its identity across sorting, timeline padding and adding team-wipe events."""
    seen = Counter()
    observed = defaultdict(set)
    for r in records:
        at = r.get("observed_at", r.get("at"))
        if r.get("type") == "detection" and not r.get("uncertain") and number(at):
            observed[r.get("kind")].add(round(at * 1000))
    for raw in rows:
        if not isinstance(raw, dict) or raw.get("kind") not in ("kill", "death") or not number(raw.get("at")):
            continue
        kind = raw["kind"]
        stamp = round((zero + raw["at"]) * 1000)
        # Reports round relative times to milliseconds. A different recording
        # origin may shift that sum by one millisecond; use the original journal clock.
        if raw.get("origin") != "movie_recheck" and stamp not in observed[kind]:
            neighbors = observed[kind].intersection((stamp - 1, stamp + 1))
            if len(neighbors) == 1:
                stamp = next(iter(neighbors))
        base = (kind, stamp)
        key = f"{kind}:{stamp}:{seen[base]}"
        seen[base] += 1
        if raw.get("attributionKey") == key and "editableAttribution" in raw:
            # HistoryScan already projected this immutable row from the journal.
            yield raw
            continue
        row = {**raw, "attributionKey": key}
        choice = choices.get(key)
        if valid_choice(kind, choice) and choice != "reset":
            rival = None if choice == "environment" else choice
            row.update(opponent=rival, manualAttribution=choice)
            row["target" if kind == "kill" else "actor"] = rival
            if choice == "environment":
                row.update(cause_type="environment", cause="自行阵亡")
            elif raw.get("cause_type") == "environment":
                row.update(cause_type=None, cause=None)
        row["editableAttribution"] = bool(row.get("manualAttribution") or
            (raw.get("opponent") not in OPPONENTS and raw.get("cause_type") != "environment"))
        yield row


def matchup_tags(events, lanes, won):
    duels = Counter((e["opponent"], e["kind"]) for e in events if e.get("opponent"))
    if not any(e["kind"] in ("kill", "death") for e in events):
        return []
    incomplete = any(e["kind"] in ("kill", "death") and not e.get("opponent") and not e.get("environment")
                     for e in events)
    result = []
    for lane in lanes:
        pid = lane["id"]
        kills, deaths = duels[pid, "kill"], duels[pid, "death"]
        tag = None
        if not kills and not deaths:
            tag = (("暂无已知交手", "本局还有对手未确认的记录。") if incomplete else
                   ("与你无关", "本局记录中，你和这名对手都没有击倒过对方。"))
        elif kills >= 3 and kills - deaths >= 2 and kills >= 2 * deaths and won is not None:
            tag = (("借过", "你在这组对位明显占优，也赢下了本局。") if won else
                   ("躺赢狗！", "你在这组对位明显占优，对手的队伍赢下了本局。"))
        elif min(kills, deaths) >= 2 and abs(kills - deaths) <= 1:
            tag = "有来有回", "双方都至少击倒过对方两次，对位只相差一次以内。"
        elif deaths >= 3 and not kills:
            tag = "难缠对手", "这名对手至少击倒你三次，目前还没有你击倒对方的记录。"
        if tag:
            result.append({"id": pid, "name": lane["label"], "label": tag[0], "description": tag[1],
                           "kills": kills, "deaths": deaths})
    return result
