"""Read supported Chinese HUD panels offline; unresolved text stays unknown."""
from __future__ import annotations

from collections import Counter
from functools import lru_cache
from itertools import islice
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unicodedata
import warnings

import cv2
import numpy as np

from .equipment import features
from .hud_text import marker_scores
from .image_files import write_image

ASSETS = Path(__file__).parent / "assets"
ROWS = (416, 482, 547, 612, 769, 835, 899, 967)


def name_key(text):
    return unicodedata.normalize("NFKC", text).strip().casefold()


def scoreboard_weapon_features(image):
    if image.shape[2] == 4:
        image = (image[:, :, :3].astype(float) * image[:, :, 3:] / 255).astype(np.uint8)
    image = image.copy()
    background = np.median(image[:, [0, 1, -2, -1]], axis=1).astype(np.int16)
    image[np.abs(image.astype(np.int16) - background[:, None]).max(axis=2) < 15] = 0
    ys, xs = np.where(image.max(axis=2) > 27)
    if len(xs) < 6:
        return None
    cropped = image[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    h, w = cropped.shape[:2]
    scale = 56 / max(w, h)
    width, height = max(1, round(w * scale)), max(1, round(h * scale))
    square = np.zeros((64, 64, 3), np.uint8)
    x, y = (64 - width) // 2, (64 - height) // 2
    square[y:y + height, x:x + width] = cv2.resize(cropped, (width, height), interpolation=cv2.INTER_AREA)
    shape = features(square).astype(np.float32)
    lab = cv2.cvtColor(square, cv2.COLOR_BGR2LAB)
    histograms = []
    for tile_y in np.split(lab, 4, axis=0):
        for tile in np.split(tile_y, 4, axis=1):
            for channel in range(3):
                histogram = np.bincount((tile[..., channel] // 32).ravel(), minlength=8)
                histograms.extend(np.sqrt(histogram / tile.shape[0] / tile.shape[1]))
    return np.concatenate((shape, np.array(histograms, dtype=np.float32) / 7))


@lru_cache(maxsize=1)
def _scoreboard_weapon_model():
    with np.load(ASSETS / "scoreboard-weapon-classifier.npz", allow_pickle=False) as model:
        return dict(model)


class ScoreboardWeapons:
    def __init__(self):
        self.model = _scoreboard_weapon_model()

    def read(self, icon):
        feature = scoreboard_weapon_features(icon)
        if feature is None:
            return None
        scores = np.einsum("fc,f->c", self.model["weights"], feature) + self.model["bias"]
        order = np.argsort(scores)
        first, second = order[-1], order[-2]
        if scores[first] < self.model["min_score"] or scores[first] - scores[second] < self.model["min_margin"]:
            return None
        return str(self.model["classes"][first])


@lru_cache(maxsize=1)
def game_terms():
    return json.loads((ASSETS / "battle_terms.json").read_text(encoding="utf-8"))


def panel_readings(images):
    """One local system OCR request per sheet. Return lines in source reading order."""
    if not images or sys.platform not in {"darwin", "win32"}:
        return [[] for _ in images]
    readings = []
    with tempfile.TemporaryDirectory(prefix="splareplay-text-") as tmp:
        for start in range(0, len(images), 10):
            group = images[start:start + 10]
            # Padding keeps separate panels and lines from being merged by Vision.
            width, height = 620, 206
            sheet = np.full((len(group) * height, width, 3), 20, np.uint8)
            for i, image in enumerate(group):
                scale = min((width - 20) / image.shape[1], (height - 18) / image.shape[0], 3)
                resized = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
                top = i * height + 8
                sheet[top:top + resized.shape[0], 8:8 + resized.shape[1]] = resized
            path = Path(tmp) / "panel.png"
            if not write_image(str(path), sheet):
                raise OSError("无法生成本地文字识别输入")
            try:
                command = (["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                            "& { " + (ASSETS / "battle_ocr.ps1").read_text(encoding="utf-8") + "} $env:SPLAREPLAY_OCR_IMAGE"]
                           if sys.platform == "win32" else
                           ["/usr/bin/osascript", "-l", "JavaScript", str(ASSETS / "battle_ocr.js")])
                proc = subprocess.run(command if sys.platform == "win32" else [*command, str(path)],
                                      env={**os.environ, "SPLAREPLAY_OCR_IMAGE": str(path)},
                                      capture_output=True, encoding="utf-8",
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=40, check=True)
                lines = json.loads(proc.stdout)
            except (OSError, subprocess.SubprocessError, ValueError):
                warnings.warn("本机文字识别暂不可用，此组画面只采用名牌图像或已有的核对记录。", RuntimeWarning)
                readings.extend([] for _ in group)
                continue
            groups = [[] for _ in group]
            for line, center_y in sorted(lines, key=lambda item: item[1]):
                i = int(center_y * len(group))
                if 0 <= i < len(group):
                    groups[i].append(line.strip())
            readings.extend(groups)
    return readings


def _marked_row(table):
    arrows = []
    for i, y in enumerate(ROWS):
        hsv = cv2.cvtColor(table[y-15:y+16, 948:985], cv2.COLOR_BGR2HSV)
        if cv2.countNonZero(cv2.inRange(hsv, (15, 150, 210), (39, 255, 255))) > 190:
            arrows.append(i)
    return arrows[0] if len(arrows) == 1 else None


class ResultWeaponReader:
    """Read just the marked weapon from two settled team-result frames, without OCR or frame capture."""

    def __init__(self, on_roster_frames=None):
        self.on_roster_frames = on_roster_frames
        self.roster_frames = []
        self.scope = None
        self.candidate = None
        self.until = self.next_read = -1.
        self.weapons = None
        self.confirmed = False

    def observe(self, scope, frame, at, team_result, *, native_frame=None):
        if self.scope != scope:
            self.scope = scope
            self.roster_frames = []
            self.candidate = None
            self.confirmed = False
            self.until = self.next_read = -1.
        if team_result:
            self.until = at + 4.
        collect = self.on_roster_frames and self.roster_frames is not None
        if (self.confirmed and not collect) or at > self.until or at < self.next_read:
            return None
        self.next_read = at + .35
        if native_frame is not None:
            frame = native_frame()
            if frame is None:
                return None
        h, w = frame.shape[:2]
        if h < 300 or abs(w / h - 16 / 9) > .04:
            return None
        table = cv2.resize(frame, (1920, 1080))
        row = _marked_row(table)
        weapon = None
        if row is not None:
            y = ROWS[row]
            if self.weapons is None:
                self.weapons = ScoreboardWeapons()
            weapon = self.weapons.read(table[y-31:y+31, 1056:1114])
            if collect:
                self.roster_frames.append((f"@result/{at:.3f}", frame))
                if len(self.roster_frames) == 4:
                    self.on_roster_frames(scope, self.roster_frames)
                    self.roster_frames = None
        if self.confirmed:
            return None
        observed = (row, weapon)
        if weapon and self.candidate == observed:
            self.confirmed = True
            return weapon
        self.candidate = observed
        return None


def roster_from_tables(frames, weapons):
    """Use the self marker and independent, agreeing table frames before assigning names."""
    snapshots = []
    for rel_path, image in frames:
        table = cv2.resize(image, (1920, 1080))
        icons = [weapons.read(table[y-31:y+31, 1056:1114]) for y in ROWS]
        if sum(value is not None for value in icons) < 3:
            continue
        row = _marked_row(table)
        if row is None:
            continue
        panels = []
        for y in ROWS:
            crop = table[y-21:y+19, 1118:1322]
            gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
            ys, xs = np.where(gray > 155)
            if xs.size:
                gray = gray[max(0, ys.min()-3):ys.max()+4, max(0, xs.min()-4):xs.max()+5]
                crop = cv2.cvtColor(cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC),
                                    cv2.COLOR_GRAY2BGR)
            panels.append(crop)
        texts = panel_readings(panels)
        names = [t[0] if len(t) == 1 and 1 <= len(t[0]) <= 20 else None for t in texts]
        snapshots.append((rel_path, row, names, icons, image.shape[1]))
        if len(snapshots) >= 4:
            break
    if len(snapshots) < 2:
        return []
    who = {s[1] for s in snapshots}
    if len(who) != 1:
        return []
    me = who.pop()
    players = []
    for i in range(8):
        samples = [s for s in snapshots if s[2][i]]
        if not samples:
            continue
        width = max(s[4] for s in samples)
        native = [s for s in samples if s[4] == width]
        if len(native) >= 2 and len({name_key(s[2][i]) for s in native}) == 1:
            samples = native
        values = [(s[2][i], s[3][i]) for s in samples]
        votes = Counter(name_key(text) for text, _ in values)
        if not votes:
            continue
        key, count = votes.most_common(1)[0]
        if count < 2 or count <= len(values) - count:
            continue
        # Prefer later, settled frames when the same spelling differs only in case.
        spellings = Counter(text for text, _ in reversed(values) if name_key(text) == key)
        name = spellings.most_common(1)[0][0]
        observed = Counter(weapon for text, weapon in values if name_key(text) == key and weapon)
        main = next(iter(observed)) if len(observed) == 1 and max(observed.values()) >= 2 else None
        players.append({"name": name, "main_weapon": main, "team": "ally" if i//4 == me//4 else "enemy",
                        "self": i == me, "slot": i % 4 + 1, "evidence": [s[0] for s in snapshots if s[2][i] and name_key(s[2][i]) == key],
                        "source": "team_table"})
    return players


def _kill_name(notice, enemies):
    if "击倒了" not in notice:
        return None
    text = name_key(notice.split("击倒了", 1)[-1])
    matches = {key for key in (text, text.removesuffix("!")) if key in enemies}
    if len(matches) == 1:
        key = next(iter(matches))
        if enemies[key] == 1:
            return key
    return None


def read_kill_notifications(frames, roster, count, locate):
    """Require matching roster names on two frames. None means no localized rows."""
    enemies = Counter(name_key(p["name"]) for p in roster if p["team"] == "enemy")
    names = {name_key(p["name"]): p["name"] for p in roster if p["team"] == "enemy"}
    evidence = {}
    panels = []
    localized_files = []
    for file, picture in frames:
        rows = locate(picture)
        if len(rows) < count:
            continue
        localized_files.append(file)
        for row in rows[-count:]:
            # Read the full strip and the centered text. The emblem and effects
            # near the ends can confuse OCR as the notice animates in.
            width = row.shape[1]
            panels.extend((row, row[:, round(width * .16):round(width * .88)]))
    if not localized_files:
        return None
    readings = iter(panel_readings(panels))
    for file in localized_files:
        keys = []
        for _ in range(count):
            variants = (*next(readings), *next(readings))
            matches = {key for line in variants if (key := _kill_name(line, enemies))}
            if len(matches) == 1:
                keys.append(next(iter(matches)))
        if len(set(keys)) == count:
            targets = tuple(names[key] for key in keys)
            evidence.setdefault(targets, set()).add(file)
    if len(evidence) == 1:
        targets, files = next(iter(evidence.items()))
        if len(files) >= 2:
            return {"opponents": list(targets), "evidence": sorted(files), "source": "panel_ocr"}
    return {}


def event_reading(kind, frames, roster, count):
    """Only bind agreeing names from their own HUD panel. Simultaneous rows arrive at the bottom."""
    if not frames or not roster:
        return None
    enemies = Counter(name_key(p["name"]) for p in roster if p["team"] == "enemy")
    names = {name_key(p["name"]): p["name"] for p in roster if p["team"] == "enemy"}
    candidates = {}
    causes = {}
    panels = []
    for _, im in frames:
        h, w = im.shape[:2]
        if kind == "kill":
            panels.append(im[int(h*.76):int(h*.978), int(w*.378):int(w*.642)])
        else:
            panels.extend([im[int(h*.31):int(h*.448), int(w*.365):int(w*.638)],
                           im[int(h*.72):int(h*.841), int(w*.585):int(w*.9)]])
    lines = panel_readings(panels)
    for i, (file, _) in enumerate(frames):
        if kind == "kill":
            notices = [s for s in lines[i] if "击倒了" in s]
            if len(notices) < count:
                continue
            keys = [key for notice in notices[-count:] if (key := _kill_name(notice, enemies))]
        else:
            cause = "".join(lines[2*i]).replace(" ", "")
            cause_match = re.search(r"因(.+?)而阵亡", cause)
            if not cause_match:
                continue
            keys = [name_key(s) for s in lines[2*i+1] if name_key(s) in enemies]
            if len(keys) != 1:
                continue
        if len(set(keys)) != count or any(enemies[k] != 1 for k in keys):
            continue
        key = tuple(names[k] for k in keys)
        candidates.setdefault(key, []).append(file)
        if kind == "death":
            causes.setdefault(key, Counter())[name_key(cause_match[1]).replace(" ", "")] += 1
    if len(candidates) == 1:
        targets, files = next(iter(candidates.items()))
        if len(set(files)) >= 2:
            reading = {"opponents": list(targets), "evidence": files, "source": "panel_ocr"}
            if kind == "death" and len(causes[targets]) == 1:
                cause, votes = causes[targets].most_common(1)[0]
                main = next((p.get("main_weapon") for p in roster if p["team"] == "enemy" and p["name"] == targets[0]), None)
                allowed = {name: k for k in ("sub", "special") for name in game_terms()[k]}
                if main:
                    allowed[main] = "main"
                for label, category in allowed.items():
                    if votes >= 2 and name_key(label).replace(" ", "") == cause:
                        reading.update(cause=label, cause_type=category)
                        break
            return reading
    return None


def has_label(image, name):
    if name == "rule":
        roi, threshold, score = image[100:178, 418:540], 180, .60
    else:
        roi, threshold, score = image[174:264, 390:554], 170, .68
    binary = cv2.compare(cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY), threshold, cv2.CMP_GT)
    return marker_scores(binary, name).max() >= score


def opening_lineup(frames, roster):
    """Read both opening banner columns in HUD order; scoreboard rows may be sorted differently."""
    opening = list(islice(
        ((file, picture) for file, picture in frames
         if has_label(cv2.resize(picture, (949, 534), interpolation=cv2.INTER_AREA), "rule")),
        4,
    ))
    if not opening:
        return {}

    positions = {(team, slot): (x, y) for team, x in (("ally", 14), ("enemy", 721))
                 for slot, y in enumerate((144, 218, 292, 366), 1)}
    lineup = _read_opening_lineup(opening, roster, positions)
    missing = {slot: point for slot, point in positions.items() if slot not in lineup}
    if missing:
        fallback = _read_opening_lineup(opening, roster, missing, grayscale=True)
        # A duplicate name on the same team would make the existing slot ambiguous.
        names = Counter((team, name_key(name)) for (team, _), (name, _) in {**lineup, **fallback}.items())
        lineup.update({slot: entry for slot, entry in fallback.items() if names[slot[0], name_key(entry[0])] == 1})
    return lineup


def _read_opening_lineup(frames, roster, positions, *, grayscale=False):
    signs = {name_key(n): n for n in game_terms()["call_signs"]}
    team_names = {side: {name_key(p["name"]): p["name"] for p in roster
                         if p["team"] == side and p.get("name")} for side in ("ally", "enemy")}
    unlisted_votes = {slot: {} for slot in positions}
    votes = {slot: {} for slot in positions}
    for file, picture in frames:
        h, w = picture.shape[:2]
        found = {slot: set() for slot in positions}
        unlisted = {slot: Counter() for slot in positions}
        # Long names need the full banner width. Short names can be lost among colorful badges.
        for x1, x2, y1, y2 in ((17, 200, 17, 47), (32, 180, 18, 47), (40, 178, 22, 43)):
            pending = [slot for slot in positions if not found[slot]]
            if not pending:
                break
            cards = [picture[round((y+y1)*h/534):round((y+y2)*h/534),
                             round((x+x1)*w/949):round((x+x2)*w/949)]
                     for x, y in (positions[slot] for slot in pending)]
            if grayscale:
                cards = [cv2.cvtColor(cv2.cvtColor(card, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
                         for card in cards]
            for slot, lines in zip(pending, panel_readings(cards)):
                side = slot[0]
                allowed = team_names[side] or signs
                for line in set(lines):
                    key = name_key(line)
                    if key in allowed:
                        found[slot].add(allowed[key])
                    elif not team_names[side] and len(lines) == 1 and 1 <= len(line.strip()) <= 20:
                        unlisted[slot][line.strip()] += 1
        for slot, readings in unlisted.items():
            for name, agreements in readings.items():
                if agreements >= 2:
                    unlisted_votes[slot].setdefault(name, set()).add(file)
        for slot, matches in found.items():
            if len(matches) == 1:
                votes[slot].setdefault(matches.pop(), []).append(file)
    result = {}
    for slot, tally in votes.items():
        if len(tally) == 1:
            name, files = next(iter(tally.items()))
            if len(set(files)) >= 2:
                result[slot] = (name, files[:2])
        if not tally and len(unlisted_votes[slot]) == 1:
            name, files = next(iter(unlisted_votes[slot].items()))
            if len(files) >= 3:
                result[slot] = (name, sorted(files)[:3])
    return result


def personal_player(frames, players):
    names = {name_key(p["name"]): p["name"] for p in players if p["team"] == "ally"}
    files, strips = [], []
    for file, image in frames:
        h, w = image.shape[:2]
        strips.append(image[round(269*h/1080):round(322*h/1080), round(1055*w/1920):round(1320*w/1920)])
        files.append(file)
        if len(files) == 6:
            break
    votes = {}
    for file, lines in zip(files, panel_readings(strips)):
        matched = {names[name_key(line)] for line in lines if name_key(line) in names}
        if len(matched) == 1:
            votes.setdefault(matched.pop(), []).append(file)
    if len(votes) == 1:
        name, evidence = next(iter(votes.items()))
        if len(set(evidence)) >= 2:
            return name, evidence[:2]
    return None


class OpponentBanners:
    """Splashtags are reused on the opening and death screens, including the name, art and badges."""

    def __init__(self, names, cards):
        self.names = names
        self.templates = []
        for card in cards:
            sizes = []
            for factor in (.93, 1., 1.04):
                scaled = cv2.resize(card, None, fx=factor, fy=factor)
                sizes.append(cv2.GaussianBlur(scaled[8:-8, 12:-12], (3, 3), 0))
            self.templates.append(sizes)

    @staticmethod
    def opening_cards(frames, preferred=None):
        hands = []
        for file, picture in frames:
            image = cv2.resize(picture, (949, 534), interpolation=cv2.INTER_AREA)
            if has_label(image, "rule"):
                hands.append((file, [image[y:y+62, 721:935] for y in (144, 218, 292, 366)]))
                if file == preferred or (not preferred and len(hands) == 4):
                    break
        return hands

    @classmethod
    def from_opening(cls, frames, roster, reviewed=None, ordered_names=None):
        hands = cls.opening_cards(frames, reviewed.get("file") if reviewed else None)
        if not hands:
            return None
        enemies = [p["name"] for p in roster if p["team"] == "enemy"]
        if reviewed:
            cards = next((cards for path, cards in hands if path == reviewed.get("file")), None)
            names = reviewed.get("names", ())
            if cards is None or len(names) != 4 or any(name not in enemies for name in names if name):
                return None
            return cls(names, cards)
        if len(hands) < 2 or not enemies:
            return None
        if ordered_names and any(ordered_names):
            return cls([name if name in enemies else None for name in ordered_names], hands[-1][1])
        counts = [Counter() for _ in range(4)]
        allowed = {name_key(n): n for n in enemies}
        for _, cards in hands:
            for tally, lines in zip(counts, panel_readings([c[17:47, 20:197] for c in cards])):
                choices = {allowed[name_key(s)] for s in lines if name_key(s) in allowed}
                if len(choices) == 1:
                    tally.update(choices)
        names = [next(iter(t)) if len(t) == 1 and max(t.values()) >= 2 else None for t in counts]
        return cls(names, hands[-1][1]) if any(names) else None

    def read_frame(self, picture):
        image = cv2.resize(picture, (949, 534), interpolation=cv2.INTER_AREA)
        if not has_label(image, "death"):
            return None
        card = cv2.GaussianBlur(cv2.resize(image[359:476, 531:911], (255, 79)), (3, 3), 0)
        ranks = sorted(((max(float(cv2.matchTemplate(card, t, cv2.TM_CCOEFF_NORMED).max())
                             for t in variants), i) for i, variants in enumerate(self.templates)), reverse=True)
        (score, winner), (second, _) = ranks[:2]
        if score >= .90 and score - second >= .10:
            return self.names[winner]
        return None

    def identify(self, frames):
        votes = {}
        for file, picture in frames:
            name = self.read_frame(picture)
            if name:
                votes.setdefault(name, []).append(file)
        if len(votes) == 1:
            name, files = next(iter(votes.items()))
            if len(set(files)) >= 2:
                return {"opponents": [name], "evidence": files, "source": "matching_splashtag"}
        return None


def names_from_death_cards(opening, death_windows, lineup, roster):
    """Read a missed opening name on the larger death card, after matching the physical splashtag."""
    hands = OpponentBanners.opening_cards(opening)
    if len(hands) < 2:
        return {}
    opening_file, cards = hands[-1]
    finder = OpponentBanners([1, 2, 3, 4], cards)
    allowed = {name_key(n): n for n in game_terms()["call_signs"]}
    allowed.update({name_key(p["name"]): p["name"] for p in roster if p["team"] == "enemy"})
    candidates = {}
    for window in death_windows:
        match = finder.identify(window)
        if not match:
            continue
        slot = ("enemy", match["opponents"][0])
        if slot in lineup:
            continue
        files = set(match["evidence"])
        matched = [(path, image) for path, image in window if path in files][:4]
        panels = []
        for _, image in matched:
            h, w = image.shape[:2]
            panels.append(image[round(.742*h):round(.83*h), round(.625*w):round(.875*w)])
        for (path, _), lines in zip(matched, panel_readings(panels)):
            names = {allowed[name_key(s)] for s in lines if name_key(s) in allowed}
            if len(names) == 1:
                candidates.setdefault(slot, {}).setdefault(names.pop(), set()).add(path)
    additions = {}
    for slot, votes in candidates.items():
        if len(votes) == 1:
            name, files = next(iter(votes.items()))
            if len(files) >= 2:
                additions[slot] = (name, [opening_file, *sorted(files)[:2]])
    return additions
