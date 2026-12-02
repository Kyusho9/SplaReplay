"""Offline kit artwork and optional badges observed on the opening splashtags."""
from __future__ import annotations

import base64
import binascii
from collections import Counter
from functools import lru_cache
from itertools import combinations
import json
import math
from pathlib import Path
from zipfile import ZipFile

import cv2
import numpy as np

from .image_files import read_image
from .battle_hud import agreed_species, hud_species, slot_patch, weapon_kits
from .battle_reading import ASSETS, has_label, name_key
from .calibration import _atomic_json

BADGE_VERSION = 4


@lru_cache(maxsize=320)
def _icon(category, key):
    with ZipFile(ASSETS / "battle_player_icons.zip") as archive:
        raw = archive.read(f"{category}/{key}.webp")
    return "data:image/webp;base64," + base64.b64encode(raw).decode("ascii")


@lru_cache(maxsize=1)
def _badge_labels():
    return json.loads((ASSETS / "badge-labels.json").read_text(encoding="utf-8"))


def weapon_icon(main_weapon, kit_id=None):
    kit = weapon_kits().get(main_weapon)
    if kit and (kit_id is None or kit_id == kit["id"]):
        return _icon("weapon", kit["key"])
    return None


def _plate_thumbnail(card):
    tiny = cv2.resize(card, (57, 16), interpolation=cv2.INTER_AREA)
    # Exclude the title, centered name, optional badges and outer edge.
    return np.concatenate([tiny[1:5, 37:-1].reshape(-1, 3), tiny[5:11, 1:4].reshape(-1, 3),
                           tiny[5:9, 52:-1].reshape(-1, 3), tiny[11:-1, 1:38].reshape(-1, 3)])


class _Templates:
    def __init__(self):
        with np.load(ASSETS / "battle_player_templates.npz", allow_pickle=False) as data:
            self.plates = data["plates"]
            self.keys = data["keys"].tolist()
            badges = data["badges"].astype(np.float32)
        self.foregrounds = badges[:, :, :, :3]
        self.transmission = 1 - badges[:, :, :, 3:] / 255
        self.thumbnails = np.array([_plate_thumbnail(card) for card in self.plates], dtype=np.int16)

    def plate(self, card):
        errors = np.abs(self.thumbnails - _plate_thumbnail(card)).mean(axis=(1, 2))
        best, second = np.argsort(errors)[:2]
        if errors[best] <= 16 and errors[second] - errors[best] >= 3:
            return int(best), float(errors[best])
        return None

    def candidate_errors(self, image, background):
        target = cv2.resize(image, (16, 16), interpolation=cv2.INTER_AREA).astype(np.float32)
        bg = cv2.resize(background, (16, 16), interpolation=cv2.INTER_AREA).astype(np.float32)
        candidates = self.foregrounds + self.transmission * bg
        errors = np.sqrt(np.square(candidates - target).mean(axis=(1, 2, 3)))
        return errors, target, bg

    def badge(self, image, background):
        errors, target, bg = self.candidate_errors(image, background)
        best, second = np.argsort(errors)[:2]
        bg_difference = np.sqrt(np.mean(np.square(target - bg), axis=2))
        bg_error = float(np.sqrt(np.mean(bg_difference**2)))
        # A plain slot needs positive agreement with its own banner, even on a patterned surface.
        if bg_error <= 16 and np.quantile(bg_difference, .90) <= 27 and bg_error + 2 < errors[best]:
            return "empty", None
        # Static overlays, transitions, and unmatched shapes are insufficient evidence of a badge.
        if errors[best] > 25 or errors[best] > bg_error * .70:
            return "unknown", None
        if errors[best] <= 23 and errors[second] - errors[best] >= 6:
            return "catalog", self.keys[best]
        return "capture", None


@lru_cache(maxsize=1)
def _templates():
    return _Templates()


def _card(image, team, slot):
    # Undo the static tilt on the standard 16:9 opening screen before comparing to the flat artwork.
    h, w = image.shape[:2]
    scale = 2 if w >= 1700 else 1
    x = 3.4 if team == "ally" else 714.3
    y = 148.2 + (slot-1) * 74.1
    src = np.float32([[x, y], [x+227.7, y-8], [x+2.3, y+65.4]]) * np.float32([w/949, h/534])
    dst = np.float32([[0, 0], [228, 0], [0, 65]]) * scale
    return cv2.warpAffine(image, cv2.getAffineTransform(src, dst), (228*scale, 65*scale))


def _crop(card, slot):
    scale = card.shape[1] / 228
    center = ((168 + slot*24)*scale, 52*scale)
    return cv2.getRectSubPix(card, (round(24*scale), round(24*scale)), center)


@lru_cache(maxsize=96)
def _badge_pixels(key):
    image = cv2.imdecode(np.frombuffer(base64.b64decode(_icon("badge", key).partition(",")[2]), np.uint8),
                         cv2.IMREAD_UNCHANGED).astype(np.float32) / 255
    image[:, :, :3] *= image[:, :, 3:]
    return image


@lru_cache(maxsize=96)
def _opening_card(file, modified, team, lineup_slot):
    frame = read_image(str(file))
    if frame is None:
        return None
    card = _card(frame, team, lineup_slot)
    plate = _templates().plate(cv2.resize(card, (228, 65), interpolation=cv2.INTER_AREA))
    return (card, _templates().plates[plate[0]]) if plate else None


@lru_cache(maxsize=192)
def _catalog_candidate(file, modified, team, lineup_slot, badge_slot):
    """Resolve similar kits at the captured resolution with subpixel placement."""
    pair = _opening_card(file, modified, team, lineup_slot)
    if not pair:
        return None
    actual, bg = (_crop(layer, badge_slot - 1) for layer in pair)
    n = actual.shape[1]
    templates = _templates()
    errors, _, _ = templates.candidate_errors(actual, bg)
    shortlist = np.argsort(errors)[:12]
    actual = actual.astype(np.float32) / 255
    bg = cv2.resize(bg, (n, n)).astype(np.float32) / 255
    scores = []
    for i in shortlist:
        key = templates.keys[i]
        best = float("inf")
        for size in (n-2, n-1, n):
            icon = cv2.resize(_badge_pixels(key), (size, size), interpolation=cv2.INTER_AREA)
            center = (n-size) / 2
            for dx in (-.6, .3, 1.2):
                for dy in (-.6, .3, 1.2):
                    matrix = np.float32([[1, 0, center+dx], [0, 1, center+dy]])
                    placed = cv2.warpAffine(icon, matrix, (n, n))
                    composited = placed[:, :, :3] + (1 - placed[:, :, 3:]) * bg
                    filtered = cv2.GaussianBlur(composited, (3, 3), .8)
                    error = float(np.sqrt(np.square(filtered-actual).mean()) * 255)
                    best = min(best, error)
        scores.append((best, key))
    (first, key), (second, _) = sorted(scores)[:2]
    return key if first <= 24 and second - first >= 5 else None


def _archived_badge_key(game_dir, player, files, slot):
    if not game_dir or not isinstance(files, list) or len(files) != 2 or files[0] == files[1]:
        return None
    team, lineup = player.get("team"), player.get("lineup_slot")
    if team not in ("enemy", "ally") or lineup not in (1, 2, 3, 4):
        return None
    directory = Path(game_dir).resolve()
    keys, paths = [], set()
    for name in files:
        if not isinstance(name, str):
            return None
        path = (directory.parent / name).resolve()
        try:
            if path in paths or not path.is_relative_to(directory) or not path.is_file():
                return None
            paths.add(path)
            key = _catalog_candidate(path, path.stat().st_mtime_ns, team, lineup, slot)
        except OSError:
            return None
        if not key:
            return None
        keys.append(key)
    return keys[0] if keys[0] == keys[1] else None


def _capture_icon(crop):
    ok, png = cv2.imencode(".png", crop)
    if not ok:
        raise ValueError("无法编码徽章裁图")
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def _badge_evidence(observations):
    # Compare two separate files. Both the plate and overlay must agree after normalizing size.
    pairs = []
    for a, b in combinations(observations, 2):
        file_a, native_a, small_a, (index, error_a) = a
        file_b, native_b, small_b, (other_index, error_b) = b
        if file_a == file_b or index != other_index:
            continue
        diff = cv2.absdiff(small_a, small_b).mean()
        if diff <= 8:
            pairs.append((error_a + error_b + diff, a, b))
    if not pairs:
        return {}
    _, first, second = min(pairs, key=lambda pair: pair[0])
    if second[1].shape[1] > first[1].shape[1]:
        first, second = second, first
    file, card, small, (index, _) = first
    plate = _templates().plates[index]
    badges, slots = [], []
    for i in range(3):
        evidence = _crop(small, i)
        repeat = _crop(second[2], i)
        if cv2.absdiff(evidence, repeat).mean() > 8:
            slots.append("unknown")
            continue
        bg = _crop(plate, i)
        mode, key = _templates().badge(evidence, bg)
        repeated_mode, repeated_key = _templates().badge(repeat, bg)
        if mode != repeated_mode or key != repeated_key:
            # Two similar observations may straddle the exact-ID threshold.
            if {mode, repeated_mode} <= {"catalog", "capture"}:
                mode, key = "capture", None
            else:
                mode, key = "unknown", None
        if mode == "catalog":
            badges.append({"slot": i+1, "icon": _icon("badge", key), "label": _badge_labels()[key],
                           "source": "catalog", "key": key})
        elif mode == "capture":
            badges.append({"slot": i+1, "icon": _capture_icon(_crop(card, i)), "label": "开场徽章裁图",
                           "source": "capture"})
        slots.append("observed" if mode in {"catalog", "capture"} else mode)
    status = "observed" if badges else ("empty" if slots == ["empty"]*3 else "unknown")
    return {"badges": badges, "badgeStatus": status, "badgeSlots": slots, "badgeEvidence": [file, second[0]]}


def _has_card_text(card):
    # Count local stroke edges on the rectified card. A short name may occupy
    # less than 5% of the name line, and colored lettering can be isoluminant.
    def has_strokes(region):
        contrast = cv2.morphologyEx(region, cv2.MORPH_GRADIENT, None)
        return np.count_nonzero(contrast.max(axis=2) >= 45) >= 24

    # The title and player number also establish that the splashtag is visible.
    return (has_strokes(card[20:44, 32:196])
            or (has_strokes(card[2:17, 4:125]) and has_strokes(card[48:63, 4:42])))


def _model_badges(observations):
    from .equipment import read_badge

    pairs = [(a, b, cv2.absdiff(a[2], b[2]).mean()) for a, b in combinations(observations, 2)
             if a[0] != b[0] and a[1].shape == b[1].shape]
    pairs = [pair for pair in pairs if pair[2] <= 8]
    if not pairs:
        return {}
    # Two frames can agree across the banner while a badge is still fading in.
    # Prefer the pair with the most repeatable slots and abstain on moving slots.
    def slot_changes(a, b):
        return [cv2.absdiff(_crop(a[2], i), _crop(b[2], i)).mean() for i in range(3)]

    ranked = [(a, b, diff, slot_changes(a, b)) for a, b, diff in pairs]
    first, second, _, changes = min(ranked, key=lambda p: (sum(d > 8 for d in p[3]), -p[0][1].shape[1], p[2]))
    badges, slots = [], []
    for i in range(3):
        state, key = ("unknown", None)
        if changes[i] <= 8:
            state, key = read_badge([_crop(card[1], i) for card in (first, second)])
        slots.append(state)
        if state == "observed":
            label = _badge_labels()[key] if key else "已佩戴徽章，图案尚未辨认"
            badges.append({"slot": i + 1, "source": "model", "key": key, "label": label})
    return {"badges": badges, "badgeSlots": slots, "badgeEvidence": [first[0], second[0]],
            "badgeStatus": "observed" if badges else "empty" if slots == ["empty"] * 3 else "unknown"}


def _players_with_weapons(players):
    return [{**player, "weaponIcon": weapon_icon(player.get("main_weapon"), player.get("kit_id")),
             "badges": [], "badgeStatus": "unknown", "badgeSlots": ["unknown"]*3, "badgeEvidence": []}
            for player in players]


def enrich_player_art(players, opening_frames=(), lineup=None, *, recognition=False):
    """Return copied player rows. Frames are (evidence name, BGR image) from this match and epoch."""
    rows = ([{**p, "badges": [], "badgeSlots": ["unknown"] * 3, "badgeRecognitionVersion": BADGE_VERSION,
              "badgeStatus": "unknown", "badgeEvidence": []} for p in players]
            if recognition else _players_with_weapons(players))
    names = Counter((p.get("team"), name_key(p.get("name") or "")) for p in rows)
    bindings = {}
    for p in rows:
        team, name = p.get("team"), name_key(p.get("name") or "")
        if team not in {"ally", "enemy"} or not name or names[team, name] != 1:
            continue
        confirmed = p.get("lineup_slot")
        matches = [slot for (side, slot), (label, _) in (lineup or {}).items()
                   if side == team and name_key(label or "") == name]
        if len(matches) > 1 or (matches and confirmed is not None and confirmed != matches[0]):
            continue
        slot = matches[0] if matches else confirmed
        if slot not in (1, 2, 3, 4):
            continue
        if lineup and (team, slot) in lineup and name_key(lineup[team, slot][0] or "") != name:
            continue
        bindings.setdefault((team, slot), []).append(p)
    bound = {k: ps[0] for k, ps in bindings.items() if len(ps) == 1}
    if not bound:
        return rows
    cards = {k: [] for k in bound}
    seen = set()
    for file, picture in opening_frames:
        if file in seen or picture is None:
            continue
        h, w = picture.shape[:2]
        if w < 850 or abs(w/h - 16/9) > .025:
            continue
        normalized = cv2.resize(picture, (949, 534), interpolation=cv2.INTER_AREA)
        if not has_label(normalized, "rule"):
            continue
        seen.add(file)
        for key in bound:
            native = _card(picture, *key)
            small = cv2.resize(native, (228, 65), interpolation=cv2.INTER_AREA)
            if recognition:
                if _has_card_text(small):
                    cards[key].append((str(file), native, small))
                continue
            plate = _templates().plate(small)
            if plate is not None:
                cards[key].append((str(file), native, small, plate))
        if len(seen) >= 8:
            break
    for key, player in bound.items():
        player.update(_model_badges(cards[key]) if recognition else _badge_evidence(cards[key]))
    return rows


def _valid_capture(icon):
    prefix = "data:image/png;base64,"
    if not isinstance(icon, str) or len(icon) > 16000 or not icon.startswith(prefix):
        return False
    try:
        raw = base64.b64decode(icon[len(prefix):], validate=True)
    except (ValueError, binascii.Error):
        return False
    if raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
        return False
    w, h = int.from_bytes(raw[16:20]), int.from_bytes(raw[20:24])
    return w == h and w in (24, 48) and raw[-8:-4] == b"IEND"


def _identity(player):
    return player.get("team"), player.get("slot"), player.get("name"), player.get("lineup_slot")


@lru_cache(maxsize=48)
def _frame_species(file, mtime_ns, size):
    image = read_image(str(file))
    if image is None:
        return (None,) * 8
    return tuple(hud_species(slot_patch(image, i)) for i in range(8))


def _archived_species(directory, player):
    slot, team = player.get("lineup_slot"), player.get("team")
    evidence = player.get("hud_evidence")
    if slot not in (1, 2, 3, 4) or team not in ("ally", "enemy") or not isinstance(evidence, list):
        return None
    index = slot - 1 + (4 if team == "enemy" else 0)
    readings = {}
    for entry in evidence[:12]:
        if not isinstance(entry, str):
            continue
        try:
            file = (directory.parent / entry).resolve()
            if not file.is_relative_to(directory) or file.suffix.lower() not in (".jpg", ".jpeg", ".png"):
                continue
            stat = file.stat()
            if file not in readings:
                readings[file] = _frame_species(file, stat.st_mtime_ns, stat.st_size)[index]
        except (OSError, RuntimeError, ValueError):
            continue
    return agreed_species(readings.values())


def _saved_player_art(game_dir, source_epoch):
    indexed = {}
    if game_dir is not None and source_epoch:
        directory = Path(game_dir).resolve()
        try:
            data = json.loads((directory / "player-art.json").read_bytes())
        except (OSError, ValueError):
            data = {}
        if (isinstance(data, dict) and data.get("schema") == 1 and data.get("match_id") == directory.name
                and data.get("source_epoch") == source_epoch and isinstance(data.get("players"), list)):
            indexed = {_identity(p): p for p in data["players"] if isinstance(p, dict)}
    return indexed


def needs_badge_refresh(directory, epoch, players):
    if all(p.get("badgeRecognitionVersion") == BADGE_VERSION for p in players):
        return False
    indexed = _saved_player_art(directory, epoch)
    return any(indexed.get(_identity(p), {}).get("badgeRecognitionVersion") != BADGE_VERSION for p in players)


def _prefer_recorded_badges(player, indexed):
    saved = indexed.get(_identity(player), {})
    if (saved.get("badgeRecognitionVersion") == BADGE_VERSION and saved.get("badgeEvidence")
            and player.get("badgeRecognitionVersion") != BADGE_VERSION):
        return saved
    return player if player.get("badgeStatus") in {"observed", "empty"} else saved


def _recorded_badge_key(game_dir, player, saved, badge):
    if badge.get("source") == "capture":
        if not (ASSETS / "battle_player_templates.npz").is_file():
            return None
        if _valid_capture(badge.get("icon")):
            return _archived_badge_key(game_dir, player, saved.get("badgeEvidence"), badge["slot"])
        return None
    return badge.get("key")


def _badge_frame(file, directory, recording):
    if file.startswith("@movie/"):
        if not recording:
            return None
        try:
            seconds = float(file.removeprefix("@movie/"))
        except ValueError:
            return None
        if not math.isfinite(seconds) or seconds < 0:
            return None
        movie = cv2.VideoCapture(str(recording))
        try:
            if movie.set(cv2.CAP_PROP_POS_MSEC, seconds * 1000):
                ok, frame = movie.read()
                if ok:
                    return frame
        finally:
            movie.release()
    elif directory:
        path = (directory.parent / file).resolve()
        if path.is_relative_to(directory) and path.suffix.lower() in {".jpg", ".jpeg", ".png"} and path.is_file():
            return read_image(path)
    return None


def _mastery_from_evidence(saved, slot, frame_for, pack):
    from .equipment import match_mastery_badge

    files = saved.get("badgeEvidence")
    team, lineup = saved.get("team"), saved.get("lineup_slot")
    if (not isinstance(files, list) or len(files) != 2 or not all(isinstance(f, str) for f in files)
            or files[0] == files[1] or team not in ("ally", "enemy") or lineup not in (1, 2, 3, 4)):
        return None
    patches = []
    for file in files:
        frame = frame_for(file)
        if frame is None:
            return None
        patches.append(_crop(_card(frame, team, lineup), slot - 1))
    return match_mastery_badge(patches, pack, _badge_labels())


def local_player_art(game_dir, players, source_epoch, pack, *, recording=None):
    """Resolve match-scoped badge identities and display only imported illustrations."""
    from .local_artwork import artwork_image

    has_badges = pack is not None and (pack / "badges").is_dir()
    indexed = _saved_player_art(game_dir, source_epoch) if has_badges else {}
    directory = Path(game_dir).resolve() if game_dir else None

    @lru_cache(maxsize=4)
    def frame_for(file):
        return _badge_frame(file, directory, recording)

    rows = []
    for player in players:
        weapon_id = player.get("kit_id")
        weapon = artwork_image(pack, "weapons", player.get("main_weapon"),
                               str(weapon_id) if weapon_id is not None else "")
        portrait = artwork_image(pack, "players", player.get("name"), "self" if player.get("self") else "")
        saved = _prefer_recorded_badges(player, indexed)
        badges = []
        recorded_badges = saved.get("badges")
        slot_states = saved.get("badgeSlots")
        for badge in recorded_badges[:3] if has_badges and isinstance(recorded_badges, list) else ():
            if not isinstance(badge, dict):
                continue
            slot = badge.get("slot")
            if type(slot) is not int or slot not in (1, 2, 3):
                continue
            if isinstance(slot_states, list) and (len(slot_states) != 3 or slot_states[slot-1] != "observed"):
                continue
            key = _recorded_badge_key(game_dir, player, saved, badge)
            if key is None and badge.get("source") == "model":
                key = _mastery_from_evidence(saved, slot, frame_for, pack)
            label = badge.get("label")
            if badge.get("source") in {"capture", "model"}:
                if not key:
                    if isinstance(slot_states, list) or _valid_capture(badge.get("icon")):
                        badges.append({"slot": slot, "source": "capture", "label": "已佩戴徽章，图案尚未辨认"})
                    continue
                label = _badge_labels().get(key, key)
            image = artwork_image(pack, "badges", key, label)
            if image:
                badges.append({"slot": badge["slot"], "icon": str(image),
                               "label": label or "徽章"})
            elif isinstance(slot_states, list) and slot_states[slot-1] == "observed":
                badges.append({"slot": slot, "source": "capture", "label": label or "已佩戴徽章"})
        status = saved.get("badgeStatus", "unknown") if has_badges else "unknown"
        rows.append({**player, "weaponIcon": str(weapon) if weapon else None,
                     "portraitIcon": str(portrait) if portrait else None, "species": None,
                     "badges": badges, "badgeStatus": "observed" if badges else "empty" if status == "empty" else "unknown"})
    return rows


def load_player_art(game_dir, players, source_epoch):
    """Resolve catalogue artwork for offline reports."""
    players = list(players)
    rows = _players_with_weapons(players)
    indexed = _saved_player_art(game_dir, source_epoch)
    for player, original in zip(rows, players):
        if game_dir is not None and source_epoch and player.get("main_weapon") and not player.get("species"):
            kind = _archived_species(Path(game_dir).resolve(), original)
            if kind:
                player["species"] = kind
        # Fresh analysis already contains the observed badges. Older reports can be upgraded by sidecar.
        saved = _prefer_recorded_badges(original, indexed)
        status, badges = saved.get("badgeStatus"), saved.get("badges")
        if status not in ("observed", "empty", "unknown") or not isinstance(badges, list):
            continue
        verified = []
        for badge in badges[:3]:
            if not isinstance(badge, dict) or badge.get("slot") not in (1, 2, 3):
                continue
            key = _recorded_badge_key(game_dir, original, saved, badge)
            if isinstance(key, str) and key in _badge_labels() and badge.get("source") in {"catalog", "capture", "model"}:
                verified.append({"slot": badge["slot"], "source": "catalog", "key": key,
                                 "label": _badge_labels()[key], "icon": _icon("badge", key)})
            elif badge.get("source") == "model" and key is None:
                verified.append({"slot": badge["slot"], "source": "model", "label": "已佩戴徽章，图案尚未辨认"})
            elif badge.get("source") == "capture":
                icon = badge.get("icon")
                if _valid_capture(icon):
                    verified.append({"slot": badge["slot"], "source": "capture", "label": "开场徽章裁图", "icon": icon})
        slots = saved.get("badgeSlots")
        if not isinstance(slots, list) or len(slots) != 3 or any(s not in ("observed", "empty", "unknown") for s in slots):
            continue
        if sorted(b["slot"] for b in verified) != [i+1 for i, s in enumerate(slots) if s == "observed"]:
            continue
        expected = "observed" if verified else ("empty" if all(s == "empty" for s in slots) else "unknown")
        if status == expected:
            player.update(badges=verified, badgeStatus=status, badgeSlots=slots,
                          badgeEvidence=saved.get("badgeEvidence", []))
    return rows


def refresh_player_art(game_dir):
    """Rebuild one sidecar from existing encounters and archived opening frames, without modifying either."""
    from .battle_analysis import journal

    directory = Path(game_dir).resolve()
    analysis = json.loads((directory / "encounters.json").read_bytes())
    epoch = analysis.get("source_epoch")
    if analysis.get("match_id") != directory.name or not epoch:
        raise ValueError("开场样本与对局标识不一致")
    records = list(journal(directory / "frames.jsonl"))
    regular = [r for r in records if r.get("match_id") == directory.name and r.get("source_epoch") == epoch]
    # Legacy HD manifests omit the epoch. Inherit it only for an unambiguous single-epoch parent manifest.
    epochs = {r.get("source_epoch") for r in records if r.get("match_id") == directory.name}
    hd = [r for r in journal(directory / "hd/frames.jsonl") if r.get("match_id") == directory.name
          and r.get("source_epoch", epoch if epochs == {epoch} else None) == epoch]
    def frames():
        for prefix, candidates in (("hd", hd), ("", regular)):
            for row in candidates:
                stamp = row.get("relative_seconds")
                if not isinstance(stamp, (int, float)) or not -5 <= stamp < 8:
                    continue
                file = (directory / prefix / row["file"]).resolve()
                if file.is_relative_to(directory) and file.is_file():
                    yield file.relative_to(directory.parent).as_posix(), read_image(str(file))
    players = enrich_player_art(analysis.get("players", []), frames(), recognition=True)
    fields = ("team", "slot", "name", "lineup_slot", "badgeStatus", "badgeSlots", "badgeEvidence",
              "badgeRecognitionVersion")
    compact = []
    for p in players:
        row = {k: p.get(k) for k in fields}
        row["badges"] = [{k: v for k, v in b.items() if k != "icon" or b["source"] == "capture"} for b in p["badges"]]
        compact.append(row)
    sidecar = directory / "player-art.json"
    _atomic_json(sidecar, {"schema": 1, "match_id": directory.name, "source_epoch": epoch, "players": compact})
    return sidecar


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="从开场样本重建对战玩家图标")
    parser.add_argument("games", nargs="+", type=Path)
    for game in parser.parse_args().games:
        print(refresh_player_art(game))
