"""Read the Chinese in-game objective scoreboard from offline evidence."""
from __future__ import annotations

from bisect import bisect_right
from functools import lru_cache
import json
import math
from pathlib import Path

import cv2
import numpy as np

from .hud_text import digit_class, marker_scores, marker_size
from .image_files import read_image
from .battle_clock import read_clock, verify_clock_samples
from .calibration import _atomic_json
from .vision import BUILTIN_MODEL, open_adapter, crop

FIELDS = ("ally", "enemy", "ally_penalty", "enemy_penalty")
PENALTY_MODES = {"zones", "clams"}
MODES = {"match_intro_ranked_rule": "tower", "match_intro_rainmaker_rule": "rainmaker",
         "match_intro_zones_rule": "zones", "match_intro_clam_rule": "clams", "match_intro_turf_rule": "turf"}


def _scope_ids(match_id, source_epoch):
    return all(isinstance(s, str) and 0 < len(s) <= 128 and
               all(c.isalnum() or c in "-_" for c in s) for s in (match_id, source_epoch))


def unknown_score():
    return dict.fromkeys(FIELDS)


@lru_cache(maxsize=1)
def _intro_rules():
    reader = open_adapter(BUILTIN_MODEL)
    return reader, [rule for rule in reader.rules if rule["name"] in MODES]


def read_mode(image):
    reader, rules = _intro_rules()
    game = reader.game_image(image)
    gray = cv2.cvtColor(game, cv2.COLOR_BGR2GRAY)
    found = [MODES[r["name"]] for r in rules if all(
        reader._evidence_score(crop(gray, e["roi"]), e) >= e["threshold"]
        for e in r["evidence"])]
    return found[0] if len(found) == 1 else None


def hud_crop(frame):
    """Keep the scoreboard at 1080p reference coordinates without resizing the entire frame."""
    height, width = frame.shape[:2]
    if abs(width / height - 16 / 9) > .04:
        return None
    area = frame[:round(height * 300/1080), round(width * 660/1920):round(width * 1260/1920)]
    return cv2.resize(area, (600, 300), interpolation=cv2.INTER_LINEAR)


def _parts(mask, min_height, max_height, min_width, max_width):
    count, ids, stats, _ = cv2.connectedComponentsWithStats(mask)
    parts = []
    for i in range(1, count):
        x, y, w, h, area = stats[i]
        if min_height <= h <= max_height and min_width <= w <= max_width and area > w*h*.24:
            shape = np.uint8(ids[y:y+h, x:x+w] == i)
            parts.append((int(x), int(y), shape))
    return sorted(parts, key=lambda p: p[0])


def _feature(mask):
    # Preserve aspect ratio so a thin 1 cannot become a wide digit.
    h, w = mask.shape
    output = np.zeros((40, 42), np.uint8)
    scaled = cv2.resize(mask * 255, (max(1, round(36*w/h)), 36), interpolation=cv2.INTER_AREA)
    width = min(output.shape[1], scaled.shape[1])
    output[2:38, :width] = scaled[:, :width]
    return output


def _classify(shape, kind):
    return digit_class(_feature(shape), kind)


def _number(parts, kind, center, max_number):
    if not 1 <= len(parts) <= 3:
        return None
    left = parts[0][0]
    right = parts[-1][0] + parts[-1][2].shape[1]
    if abs((left + right)/2 - center) > 7:
        return None
    digits = [_classify(shape, kind) for _, _, shape in parts]
    if None in digits or len(digits) > 1 and digits[0] == "0":
        return None
    number = int("".join(digits))
    return number if 0 <= number <= max_number else None


def _main_reading(image, side):
    """Anchor on the 剩余 caption. Its position also determines the digit baseline."""
    center = 190 if side == "ally" else 410
    left = center - 43
    roi = image[117:167, left:left+86]
    # Digits are team-coloured on an inactive black tile and white on a coloured active tile.
    readings, captions = [], []
    for active, (channel, threshold) in enumerate(((roi.max(2), 125), (roi.min(2), 195))):
        mask = np.uint8(channel > threshold)
        label = "labels" + str(active)
        _, confidence, _, (x, y) = cv2.minMaxLoc(marker_scores(mask, label))
        if confidence < (.53 if active else .67):
            continue
        cx, top = left+x+marker_size(label)[0]//2, 117+y
        if top + 77 >= image.shape[0] or not 49 <= cx <= image.shape[1]-49:
            continue
        digit_region = image[top+22:top+77, cx-49:cx+49]
        value = digit_region.min(2) if active else digit_region.max(2)
        parts = _parts(np.uint8(value > threshold), 35, 50, 7, 32)
        count = _number(parts, "main", 49, 100)
        if confidence >= .77 and abs(cx-center) <= 6:
            captions.append((round(confidence, 3), None, cx, top, bool(active)))
        if count is not None:
            readings.append((round(confidence, 3), count, cx, top, bool(active)))
    if readings and len({r[1] for r in readings}) == 1:
        return max(readings)
    return max(captions) if captions else None


def _penalty_number(symbols):
    pluses = [(x, y, shape) for x, y, shape in symbols if 12 <= x <= 37 and
              14 <= shape.shape[0] <= 21 and 14 <= shape.shape[1] <= 21 and
              _classify(shape, "pen") == "+"]
    if len(pluses) != 1:
        return None
    x, y, plus = pluses[0]
    digits = [(px, shape) for px, py, shape in symbols if x + plus.shape[1] <= px <= x + 64 and
              abs((py+shape.shape[0]/2)-(y+plus.shape[0]/2)) <= 3 and 23 <= shape.shape[0] <= 31]
    if not 1 <= len(digits) <= 3:
        return None
    if abs((x+digits[-1][0]+digits[-1][1].shape[1])/2 - 52) > 6:
        return None
    chars = [_classify(shape, "pen") for _, shape in digits]
    if any(ch is None or ch == "+" for ch in chars) or chars[0] == "0":
        return None
    return int("".join(chars))


def _penalty(image, cx, top, side):
    center = cx + (24 if side == "ally" else -24)
    roi = image[top+82:top+127, center-52:center+52]
    if roi.shape[:2] != (45, 104) or top + 142 > image.shape[0]:
        return None
    white = roi.min(2)
    symbols = _parts(np.uint8(white > 195), 15, 31, 5, 22)
    reading = _penalty_number(symbols)
    if reading is not None:
        return reading

    # Compression or a flashing HUD can erase the thin strokes of the plus.
    # Recover only a complete, identically positioned +number read at two contrasts.
    readings = []
    for threshold in (180, 165, 150):
        value = _penalty_number(_parts(np.uint8(white > threshold), 15, 31, 5, 22))
        if value is not None:
            readings.append(value)
    if readings:
        return readings[0] if len(readings) >= 2 and len(set(readings)) == 1 else None

    # A dark or occluded capsule is unknown. Zero needs the background to show through.
    interior = roi[10:36, 20:84]
    dark = interior.max(2) < 90
    textured = np.percentile(interior, 90, axis=(0, 1)) - np.percentile(interior, 10, axis=(0, 1))
    band = image[top+76:top+142, center-20:center+20].max(2).astype(np.float32)
    step = band[:-7] - band[7:]
    capsule = (step[2:15].mean(1).max() > 22 or -step[41:56].mean(1).min() > 22)
    return 0 if (not capsule and dark.mean() < .42 and textured.max() > 18 and
                 not any(10 <= x <= 72 for x, _, _ in symbols)) else None


def _team_hue(region):
    hsv = cv2.cvtColor(region, cv2.COLOR_BGR2HSV)
    vivid = (hsv[:, :, 1] >= 110) & (hsv[:, :, 2] >= 105)
    if vivid.mean() < .08:
        return None
    hist = np.bincount(hsv[:, :, 0][vivid], minlength=180)
    peaks = sum(np.roll(hist, shift) for shift in range(-5, 6))
    return int(peaks.argmax()) if peaks.max() >= vivid.sum()*.40 else None


def _hue_distance(a, b):
    return min(abs(a-b), 180-abs(a-b))


def _track_scores(frame):
    # Tower and Rainmaker attach the best counts to moving markers along the route.
    # The badge to the left can belong to the enemy. Match badge ink to the team's icons.
    score = unknown_score()
    height, width = frame.shape[:2]
    stripe = frame[:round(height*280/1080), round(width*440/1920):round(width*1480/1920)]
    stripe = cv2.resize(stripe, (1040, 280), interpolation=cv2.INTER_LINEAR)
    hues = [_team_hue(stripe[28:97, left:left+325]) for left in (99, 627)]
    if None in hues or _hue_distance(*hues) < 18:
        return score
    band = np.uint8(stripe[176:230].min(2) > 195)
    matched = marker_scores(band, "track_labels")
    # The number baseline and independent team hue also constrain moving markers.
    positions = zip(*np.where(matched >= .30))
    readings = {"ally": set(), "enemy": set()}
    for top, left in positions:
        cx, y = int(left)+16, int(top)+176
        if not 48 <= cx < stripe.shape[1]-48:
            continue
        area = stripe[y+23:y+70, cx-39:cx+39]
        parts = _parts(np.uint8(area.min(2) > 195), 25, 41, 5, 25)
        count = _number(parts, "track", 39, 100)
        hue = _team_hue(area)
        if count is None or hue is None:
            continue
        distances = [_hue_distance(hue, team) for team in hues]
        if min(distances) < 10 and abs(distances[0]-distances[1]) > 12:
            readings[("ally", "enemy")[distances.index(min(distances))]].add(count)
    for side, values in readings.items():
        if len(values) == 1:
            score[side] = values.pop()
    return score


def read_score_frame(frame, mode, *, include_control=False):
    if frame is None or abs(frame.shape[1]/frame.shape[0] - 16/9) > .04:
        return unknown_score()
    if mode in {"tower", "rainmaker"}:
        return _track_scores(frame)
    return read_score_hud(hud_crop(frame), mode, include_control=include_control)


def read_score_hud(image, mode, *, include_control=False):
    score = unknown_score()
    if mode not in PENALTY_MODES or image is None:
        return score
    lit = {}
    for side in ("ally", "enemy"):
        reading = _main_reading(image, side)
        if reading:
            _, score[side], cx, top, active = reading
            penalty = _penalty(image, cx, top, side)
            if score[side] is not None or penalty:
                score[side + "_penalty"] = penalty
            if score[side] is not None:
                lit[side] = active
    if include_control and mode == "zones" and len(lit) == 2 and not all(lit.values()):
        score["zone_control"] = next((side for side in lit if lit[side]), "neutral")
    return score


def score_chart_data(data_dir, match_id, source_epoch):
    """Read a rebuildable per-game cache, scoped to the capture epoch."""
    if not _scope_ids(match_id, source_epoch):
        return None
    path = Path(data_dir) / "cache" / "battle-scores" / source_epoch / (match_id + ".json")
    try:
        chart = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    if (not isinstance(chart, dict) or chart.get("schema") != 1 or chart.get("match_id") != match_id
            or chart.get("source_epoch") != source_epoch or chart.get("mode") not in MODES.values()
            or not isinstance(chart.get("samples"), list)):
        return None
    period = chart.get("sample_period")
    if type(period) not in (float, int) or not math.isfinite(period) or not 0 < period <= 1:
        return None
    previous = -1.
    for sample in chart["samples"]:
        if not isinstance(sample, dict):
            return None
        t = sample.get("at")
        if type(t) not in (float, int) or not math.isfinite(t) or t < 0 or t < previous:
            return None
        previous = t
        for key in FIELDS:
            value = sample.get(key)
            maximum = 999 if key.endswith("penalty") else 100
            if value is not None and (type(value) is not int or not 0 <= value <= maximum):
                return None
        remaining = sample.get("remaining_sec")
        if remaining is not None and (type(remaining) is not int or not 0 <= remaining <= 300):
            return None
        if "overtime" in sample and type(sample["overtime"]) is not bool:
            return None
    return chart


def _save_score_chart(data_dir, scope, origin, mode, source, samples):
    if not _scope_ids(*scope) or mode == "turf" or not any(
            row["ally"] is not None or row["enemy"] is not None for row in samples):
        return None
    match_id, epoch = scope
    _consistent_counts(samples)
    verify_clock_samples(samples)
    chart = {"schema": 1, "clock_version": 1, "match_id": match_id, "source_epoch": epoch,
             "mode": mode, "penalty_applicable": mode in PENALTY_MODES, "source": source,
             "observed_origin": origin, "sample_period": 1., "samples": samples}
    _atomic_json(Path(data_dir) / "cache" / "battle-scores" / epoch / (match_id + ".json"), chart)
    return chart


class LiveScoreRecorder:
    """Keep only numeric HUD observations for ordinary matches, at one sample per second."""

    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.scope = None

    def observe(self, scope, phase, frame, at):
        if scope != self.scope:
            self.scope, self.origin = scope, at
            self.next_sample = at
            self.rules = {}
            self.samples = []
            self.finished = False
        if self.finished or not _scope_ids(*scope):
            return
        if phase == "ended":
            self.finished = True
            if len(self.rules) == 1:
                mode, hits = next(iter(self.rules.items()))
                if hits >= 2:
                    _save_score_chart(self.data_dir, scope, self.origin, mode, "live_hud", self.samples)
            return
        if phase != "in_match" or frame is None or at < self.next_sample or at - self.origin >= 7200:
            return
        self.next_sample = at + (.5 if at - self.origin <= 12 else 1.)
        if at - self.origin <= 12 and (mode := read_mode(frame)):
            self.rules[mode] = self.rules.get(mode, 0) + 1
        if len(self.rules) == 1:
            mode, hits = next(iter(self.rules.items()))
            if hits >= 2 and mode != "turf":
                self.samples.append({"at": round(at - self.origin, 3),
                                     **read_score_frame(frame, mode, include_control=True),
                                     **read_clock(hud_crop(frame))})


def score_at(chart, at):
    """Return the last observation for at most one sampling interval; preserve explicit gaps."""
    if not chart or chart.get("mode") == "turf" or not isinstance(at, (float, int)) or not math.isfinite(at):
        return unknown_score()
    samples = chart.get("samples", [])
    index = bisect_right(samples, at, key=lambda item: item["at"]) - 1
    if index < 0:
        return unknown_score()
    sample = samples[index]
    if at - sample["at"] >= min(1., chart.get("sample_period", 1.)):
        return unknown_score()
    return {key: sample.get(key) for key in FIELDS}


def _consistent_counts(samples):
    # Both teams' displayed *best* remaining counts can only fall. Keep a reading
    # only when it is unambiguous among the longest nonincreasing subsequences.
    for side in ("ally", "enemy"):
        penalty = side + "_penalty"
        for previous, row, following in zip(samples, samples[1:], samples[2:]):
            if (row[penalty] == 0 and previous[penalty] and following[penalty] and
                    previous[side] == row[side] == following[side] and following["at"]-previous["at"] <= 2.1):
                row[penalty] = None
        observed = [s for s in samples if s[side] is not None]
        if not observed:
            continue
        counts = [s[side] for s in observed]
        prefixes = []
        longest = [0] * 101
        for value in counts:
            depth = 1 + max(longest[value:])
            prefixes.append(depth)
            longest[value] = depth
        length = max(longest)
        longest = [0] * 101
        candidates = {}
        for i in range(len(counts)-1, -1, -1):
            value = counts[i]
            tail = 1 + max(longest[:value+1])
            longest[value] = tail
            if prefixes[i] + tail - 1 == length:
                candidates.setdefault(prefixes[i], []).append(i)
        certain = {indices[0] for indices in candidates.values() if len(indices) == 1}
        for i, sample in enumerate(observed):
            if i not in certain:
                sample[side] = None


def _movie_scores(path, offset, duration, mode):
    reader = cv2.VideoCapture(str(path))
    samples = []
    try:
        fps = reader.get(cv2.CAP_PROP_FPS)
        if not reader.isOpened() or not math.isfinite(fps) or fps <= 0:
            return samples
        stop = min(reader.get(cv2.CAP_PROP_FRAME_COUNT)/fps, duration-offset)
        previous = -1.
        for t in range(max(0, math.ceil(-offset)), math.ceil(stop)):
            if not reader.set(cv2.CAP_PROP_POS_MSEC, t*1000):
                return []
            ok, frame = reader.read()
            if not ok:
                return []
            stamp = reader.get(cv2.CAP_PROP_POS_MSEC) / 1000
            if not math.isfinite(stamp) or abs(stamp-t) > 1/fps+.001 or stamp <= previous:
                return []
            previous = stamp
            samples.append({"at": round(offset+stamp, 3), "movie_second": round(stamp, 3),
                            **read_score_frame(frame, mode, include_control=True), **read_clock(hud_crop(frame))})
    finally:
        reader.release()
    return samples


def backfill_recorded_scores(data_dir, full, origin, stop):
    """Read the opening rule and HUD directly from an available whole-match recording."""
    path = full.path
    reader = cv2.VideoCapture(str(path))
    modes = {}
    try:
        fps = reader.get(cv2.CAP_PROP_FPS)
        if not reader.isOpened() or not math.isfinite(fps) or fps <= 0:
            return None
        for half in range(32):
            at = half / 2
            if not reader.set(cv2.CAP_PROP_POS_MSEC, at * 1000):
                break
            ok, frame = reader.read()
            stamp = reader.get(cv2.CAP_PROP_POS_MSEC) / 1000
            if ok and abs(stamp - at) <= 1 / fps + .001 and (mode := read_mode(frame)):
                modes.setdefault(mode, set()).add(stamp)
    finally:
        reader.release()
    if len(modes) != 1:
        return None
    mode, times = next(iter(modes.items()))
    if len(times) < 2 or mode == "turf":
        return None
    duration = min(full.clip.duration, stop)
    samples = _movie_scores(path, 0., duration, mode)
    return _save_score_chart(data_dir, (full.match_id, full.clip.source_epoch), origin,
                             mode, "recorded_movie", samples)


def needs_clock_backfill(chart, report):
    if chart["mode"] == "turf":
        return False
    if chart.get("clock_version") != 1:
        return True
    return bool(chart.get("clock_movie_missing") and Path(report.get("media_path") or "").is_file())


def backfill_score_clock(data_dir, game_dir, report, chart):
    """Upgrade the same scoped cache, retaining all previously recovered counts, penalties and provenance."""
    rows = chart["samples"]
    mid, epoch = report["match_id"], report["source_epoch"]
    if chart["match_id"] != mid or chart["source_epoch"] != epoch or Path(game_dir).name != mid:
        return False
    movie = Path(report.get("media_path") or "")
    offset = chart.get("movie_start_relative_seconds")
    aligned = (chart.get("source") == "aligned_movie" and chart.get("alignment_pairs", 0) >= 3
               and type(offset) in (int, float) and math.isfinite(offset))
    indexed = {name: t for t, name in _indexed_frames(Path(game_dir), report)}
    reader = cv2.VideoCapture(str(movie)) if aligned and movie.is_file() else None
    try:
        fps = reader.get(cv2.CAP_PROP_FPS) if reader is not None else 0
        for row in rows:
            frame = None
            t, name = row.get("movie_second"), row.get("file")
            if (reader is not None and math.isfinite(fps) and fps > 0 and type(t) in (float, int)
                    and math.isfinite(t) and t >= 0 and abs(t + offset - row["at"]) < .005
                    and reader.set(cv2.CAP_PROP_POS_MSEC, t * 1000)):
                ok, candidate = reader.read()
                stamp = reader.get(cv2.CAP_PROP_POS_MSEC) / 1000
                if ok and math.isfinite(stamp) and abs(stamp - t) <= 1 / fps + .001:
                    frame = candidate
            if frame is None and name in indexed and abs(indexed[name] - row["at"]) < .005:
                frame = read_image(str(Path(game_dir) / name))
            if frame is not None:
                row.update(read_clock(hud_crop(frame)))
    finally:
        if reader is not None:
            reader.release()
    verify_clock_samples(rows)
    chart["clock_version"] = 1
    if aligned and not movie.is_file():
        chart["clock_movie_missing"] = True
    else:
        chart.pop("clock_movie_missing", None)
    _atomic_json(Path(data_dir) / "cache" / "battle-scores" / epoch / (mid + ".json"), chart)
    return True


def _result_text(mask, name):
    _, best, _, position = cv2.minMaxLoc(marker_scores(mask, name))
    threshold = .73 if name == "knockout" else .83
    return position if best >= threshold else None


def _judged_count(panel):
    if _result_text(panel, "knockout") is not None:
        # The Chinese judges' bar displays 完胜！ instead of the winning number.
        return 100, True
    pos = _result_text(panel, "count_suffix")
    if pos is None:
        return None
    x, _ = pos
    if x < 10:
        return None
    digits = _parts(panel[:, max(0, x-108):x], 30, 38, 10, 34)
    if not 1 <= len(digits) <= 3:
        return None
    chars = [_classify(shape, "result") for _, _, shape in digits]
    if None in chars or len(chars) > 1 and chars[0] == "0":
        return None
    count = int("".join(chars))
    return (count, False) if count <= 100 else None


def read_judgement(frame):
    """The postgame WIN/LOSE ink stamp appears after the animated tally reaches the verdict."""
    if frame is None or abs(frame.shape[1]/frame.shape[0] - 16/9) > .04:
        return None
    im = cv2.resize(frame, (960, 540), interpolation=cv2.INTER_AREA)
    head = np.uint8(im[8:91, 4:169].min(2) > 214)
    won = _result_text(head, "win") is not None
    lost = _result_text(head, "lose") is not None
    if won == lost:
        return None
    panel = np.uint8(im[420:474].min(2) > 214)
    ally, enemy = _judged_count(panel[:, 52:248]), _judged_count(panel[:, 685:909])
    if ally is None or enemy is None or (ally[0] > enemy[0]) != won or ally[0] == enemy[0]:
        return None
    knockout = ally[1] or enemy[1]
    if knockout and min(ally[0], enemy[0]) != 0:
        return None
    return ally[0], enemy[0], knockout, won


def _confirmed_result(observations):
    seen = {}
    for at, ref, image in observations:
        result = read_judgement(image)
        if result is not None:
            seen.setdefault(result, []).append((at, ref))
    if len(seen) != 1:
        return None
    (ally, enemy, ko, won), refs = next(iter(seen.items()))
    for later, ref in refs[1:]:
        if later - refs[0][0] >= .25:
            return {"ally": ally, "enemy": enemy, "knockout": ko, "won": won,
                    "evidence": [refs[0][1], ref]}
    return None


def _result_movie_frames(movie, offset, duration):
    reader = cv2.VideoCapture(str(movie))
    try:
        for dt in range(6, 37):
            requested = max(0., duration-offset+dt/2)
            if not reader.set(cv2.CAP_PROP_POS_MSEC, requested*1000):
                continue
            ok, frame = reader.read()
            stamp = reader.get(cv2.CAP_PROP_POS_MSEC)/1000
            if ok and math.isfinite(stamp) and abs(requested-stamp) <= .1:
                at = round(stamp+offset, 3)
                yield at, {"at": at, "movie_second": round(stamp, 3)}, frame
    finally:
        reader.release()


def _indexed_frames(game_dir, match):
    # Older HD manifests omit the epoch. Their monotonic timestamp must independently
    # reproduce this game's time origin before using those extra frames.
    zero = match.get("first_observed_at")
    frames = {}
    for subdir in ("", "hd"):
        folder = game_dir / subdir
        index = folder / "frames.jsonl"
        if not index.is_file():
            continue
        for line in index.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or row.get("match_id") != match["match_id"]:
                continue
            t, name = row.get("relative_seconds"), row.get("file")
            if (type(t) not in (float, int) or not math.isfinite(t) or not isinstance(name, str)
                    or Path(name).name != name or not (folder/name).is_file()):
                continue
            stamp = row.get("observed_at")
            same_clock = (subdir == "hd" and "source_epoch" not in row and type(zero) in (int, float)
                          and type(stamp) in (int, float) and abs(stamp-t-zero) <= .01)
            if row.get("source_epoch") == match["source_epoch"] or same_clock:
                frames[t] = (Path(subdir) / name).as_posix()
    return sorted(frames.items())


def build_score_chart(data_dir, game_dir, match, *, check=None):
    """Use a proven movie-to-match offset, otherwise observe the actual saved evidence frames."""
    game_dir = Path(game_dir)
    mid, epoch = match.get("match_id"), match.get("source_epoch")
    if game_dir.name != mid or not _scope_ids(mid, epoch):
        return None
    frames = _indexed_frames(game_dir, match)
    mode_hits = {}
    for t, name in frames:
        if not -5 <= t <= 12:
            continue
        image = read_image(str(game_dir / name))
        if image is None:
            continue
        try:
            mode = read_mode(image)
        except (ValueError, cv2.error):
            continue
        if mode:
            mode_hits.setdefault(mode, []).append((t, name))
    if len(mode_hits) != 1:
        return None
    mode, opening = next(iter(mode_hits.items()))
    if len({t for t, _ in opening}) < 2:
        return None
    check = check or {}
    duration = (match.get("story") or {}).get("duration")
    offset, movie = check.get("movie_start_relative_seconds"), check.get("media_path")
    samples, source = [], "frames"
    if (mode != "turf" and check.get("match_id") == mid and check.get("source_epoch") == epoch
            and isinstance(duration, (float, int)) and math.isfinite(duration)
            and isinstance(offset, (float, int)) and math.isfinite(offset)
            and check.get("alignment_pairs", 0) >= 3 and movie and movie == match.get("media_path")
            and Path(movie).is_file()):
        samples = _movie_scores(movie, offset, duration, mode)
        if samples:
            source = "aligned_movie"
    if mode != "turf" and not samples:
        for t, name in frames:
            if t < 0 or (duration is not None and t > duration):
                continue
            frame = read_image(str(game_dir / name))
            score = read_score_frame(frame, mode, include_control=True)
            samples.append({"at": t, "file": name, **score, **(read_clock(hud_crop(frame)) if frame is not None else {})})
    _consistent_counts(samples)
    verify_clock_samples(samples)
    chart = {"schema": 1, "clock_version": 1, "match_id": mid, "source_epoch": epoch, "mode": mode,
             "penalty_applicable": mode in PENALTY_MODES, "source": source,
             "mode_evidence": [name for _, name in opening[:2]], "sample_period": 1., "samples": samples}
    if source == "aligned_movie":
        chart.update(movie_start_relative_seconds=offset, alignment_pairs=check["alignment_pairs"])
    if mode != "turf" and isinstance(duration, (int, float)) and math.isfinite(duration):
        result = None
        if source == "aligned_movie":
            result = _confirmed_result(_result_movie_frames(movie, offset, duration))
        if result is None:
            result = _confirmed_result(
                (t, {"at": t, "file": name}, read_image(str(game_dir / name)))
                for t, name in frames if duration < t <= duration+30)
        if result is not None:
            chart["result"] = result
    parent = Path(data_dir) / "cache" / "battle-scores" / epoch
    _atomic_json(parent / (mid + ".json"), chart)
    return chart
