"""Small editorial phrase bank; category requires positive event evidence."""
import random
import math

PHRASES = {
    "highlight": ("本局鱿型", "原来强大的一直是我？！", "这波，墨得感情", "鱿我来秀一手"),
    "death": ("复活点见", "怎么又回家了？！", "刚才那波不算！", "鱿点失误，下次一定"),
    "mixed": ("帅不过三秒", "带走了，也被带走了", "鱿始鱿终，回家收工"),
    "general": ("再看一眼", "这段有点东西", "墨迹一下，马上回来"),
}


def category(clip=None, summary=None):
    if isinstance(summary, dict):
        kills, deaths = summary.get("kill_count", 0), summary.get("death_count", 0)
        if isinstance(kills, int) and isinstance(deaths, int) and kills >= 0 and deaths >= 0:
            deaths = max(deaths, len(getattr(clip, "death_times", [])))
            if kills and deaths:
                return "mixed"
            if kills:
                return "highlight"
            if deaths:
                return "death"
    if clip and clip.kind == "multikill" and clip.count >= 2:
        return "mixed" if getattr(clip, "death_times", []) else "highlight"
    if clip and clip.kind == "death":
        return "death"
    return "general"


def choose_phrase(group, previous=None, rng=None):
    choices = PHRASES.get(group, PHRASES["general"])
    return (rng or random).choice([p for p in choices if p != previous] or list(choices))


def summary_from_events(clip, events):
    summary = {"kill_count": 0, "death_count": 0}
    seen = set()
    for event in events:
        kind, at = event.get("kind"), event.get("observed_at")
        if (event.get("type") != "detection" or kind not in {"kill", "death"}
                or event.get("match_id") != clip.match_id or event.get("source") != clip.source
                or event.get("uncertain") or event.get("confidence", 0) <= 0
                or not isinstance(at, (int, float)) or not clip.estimated_start <= at <= clip.estimated_end):
            continue
        count = event.get("count", 1)
        if type(count) is not int or not 1 <= count <= 32 or (kind, at, count) in seen:
            continue
        seen.add((kind, at, count))
        summary[kind + "_count"] += count
    if clip.kind == "death":
        summary["death_count"] = max(1, summary["death_count"])
    elif clip.kind == "multikill":
        summary["kill_count"] = max(clip.count, summary["kill_count"])
    deaths = {at for at in getattr(clip, "death_times", [])
              if isinstance(at, (int, float)) and not isinstance(at, bool) and math.isfinite(at)
              and clip.estimated_start <= at <= clip.estimated_end}
    summary["death_count"] = max(len(deaths), summary["death_count"])
    return summary
