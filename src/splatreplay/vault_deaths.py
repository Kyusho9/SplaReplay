"""Index each archived death against one playable short recording on its own input clock."""
from bisect import bisect_left
from collections import Counter, defaultdict

from .battle_attribution import OPPONENTS, number, opponent_label
from .monitor_presenter import _timestamp
from .replay_library import encounter_media_order


def _record(deaths, at, category):
    stamp = round(at * 1000)
    # Relative report times and absolute candidate times can round to adjacent milliseconds.
    for key in (stamp, stamp - 1, stamp + 1):
        if key in deaths:
            deaths[key] = category
            return
    deaths[stamp] = category


def death_clip_categories(group, history, report=None):
    """Return (caption, clip IDs) per opponent slot or cause, scoped to this match."""
    if not group:
        return {}
    contexts = defaultdict(list)
    for entry in group.clips:
        if entry.available and entry.duration_ms > 0 and not entry.clip.superseded_by and entry.clip.kind != "full_match":
            contexts[entry.source, entry.clip.source_epoch].append(entry)
    if not contexts:
        return {}

    records = history.events.get(group.match_id, ()) if history else ()
    if report is None:
        report = history.analyses.get(group.match_id, {}) if history else {}
    if report.get("match_id") != group.match_id:
        report = {}
    # Old clip journals lacked a clock ID. Bind them only when this source has a single recorded clock.
    sources = {source for source, _ in contexts}
    sole_source = next(iter(sources)) if len(sources) == 1 else None
    clocks = defaultdict(set)
    for source, epoch in contexts:
        if epoch:
            clocks[source].add(epoch)
    for row in (*records, report):
        if epoch := row.get("source_epoch"):
            clocks[row.get("source") or sole_source].add(epoch)
    inferred = {source: next(iter(epochs)) for source, epochs in clocks.items() if len(epochs) == 1}
    for source, epoch in tuple(contexts):
        if not epoch and source in inferred:
            contexts[source, inferred[source]].extend(contexts.pop((source, epoch)))
    names, matches = {}, defaultdict(set)
    for (source, epoch), entries in contexts.items():
        # Saved candidates can outlive both the recognizer journal and the analysis report.
        deaths = {}
        for entry in entries:
            times = entry.clip.death_times or (entry.clip.event_times if entry.clip.kind == "death" else ())
            for at in times:
                if entry.clip.estimated_start <= at <= entry.clip.estimated_end:
                    _record(deaths, at, "unknown")
        for row in records:
            if (row.get("type") != "detection" or row.get("kind") != "death" or row.get("uncertain")
                    or (row.get("source") or sole_source) != source
                    or (row.get("source_epoch") or inferred.get(source, "")) != epoch
                    or not epoch and len(clocks[source]) > 1):
                continue
            at = _timestamp(row)
            if at is not None:
                category = "environment" if "death_environment" in (row.get("reason") or "") else "unknown"
                _record(deaths, at, category)

        zero = report.get("first_observed_at")
        if (report.get("source_epoch") == epoch and number(zero)
                and (report.get("source") == source or not report.get("source") and
                     sum(key[1] == epoch for key in contexts) == 1)):
            for player in report.get("players", ()):
                if isinstance(player, dict):
                    slot = player.get("id") or f"{player.get('team')}-{player.get('slot')}"
                    if slot in OPPONENTS:
                        names[slot] = opponent_label(player.get("name"), slot)
            for row in report.get("events", ()):
                if not isinstance(row, dict) or row.get("kind") != "death" or not number(row.get("at")):
                    continue
                key = row.get("opponent")
                category = "environment" if row.get("cause_type") == "environment" else (
                    key if key in OPPONENTS else "unknown")
                _record(deaths, zero + row["at"], category)

        stamps = sorted(deaths)
        for entry in sorted(entries, key=lambda e: encounter_media_order(e, "death")):
            start = round(entry.clip.estimated_start * 1000)
            covered = stamps[bisect_left(stamps, start):bisect_left(stamps, start + entry.duration_ms)]
            for stamp in covered:
                # Overlapping recordings and multiple deaths in one clip count only once per category.
                category = deaths.pop(stamp, None)
                if category:
                    matches[category].add(entry.clip_id)
            saved_count = entry.event_summary.get("death_count")
            if not covered and (entry.clip.kind == "death" or type(saved_count) is int and saved_count > 0):
                matches["unknown"].add(entry.clip_id)

    options = {}
    name_counts = Counter(names.values())
    for slot in OPPONENTS:
        if slot in names or slot in matches:
            name = names.get(slot, opponent_label(None, slot))
            caption = f"被{name}击倒"
            if name_counts[name] > 1:
                caption += f" · {slot[-1]} 号"
            options[slot] = (caption, matches[slot])
    options["environment"] = ("自行阵亡", matches["environment"])
    options["unknown"] = ("归属未明", matches["unknown"])
    return options
