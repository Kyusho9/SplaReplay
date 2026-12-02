"""Offline, match-scoped encounters linked to archived source evidence."""
from __future__ import annotations

from collections import Counter
from html import escape
import json
import math
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

import cv2
import numpy as np

from .file_locks import lock_file, open_lock

from .image_files import read_image
from .calibration import _atomic_json
from .match_history import event_only_title
from .share_export import BACKGROUND_PROCESS_FLAGS, ffmpeg_binary
from .battle_attribution import opponent_label
from .battle_hud import ModelHudWeapons, weapon_kits
from .battle_story import build_story, story_for_display
from .battle_wipes import movie_wipes
from .battle_reading import (OpponentBanners, ScoreboardWeapons, event_reading, name_key, names_from_death_cards,
                             opening_lineup, personal_player, read_kill_notifications, roster_from_tables)


def journal(path):
    if path.is_file():
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if line.strip() and line.endswith("\n"):
                    yield json.loads(line)


def sample_path(batch, name):
    path = (batch / name).resolve()
    return path if path.is_relative_to(batch) and path.is_file() else None


def tagged_players(rows):
    players = []
    slots = set()
    for row in rows:
        team, slot = row["team"], row["slot"]
        pid = f"{team}-{slot}"
        if team not in {"ally", "enemy"} or slot not in (1, 2, 3, 4) or pid in slots:
            raise ValueError("玩家队伍或槽位冲突")
        slots.add(pid)
        if row.get("self") and team != "ally":
            raise ValueError("本人必须在我方队伍")
        players.append({**row, "id": pid})
    if sum(bool(p.get("self")) for p in players) > 1:
        raise ValueError("本局出现多个本人标记")
    return players


def bind_encounter(kind, names, count, players):
    """Do not choose between ambiguous names or attribute an ally to an incoming hit."""
    me = next((p["id"] for p in players if p.get("self")), None)
    opponents = {}
    for player in players:
        if player["team"] == "enemy":
            opponents.setdefault(name_key(player["name"]), []).append(player["id"])
    if len(names) != count:
        names = [None] * count
    for raw in names:
        matches = opponents.get(name_key(raw), []) if raw else []
        other = matches[0] if len(matches) == 1 else None
        yield {"actor": me if kind == "kill" else other, "target": other if kind == "kill" else me,
               "opponent": other}


def add_environment_events(events, check):
    for detection in check.get("after", []):
        if detection["kind"] != "death" or "death_environment_battle_respawn" not in detection.get("reason", ""):
            continue
        relative = round(detection["observed_at"] + check["movie_start_relative_seconds"], 3)
        nearest = min((e for e in events if e["kind"] == "death"),
                      key=lambda e: abs(e["at"] - relative), default=None)
        if nearest is not None and abs(nearest["at"] - relative) < 2.5:
            # An ordinary death may pass through the same respawn transition later.
            continue
        events.append({"kind": "death", "at": relative, "count": 1, "environment": True,
                       "confidence": detection.get("confidence"), "origin": "movie_recheck"})


def movie_window(check, at, seconds, fps):
    """Read a short source window only when the movie clock was aligned with archived game frames."""
    path = Path(check.get("media_path", ""))
    if check.get("alignment_pairs", 0) < 3 or not path.is_file() or seconds < 2 / fps:
        return []
    start = max(0, at - check["movie_start_relative_seconds"])
    width, height = 949, 534
    cmd = [ffmpeg_binary(), "-nostdin", "-loglevel", "error", "-threads", "2", "-ss", str(start), "-i", str(path),
           "-t", str(seconds), "-an", "-threads", "1", "-vf", f"fps={fps},scale={width}:{height}:flags=area",
           "-pix_fmt", "bgr24", "-f", "rawvideo", "-"]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=45, creationflags=BACKGROUND_PROCESS_FLAGS)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode or len(result.stdout) % (width * height * 3):
        return []
    frames = np.frombuffer(result.stdout, np.uint8).reshape(-1, height, width, 3)
    return [(f"@movie/{start+i/fps:.3f}", img) for i, img in enumerate(frames)]


def align_saved_film(directory, clip, rows):
    """Verify OBS recording time against distinct moving sample images before reading another frame."""
    zero = rows[0]["observed_at"] - rows[0]["relative_seconds"]
    estimate = clip.estimated_start - zero
    references, last = [], -100
    for r in rows:
        t = r["relative_seconds"]
        if 15 < t < clip.duration-5 and t-last >= 7 and r.get("phase") == "in_match":
            references.append(r)
            last = t
    # Across the match, not successive frames of the same death card.
    if len(references) > 18:
        references = [references[i] for i in np.linspace(0,len(references)-1,18,dtype=int)]
    movie = cv2.VideoCapture(clip.path)
    offsets = []
    def fingerprint(frame):
        thumb = cv2.resize(frame, (64,36), interpolation=cv2.INTER_AREA)
        return cv2.cvtColor(thumb, cv2.COLOR_BGR2GRAY).astype(np.int16)
    try:
        fps = movie.get(cv2.CAP_PROP_FPS)
        if not 1 <= fps <= 240:
            return {}
        for r in references:
            path = sample_path(directory, r["file"])
            picture = read_image(str(path)) if path else None
            if picture is None:
                continue
            target = fingerprint(picture)
            t = r["relative_seconds"]
            first = max(0, round((t-estimate-2)*fps))
            movie.set(cv2.CAP_PROP_POS_FRAMES, first)
            errors = []
            for i in range(round(4*fps)+1):
                if not movie.grab():
                    break
                if i % max(1, round(fps/10)):
                    continue
                ok, frame = movie.retrieve()
                if ok:
                    errors.append((float(np.abs(fingerprint(frame)-target).mean()), (first+i)/fps))
            errors.sort()
            if not errors or errors[0][0] > 11:
                continue
            error, best = errors[0]
            competitors = [e for e,s in errors if abs(s-best) >= .35]
            if competitors and min(competitors)-error >= 1.2:
                offsets.append(t-best)
    finally:
        movie.release()
    if len(offsets) < 3:
        return {}
    center = float(np.median(offsets))
    agreed = [v for v in offsets if abs(v-center) <= .28]
    if len(agreed) < max(3, math.ceil(.65*len(offsets))):
        return {}
    return {"match_id": clip.match_id, "source_epoch": clip.source_epoch, "media_path": clip.path,
            "alignment_pairs": len(agreed), "movie_start_relative_seconds": round(float(np.median(agreed)),3)}


def publish_sampled_match(directory, window):
    """Run on a serial background worker after a sampled game's evidence has been closed."""
    from .replay_library import load_library
    directory = Path(directory).resolve()
    root = directory.parents[2]
    mid = directory.name
    with open_lock(directory / ".analysis.lock") as lock:
        try:
            lock_file(lock, blocking=False)
        except BlockingIOError:
            return
        if (directory / "encounters.json").is_file():
            return
        rows = list(journal(directory / "frames.jsonl"))
        if not rows:
            return
        raw = [e for e in journal(root / "events.jsonl") if e.get("match_id") == mid]
        if not any(e.get("type") == "match_ended" and e.get("source_epoch") == rows[0]["source_epoch"] for e in raw):
            return
        groups = load_library(root, only_match=mid)
        if not groups or not any(e.available for e in groups[0].clips):
            return
        full = next((e.clip for e in groups[0].clips if e.available and e.clip.kind == "full_match"
                     and e.clip.source_epoch == rows[0]["source_epoch"]), None)
        check = align_saved_film(directory, full, rows) if full else {}
        result = analyze_match(directory.parent, directory, raw, {}, check, ScoreboardWeapons(), window=window)
        _atomic_json(directory / "encounters.json", result)
        (directory.parents[1] / ".published").touch()
        from .battle_scores import build_score_chart
        if build_score_chart(root, directory, result, check=check):
            (directory.parents[1] / ".published").touch()


def read_event(kind, frames, players, count, banners):
    if kind == "death" and banners:
        visual = banners.identify(frames)
        if visual:
            # Read the specific cause from verified death panels, reducing animation and map noise.
            matching = set(visual["evidence"])
            text = event_reading(kind, [f for f in frames if f[0] in matching][:4], players, count)
            if text:
                if text["opponents"] != visual["opponents"]:
                    return None
                visual.update({key: text[key] for key in ("cause", "cause_type") if key in text})
            return visual
    return event_reading(kind, frames, players, count)


def dense_death_card(check, at, banners):
    """Inspect a bounded original-fps window without buffering the whole video or running OCR per frame."""
    if not banners or check.get("alignment_pairs", 0) < 3 or not Path(check.get("media_path", "")).is_file():
        return None
    movie = cv2.VideoCapture(str(check["media_path"]))
    try:
        fps = movie.get(cv2.CAP_PROP_FPS)
        if not math.isfinite(fps) or fps < 1:
            return None
        first = round(max(0., at-check["movie_start_relative_seconds"]-1.3)*fps)
        movie.set(cv2.CAP_PROP_POS_FRAMES, first)
        def stream():
            stride = max(1, math.ceil(fps/60))
            for n in range(round(9.2*fps)):
                if not movie.grab():
                    break
                if n % stride == 0:
                    ok, image = movie.retrieve()
                    if ok:
                        yield f"@movie/{(first+n)/fps:.3f}", image
        return banners.identify(stream())
    finally:
        movie.release()


def aligned_movie_frames(check, times):
    if check.get("alignment_pairs", 0) < 3 or not Path(check.get("media_path", "")).is_file():
        return
    movie = cv2.VideoCapture(str(check["media_path"]))
    try:
        for relative in times:
            at = relative - check["movie_start_relative_seconds"]
            if at < 0:
                continue
            movie.set(cv2.CAP_PROP_POS_MSEC, at*1000)
            ok, frame = movie.read()
            if ok:
                yield relative, f"@movie/{at:.3f}", frame
    finally:
        movie.release()


def complete_lineup(roster, lineup, hud):
    """Use unique scoreboard kits to corroborate HUD slots when a name is hard to transcribe."""
    joined = dict(lineup)
    for side in ("ally", "enemy"):
        team = [p for p in roster if p.get("team") == side]
        if len(team) != 4 or len({name_key(p["name"]) for p in team}) != 4:
            continue
        occupied = {name_key(name) for (s, _), (name, _) in joined.items() if s == side}
        for slot in range(1, 5):
            key = (side, slot)
            item = hud.get(key)
            if not item or key in joined or not all(p.get("main_weapon") for p in team):
                continue
            matches = [p for p in team if p["main_weapon"] == item["main_weapon"]]
            repeat = sum(v["main_weapon"] == item["main_weapon"] for (s, _), v in hud.items() if s == side)
            if len(matches) == repeat == 1 and name_key(matches[0]["name"]) not in occupied:
                player = matches[0]
                joined[key] = (player["name"], [*player.get("evidence", ())[:2], *item["evidence"][:2]])
                occupied.add(name_key(player["name"]))
        missing = [(side, slot) for slot in range(1, 5) if (side, slot) not in joined]
        remaining = [p for p in team if name_key(p["name"]) not in occupied]
        if len(missing) == len(remaining) == 1 and len(occupied) == 3:
            key, player = missing[0], remaining[0]
            known = hud.get(key, {}).get("main_weapon")
            if not known or not player.get("main_weapon") or known == player["main_weapon"]:
                joined[key] = (player["name"], list(player.get("evidence", ()))[:2])
    return joined


def bind_loadouts(roster, lineup, hud):
    """Join on team + unique opening name; scoreboard row numbers are not HUD slot numbers."""
    if not roster:
        roster = [{"team": team, "slot": slot, "name": name, "evidence": files}
                  for (team, slot), (name, files) in sorted(lineup.items())]
    players = tagged_players(roster)
    unbound = dict(hud)
    for p in players:
        name, side = name_key(p["name"]), p["team"]
        slots = [key for key, (player, _) in lineup.items() if key[0] == side and name_key(player) == name]
        unique = sum(other["team"] == side and name_key(other["name"]) == name for other in players) == 1
        if unique and len(slots) == 1:
            p["lineup_slot"] = slots[0][1]
            p["evidence"] = list(dict.fromkeys([*p.get("evidence", []), *lineup[slots[0]][1]]))
        if unique and len(slots) == 1 and slots[0] in hud:
            slot = slots[0]
            observed = hud[slot]["main_weapon"]
            if not p.get("main_weapon") or p["main_weapon"] == observed:
                p.update(main_weapon=observed, lineup_slot=slot[1], hud_evidence=hud[slot]["evidence"])
                if hud[slot].get("species") in ("squid", "octopus", "unknown"):
                    p["species"] = hud[slot]["species"]
                del unbound[slot]
            else:
                p["note"] = (p.get("note", "") + " 顶部图标与现有武器记录冲突。").strip()
        kit = weapon_kits().get(p.get("main_weapon"))
        if kit:
            p.update(kit_id=kit["id"], sub_weapon=kit["sub_weapon"], special_weapon=kit["special_weapon"])
    return players, [{"team": team, "slot": slot, **record} for (team, slot), record in unbound.items()]


def recorded_matchups(entry, records, start, directory, roster):
    """Read the original recording on the room worker; cache identities, never recording pixels."""
    import hashlib
    from itertools import groupby
    from .battle_attribution import journal_encounters
    from .battle_player_art import BADGE_VERSION, enrich_player_art
    from .battle_reading import has_label
    from .vision import BUILTIN_MODEL, open_adapter

    path = Path(entry.path)
    if not path.is_file():
        return {}
    clip = entry.clip
    stat = path.stat()
    encounters = journal_encounters(records, start)
    token = json.dumps([clip.match_id, clip.source_epoch, str(path), stat.st_size, stat.st_mtime_ns,
                        clip.estimated_start, start, roster, encounters], ensure_ascii=False)
    cache = Path(directory) / "cache" / "equipment-v4" / (hashlib.sha256(token.encode()).hexdigest() + ".json")
    saved = None
    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
        if not isinstance(saved.get("players"), list) or not isinstance(saved.get("events"), list):
            saved = None
        elif all(p.get("badgeRecognitionVersion") == BADGE_VERSION for p in saved["players"]):
            return saved
    except (OSError, ValueError, AttributeError):
        saved = None

    def remember(result):
        if result["players"]:
            try:
                _atomic_json(cache, result)
            except OSError:
                pass  # A read-only archive can still display the freshly read match.
        return result
    movie = cv2.VideoCapture(str(path))
    try:
        fps = movie.get(cv2.CAP_PROP_FPS)
        if not movie.isOpened() or not fps > 0:
            return saved or {}
        duration = movie.get(cv2.CAP_PROP_FRAME_COUNT) / fps
        def frames(times):
            for at in sorted(set(times)):
                if not 0 <= at < duration:
                    continue
                movie.set(cv2.CAP_PROP_POS_MSEC, at * 1000)
                ok, image = movie.read()
                if ok:
                    yield at, f"@movie/{at:.3f}", image

        offset = start - clip.estimated_start
        opening = []
        for _, file, image in frames(offset + t / 2 for t in range(-8, 24)):
            if has_label(cv2.resize(image, (949, 534), interpolation=cv2.INTER_AREA), "rule"):
                opening.append((file, image))
                if len(opening) == 8:
                    break
        if saved is not None:
            if not opening:
                return saved
            players = saved["players"]
            lineup = opening_lineup(opening, players) if any(not p.get("lineup_slot") for p in players) else None
            updated = enrich_player_art(players, opening, lineup=lineup, recognition=True)
            # A missing observation must not erase a badge already read from this recording.
            for row, old in zip(updated, players):
                if not row["badgeEvidence"] and old.get("badgeEvidence"):
                    row.update(old, badgeRecognitionVersion=BADGE_VERSION)
            return remember({**saved, "players": updated})
        times = [e["observed_at"] - clip.estimated_start + dt for e in records
                 if e.get("kind") == "results_team" and isinstance(e.get("observed_at"), (float, int))
                 for dt in (0, .5, 1, 1.5, 2)]
        if not roster:
            roster = roster_from_tables(((file, im) for _, file, im in frames(times)), ScoreboardWeapons())
        lineup = opening_lineup(opening, roster)
        hud = ModelHudWeapons().identify(frames(offset + t for t in range(17, 32)))
        lineup = complete_lineup(roster, lineup, hud)
        players, _ = bind_loadouts(roster, lineup, hud)
        found = enrich_player_art(players, opening, lineup=lineup, recognition=True)
        names = [lineup.get(("enemy", i), (None,))[0] for i in range(1, 5)]
        banners = OpponentBanners.from_opening(opening, found, ordered_names=names) if found else None
        adapter = open_adapter(BUILTIN_MODEL) if found and any(e["kind"] == "kill" for e in encounters) else None
        enriched = []
        for (at, kind), items in groupby(encounters, lambda e: (e["at"], e["kind"])):
            group = list(items)
            if not found or group[0]["cause_type"] == "environment":
                enriched.extend(group)
                continue
            until = min((e["at"] for e in encounters if e["kind"] == kind and e["at"] > at), default=duration-offset)
            offsets = ((.3, .55, .8, 1.15, 1.45, 1.8, 2.2, 2.6) if kind == "kill" else
                       (1.3, 1.8, 2.3, 2.8, 3.05, 3.25, 3.4, 3.55, 3.8, 4.1, 4.3, 4.55, 4.8))
            samples = [(file, im) for _, file, im in frames(offset + at + dt for dt in offsets if at + dt < until)]
            if kind == "kill":
                seen = read_kill_notifications(samples, found, len(group), adapter.notification_panels)
                if seen is None:
                    # Preserve the legacy reader for layouts that the row locator does not recognize.
                    seen = event_reading(kind, samples, found, len(group))
            else:
                seen = read_event(kind, samples, found, len(group), banners)
            seen = seen or {}
            pairs = bind_encounter(kind, seen.get("opponents", []), len(group), found)
            enriched.extend({**e, **pair, "cause": seen.get("cause"), "cause_type": seen.get("cause_type")}
                            for e, pair in zip(group, pairs))
    finally:
        movie.release()
    return remember({"players": found, "events": enriched})


def analyze_match(batch, directory, raw, review, check, weapons, hud_reader=None, *, rate=None, window=8):
    mid = directory.name
    records = list(journal(directory / "frames.jsonl"))
    first = records[0]
    from .battle_profile import sample_rate
    rate = rate or sample_rate(first.get("sampling_mode", "balanced"), first.get("burst_fps", 5))
    epoch = first["source_epoch"]
    if review and review.get("source_epoch") != epoch:
        raise ValueError(f"{mid} 的核对记录与采样来源不匹配")
    if check and (check.get("match_id") != mid or check.get("source_epoch", epoch) != epoch):
        raise ValueError("整局回测属于其他对局")
    zero = first["observed_at"] - first["relative_seconds"]
    frames = [(r, directory / r["file"]) for r in records if r.get("source_epoch") == epoch]
    frames.extend((r, directory / "hd" / r["file"]) for r in journal(directory / "hd" / "frames.jsonl")
                  if r.get("match_id") == mid and r.get("source_epoch", epoch) == epoch)

    def read(candidates):
        for row, path in candidates:
            if sample_path(batch, path) and (image := read_image(str(path))) is not None:
                yield path.relative_to(batch).as_posix(), image

    roster = review.get("players")
    if roster is None:
        tables = [(r, p) for r, p in frames if r.get("cue") == "results_team" or
                  r.get("sample_stage") == "team" or "results_team" in r.get("triggers", ())]
        # High-resolution frames first. Check more than the trigger frame, which may be fading in.
        tables.sort(key=lambda pair: (-pair[0].get("frame_width", 0), "hd" not in pair[1].parts, pair[0]["relative_seconds"]))
        roster = roster_from_tables(read(tables), weapons)
    lineup = {(p["team"], p["lineup_slot"]): (p["name"], p.get("evidence", [])[:1])
              for p in roster if p.get("lineup_slot") in (1, 2, 3, 4)}
    if len(lineup) < 8:
        opening = sorted(((r, p) for r, p in frames if -5 <= r["relative_seconds"] < 8),
                         key=lambda rp: (-rp[0].get("frame_width", 0), "hd" not in rp[1].parts, rp[0]["relative_seconds"]))
        lineup = {**opening_lineup(read(opening), roster), **lineup}
        if any(("enemy", i) not in lineup for i in range(1, 5)):
            deaths = sorted({e["observed_at"] for e in raw if e.get("match_id") == mid and e.get("source_epoch") == epoch
                             and e.get("type") == "detection" and e.get("kind") == "death" and not e.get("uncertain")})
            def death_windows():
                for at in deaths:
                    candidates = sorted(((r, p) for r, p in frames if 1 <= r["observed_at"]-at <= 5.5),
                                        key=lambda rp: rp[0]["observed_at"])
                    spaced = []
                    for row, path in candidates:
                        if not spaced or row["observed_at"]-spaced[-1][0]["observed_at"] >= .25:
                            spaced.append((row, path))
                    yield list(read(spaced[:12]))

            lineup.update(names_from_death_cards(read(opening), death_windows(), lineup, roster))
    def native_sample(pair):
        row, path = pair
        return ("hd" in path.parts or row.get("origin") == "full_match"
                or row.get("frame_width", 0) > 960)

    def sample_hud(candidates):
        last = -math.inf
        for row, path in sorted(candidates, key=lambda item: item[0]["relative_seconds"]):
            at = row["relative_seconds"]
            if at - last < 1.0:
                continue
            for file, image in read([(row, path)]):
                last = at
                yield at, file, image

    if hud_reader is None:
        hud_reader = ModelHudWeapons()
    window_frames = [pair for pair in frames if 16 <= pair[0]["relative_seconds"] <= 31]
    hud = hud_reader.identify(sample_hud(pair for pair in window_frames if native_sample(pair)))
    # Use the recorded source when only scaled or incomplete evidence was archived.
    # Contradictory reads from separate sources leave the slot unresolved.
    conflicts = set()
    for samples in (aligned_movie_frames(check, (17, 19, 21, 23, 25, 27, 29)),
                    sample_hud(pair for pair in window_frames if not native_sample(pair))):
        if len(hud) == 8:
            break
        fallback = hud_reader.identify(samples)
        conflicts.update(key for key in hud.keys() & fallback.keys()
                         if hud[key]["main_weapon"] != fallback[key]["main_weapon"])
        hud = {key: value for key, value in {**fallback, **hud}.items() if key not in conflicts}
    lineup = complete_lineup(roster, lineup, hud)
    players, unbound_hud = bind_loadouts(roster, lineup, hud)
    from .battle_player_art import enrich_player_art
    opening_art = [(r, p) for r, p in frames if -8 <= r["relative_seconds"] < 12]
    def art_evidence():
        yield from read(pair for pair in opening_art if native_sample(pair))
        for _, file, image in aligned_movie_frames(check, (n / 2 for n in range(-10, 17))):
            yield file, image
        yield from read(pair for pair in opening_art if not native_sample(pair))
    players = enrich_player_art(players, art_evidence(), lineup=lineup, recognition=True)
    if players and not any(p.get("self") for p in players):
        awards = [e["observed_at"] for e in raw if e.get("match_id") == mid and e.get("source_epoch") == epoch
                  and e.get("type") == "detection" and e.get("kind") == "results_personal" and not e.get("uncertain")]
        personal = [(r, p) for r, p in frames if r.get("sample_stage") == "personal"
                    or any(-1.5 <= r["observed_at"]-at <= 4. for at in awards)]
        personal.sort(key=lambda item: min((abs(item[0]["observed_at"]-at) for at in awards), default=0))
        identified = personal_player(read(personal), players)
        if not identified and awards:
            at = min(awards) - zero
            dense = aligned_movie_frames(check, [at+offset for offset in (-.35, -.2, -.05, .1, .3, .5)])
            identified = personal_player(((file, image) for _, file, image in dense), players)
        if identified:
            name, evidence = identified
            candidates = [p for p in players if p["team"] == "ally" and p["name"] == name]
            if len(candidates) == 1:
                candidates[0].update(self=True, self_evidence=evidence)
    events = []
    seen = set()
    for e in raw:
        if (e.get("type") != "detection" or e.get("match_id") != mid or e.get("source_epoch") != epoch
                or e.get("uncertain") or e.get("kind") not in {"kill", "death"}):
            continue
        marker = (e["kind"], e["observed_at"])
        if marker not in seen:
            seen.add(marker)
            events.append({"kind": e["kind"], "at": round(e["observed_at"]-zero, 3),
                           "count": int(e.get("count", 1)), "origin": "journal",
                           "environment": "death_environment" in e.get("reason", "")})
    add_environment_events(events, check)
    verified = {(r["kind"], r["at"]): r for r in review.get("observations", [])}
    banners = None
    if players and any(e["kind"] == "death" and not e["environment"] and (e["kind"], e["at"]) not in verified for e in events):
        opening = [(r, p) for r, p in frames if -8 < r["relative_seconds"] < 12]
        names = [lineup.get(("enemy", slot), (None,))[0] for slot in range(1, 5)]
        banners = OpponentBanners.from_opening(read(opening), players, review.get("opening_banners"), names)
    encounters = []
    for e in sorted(events, key=lambda row: row["at"]):
        t, kind, count = e["at"], e["kind"], e["count"]
        # Review entries are keyed by time and kind, never by their position in a mutable event list.
        sighting = verified.pop((kind, t), None)
        if sighting is None:
            end = 6.5 if kind == "death" else 2.0
            if kind == "kill":
                next_kill = min((other["at"] for other in events if other["kind"] == "kill" and other["at"] > t),
                                default=t + end)
                end = min(end, next_kill - t)
            candidates = sorted(((r, p) for r, p in frames if t <= r["relative_seconds"] < t+end),
                                key=lambda pair: pair[0]["observed_at"])
            # Leave enough space between observations to avoid counting the same frame twice.
            distinct = []
            for candidate in candidates:
                if not distinct or candidate[0]["observed_at"] - distinct[-1][0]["observed_at"] >= .98/rate.burst:
                    distinct.append(candidate)
            images = list(read(distinct))
            if players and not e["environment"]:
                sighting = read_event(kind, images, players, count, banners)
                if not sighting and check:
                    film = movie_window(check, t, end, min(8,rate.burst))
                    sighting = read_event(kind, film, players, count, banners)
                if not sighting and kind == "death" and rate.burst >= 10:
                    sighting = dense_death_card(check, t, banners)
            if not sighting:
                sighting = {"evidence": [p.relative_to(batch).as_posix() for _, p in distinct[:1]]}
        environment = e["environment"] or sighting.get("cause_type") == "environment"
        names = [] if environment else sighting.get("opponents", [])
        for pair in bind_encounter(kind, names, count, players):
            encounters.append({"at": t, "kind": kind, **pair, "cause": sighting.get("cause"),
                               "cause_type": "environment" if environment else sighting.get("cause_type"),
                               "evidence": [p for p in sighting.get("evidence", []) if not p.startswith("@movie/")],
                               "movie_evidence_seconds": [float(p[7:]) for p in sighting.get("evidence", [])
                                                          if p.startswith("@movie/")],
                               "note": sighting.get("note"),
                               "origin": e["origin"], "confidence": e.get("confidence"),
                               "reading": sighting.get("source", "unresolved")})
    if verified:
        raise ValueError(f"{mid} 的核对条目与事件时刻不匹配，请检查采样或整局回测记录")
    starts = (event for event in raw if event.get("type") == "match_start" and event.get("match_id") == mid
              and event.get("source_epoch") == epoch)
    result = {"match_id": mid, "title": event_only_title(mid, starts), "source_epoch": epoch,
            "first_observed_at": zero, "players": players, "media_path": check.get("media_path"),
            "events": encounters, "unbound_hud": unbound_hud, "review_note": review.get("note"), "settlement_deaths": review.get("settlement_deaths"),
            "settlement_evidence": review.get("settlement_evidence", []),
            "backtest": {k: check[k] for k in ("source", "movie_frames_tested", "movie_start_relative_seconds",
                         "alignment_pairs", "original_sample_count", "resampled", "stage_evidence",
                         "identity_verification", "automatic_verification") if k in check},
            "kill_counts": {key: sum(e["count"] for e in check[key] if e["kind"] == "kill")
                            for key in ("before", "after") if key in check},
            "death_counts": {key: sum(e["count"] for e in check[key] if e["kind"] == "death")
                             for key in ("before", "after") if key in check}}
    duration = next((r["at"]-zero for r in raw if r.get("type") == "match_ended" and r.get("match_id") == mid
                     and r.get("source_epoch") == epoch and isinstance(r.get("at"), (int, float))), 0)
    result["wipes"] = movie_wipes(check, duration)
    result["story"] = build_story(mid, raw, result, window=window, wipes=result["wipes"])
    return result


def analyze_batch(batch, output, review_file=None, rechecks=None, *, publish=False, rate=None, window=8):
    batch, output = Path(batch).resolve(), Path(output).resolve()
    source = Path(review_file) if review_file else batch / "review.json"
    review = json.loads(source.read_text(encoding="utf-8"))["matches"] if source.is_file() else {}
    if review_file and not source.is_file():
        raise ValueError("找不到指定的核对文件")
    paths = sorted(batch.glob("*/frames.jsonl"))
    if not paths:
        raise ValueError("此目录没有对局采样索引")
    ids = {p.parent.name for p in paths}
    raw = [r for r in journal(batch.parent.parent / "events.jsonl") if r.get("match_id") in ids]
    rechecks = Path(rechecks) if rechecks else batch / "rechecks"
    weapons, hud = ScoreboardWeapons(), ModelHudWeapons()
    matches = []
    for path in paths:
        mid = path.parent.name
        check_path = rechecks / f"{mid}.json"
        check = json.loads(check_path.read_text(encoding="utf-8")) if check_path.is_file() else {}
        matches.append(analyze_match(batch, path.parent, raw, review.get(mid, {}), check, weapons, hud,
                                     rate=rate, window=window))
    matches.sort(key=lambda m: m["first_observed_at"])
    output.mkdir(parents=True, exist_ok=True)
    result = {"schema": 1, "batch": batch.name, "matches": matches}
    _atomic_json(output / "encounters.json", result)
    if any(m["story"] for m in matches):
        subprocess.run([sys.executable, "-m", "splatreplay.battle_chart", str(output / "encounters.json")],
                       env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, creationflags=BACKGROUND_PROCESS_FLAGS, check=True, timeout=45)
    (output / "index.html").write_text(report_html(matches, batch, output), encoding="utf-8")
    if publish:
        for match in matches:
            _atomic_json(batch / match["match_id"] / "encounters.json", match)
            if batch.parent.name == "battle-samples":
                from .battle_scores import build_score_chart
                check_path = rechecks / (match["match_id"] + ".json")
                check = json.loads(check_path.read_text(encoding="utf-8")) if check_path.is_file() else {}
                build_score_chart(batch.parent.parent, batch / match["match_id"], match, check=check)
        if batch.parent.name == "battle-samples":
            (batch.parent / ".published").touch()
    return {"matches": len(matches), "encounters": sum(len(m["events"]) for m in matches), "report": output / "index.html"}


def _report_href(target, folder):
    """Sibling files stay portable; recordings on a different volume need a file URI."""
    try:
        return quote(target.relative_to(folder, walk_up=True).as_posix())
    except ValueError:
        return target.as_uri()


def report_html(matches, batch, folder):
    def esc(value):
        return escape(str(value), quote=True)

    def links(paths, media=None):
        result = []
        for name in paths:
            if name.startswith("@movie/") and media:
                url = _report_href(Path(media).absolute(), folder.absolute()) + f"#t={float(name[7:]):.3f}"
            elif path := sample_path(batch, name):
                url = _report_href(path, folder.absolute())
            else:
                continue
            result.append(f'<a href="{url}">画面{len(result)+1}</a>')
        return " · ".join(result) or "—"

    sections = []
    for index, match in enumerate(matches, 1):
        players = {p["id"]: p for p in match["players"]}
        story = story_for_display(match["story"], players.values()) if match.get("story") else {}
        chart = ""
        if story:
            image = f"timeline-{index}"
            chart = (f'<figure><picture><source media="(max-width: 620px) and (prefers-color-scheme: dark)" '
                     f'srcset="{image}-dark-narrow.svg"><source media="(max-width: 620px)" '
                     f'srcset="{image}-narrow.svg"><source media="(prefers-color-scheme: dark)" '
                     f'srcset="{image}-dark.svg"><img src="{image}.svg" width="900" '
                     'alt="本人和四名对手的交手时间图"></picture></figure>')
            if story["rivals"]:
                chart += '<p class="chart-description">' + '　'.join(f'{esc(r["label"])} · {esc(r["name"])}（我击倒 {r["kills"]} 次，被击倒 {r["deaths"]} 次）'
                                         for r in story["rivals"]) + '</p>'
            for wipe in match.get("wipes", ()):
                side = "我方" if wipe["side"] == "ally" else "对方"
                evidence = links([f'@movie/{wipe["movie_second"]}'], match.get("media_path"))
                chart += f'<p>{int(wipe["at"])//60:02}:{wipe["at"]%60:04.1f}　{side}团灭 · {evidence}</p>'
        tags = {(e["kind"], e["at"], e.get("opponent")): e["tags"] for e in story.get("events", ())}
        roster = []
        for p in players.values():
            side = "本人" if p.get("self") else ("队友" if p["team"] == "ally" else "对手")
            sources = links(p.get("evidence", []), match.get("media_path"))
            if p.get("hud_evidence"):
                sources += "<small>顶部图标 " + links(p["hud_evidence"], match.get("media_path")) + "</small>"
            if p.get("self_evidence"):
                sources += "<small>本人名牌 " + links(p["self_evidence"], match.get("media_path")) + "</small>"
            name = opponent_label(p.get("name"), p["id"]) if p["team"] == "enemy" else p["name"]
            roster.append(f'<tr><td>{side}</td><th>{esc(name)}</th><td>{esc(p.get("main_weapon") or "未知")}</td>'
                          f'<td>{esc(p.get("sub_weapon") or "—")}</td><td>{esc(p.get("special_weapon") or "—")}</td>'
                          f'<td>{esc(p.get("note",""))}</td><td>{sources}</td></tr>')
        for slot in match.get("unbound_hud", []):
            side = "我方" if slot["team"] == "ally" else "对方"
            kit = weapon_kits()[slot["main_weapon"]]
            roster.append(f'<tr><td>{side} {slot["slot"]}</td><th>名字未对应</th><td>{esc(slot["main_weapon"])}</td>'
                          f'<td>{esc(kit["sub_weapon"])}</td><td>{esc(kit["special_weapon"])}</td>'
                          f'<td>仅识别到顶部图标</td><td>{links(slot["evidence"],match.get("media_path"))}</td></tr>')
        rows = []
        counts = Counter(e["kind"] for e in match["events"])
        for e in match["events"]:
            opponent = players.get(e["opponent"], {})
            t = e["at"]
            clock = f"{int(t)//60:02}:{t%60:04.1f}"
            environment = e["cause_type"] == "environment"
            other = "环境" if environment else esc(opponent_label(opponent.get("name"), e["opponent"]))
            kind = "本人击倒" if e["kind"] == "kill" else "本人阵亡"
            if marks := tags.get((e["kind"], t, e["opponent"])):
                kind += " · " + esc(" / ".join(marks))
            causes = {"main": "主武器", "sub": "副武器", "special": "特殊武器", "environment": "环境"}
            cause = esc(e["cause"]) if e["cause"] else "—"
            if e["cause"] and e["cause_type"] in causes:
                cause += f' <small>{causes[e["cause_type"]]}</small>'
            note = f'<small>{esc(e["note"])}</small>' if e.get("note") else ""
            evidence = links(e["evidence"])
            if e.get("movie_evidence_seconds") and match.get("media_path"):
                moment = e["movie_evidence_seconds"][0]
                uri = _report_href(Path(match["media_path"]).absolute(), folder.absolute())
                evidence = f'<a href="{uri}#t={moment:.2f}">整局画面</a>'
            rows.append(f'<tr><td>{clock}</td><td>{kind}</td><th>{other}</th><td>{esc(opponent.get("main_weapon") or "—")}</td>'
                        f'<td>{cause}{note}</td><td>{evidence}</td></tr>')
        check = match["backtest"]
        replay = ""
        if check:
            dc, kc = match["death_counts"], match["kill_counts"]
            deaths = match.get("settlement_deaths")
            replay = (f'<p>整局解码 {check["movie_frames_tested"]} 帧，按 5 fps 对照。'
                      f'击倒 {kc.get("before","—")} → {kc.get("after","—")}，阵亡 {dc.get("before","—")} → {dc.get("after","—")}。'
                      f'游戏结算阵亡 {esc(deaths if deaths is not None else "—")} 次。</p>')
            if check.get("source") == "full_match":
                replay += f'<p>从整局录像取证，用 {check["alignment_pairs"]} 处事件将帧与日志对齐。</p>'
            elif "resampled" in check:
                stages = check["resampled"]
                saved = " · ".join(f'{title} {stages.get(key,0)} 张' for key, title in
                                   (("combat","对局"), ("finish","终场"), ("personal","个人结算"), ("team","团队结算")))
                replay += f'<p>{saved}。结算画面 {links(check.get("stage_evidence", {}).values())}</p>'
        quality = check.get("identity_verification")
        if quality:
            replay += (f'<p>用已核对的本局阵容与开场名牌独立重跑身份匹配，自动正确关联 {quality["correct"]} 次，'
                       f'未知 {quality["unknown"]} 次，误配 {quality["wrong"]} 次。环境阵亡单列。</p>')
        automatic = check.get("automatic_verification")
        if automatic:
            replay += (f'<p>全自动回测从录像和事件日志开始。读出顶部武器 {automatic["hud"]}/8，'
                       f'正确对应玩家与武器 {automatic["roster"]}/8。交手对象正确 {automatic["correct"]} 次，'
                       f'未知 {automatic["unknown"]} 次，误配 {automatic["wrong"]} 次。</p>')
        summary_class = "chart-description" if story else "lead"
        sections.append(f'<section id="m{index}"><h2>{esc(match.get("title") or match["match_id"][:6])}</h2>'
                        f'<p class="{summary_class}">{counts["kill"]} 次本人击倒 · {counts["death"]} 次本人阵亡</p>{chart}'
                        f'<p>{esc(match["review_note"] or "")}</p>{replay}<p>结算证据 {links(match["settlement_evidence"])} </p>'
                        '<h3>双方阵容</h3><div><table><thead><tr><th>队伍</th><th>玩家</th><th>主武器</th>'
                        f'<th>副武器</th><th>特殊武器</th><th>备注</th><th>证据</th></tr></thead><tbody>{"".join(roster)}</tbody></table></div>'
                        '<h3>逐次交手</h3><div><table><thead><tr><th>本局时间</th><th>事件</th><th>交手对象</th>'
                        f'<th>对手主武器</th><th>阵亡原因</th><th>证据</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div></section>')
    nav = "　".join(f'<a href="#m{i}">{esc(match.get("title") or match["match_id"][:6])}</a>'
                  for i, match in enumerate(matches, 1))
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SplaReplay · 战况分析</title><style>
:root{color-scheme:light dark}body{font:16px/1.6 system-ui,sans-serif;max-width:1080px;margin:auto;padding:24px}
section{margin:36px 0 70px}h1,h2,h3{line-height:1.3}h1{font-size:2.2em}h2{margin-bottom:0}.lead{font-weight:650}
figure{margin:20px 0}figure img{display:block;width:100%;height:auto}
.chart-description{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
@media(max-width:620px){body{padding:16px}figure{margin:14px 0}}
div{overflow:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th,td{text-align:left;padding:9px 12px;border-bottom:1px solid #8886;white-space:nowrap}td small{display:block}small{font-weight:normal;opacity:.76}a{color:LinkText}p{max-width:80ch}
</style><h1>战况分析</h1><p>时间从回放助手首次识别该局算起。每一行是本人的一次击倒或阵亡，可以点开画面核对。击倒采用本人通知口径，结算中的击倒与助攻可能合计。未知表示画面不足以指认对手。</p>""" + nav + "".join(sections) + """
<footer>武器名称与本地匹配特征参考 <a href="https://leanny.github.io/splat3/database.html">Splatoon 3 Weapon and Gear Database</a>。所有对局画面和玩家名均在本机处理。</footer></html>"""
