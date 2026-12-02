"""Offline equipment classifiers for aligned HUD and splashtag observations."""
from functools import lru_cache
from pathlib import Path
import re

import cv2
import numpy as np

ASSETS = Path(__file__).with_name("assets")


def features(patch):
    image = cv2.resize(patch, (32, 32), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    dx = cv2.Sobel(gray, -1, 1, 0)
    dy = cv2.Sobel(gray, -1, 0, 1)
    mag, angle = cv2.cartToPolar(dx, dy, angleInDegrees=True)
    orientation = (angle % 180 / 22.5).astype(int) % 8
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    cells = []
    for y in range(0, 32, 8):
        for x in range(0, 32, 8):
            sl = np.s_[y:y+8, x:x+8]
            edges = np.bincount(orientation[sl].ravel(), weights=mag[sl].ravel(), minlength=8)
            color = np.bincount((hsv[sl][..., 0] // 15).ravel(),
                                weights=(hsv[sl][..., 1] / 255).ravel(), minlength=12)
            cells.extend((np.sqrt(edges / (edges.sum()+1)), .45*np.sqrt(color/64)))
    row = np.concatenate(cells)
    return row / max(np.linalg.norm(row), 1e-8)


def weapon_features(patch):
    # Icons sit over the team-colored crown. Suppress its dominant ink color
    # before measuring the weapon's gradients and internal colors.
    image = cv2.resize(patch, (64, 64), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    crown = hsv[5:13, 28:36]
    vivid = crown[(crown[:, :, 1] > 65) & (crown[:, :, 2] > 60)]
    if len(vivid) >= 12:
        hue = np.bincount(vivid[:, 0], minlength=180).argmax()
        delta = np.abs(hsv[:, :, 0].astype(int) - hue)
        ink = (np.minimum(delta, 180-delta) <= 7) & (hsv[:, :, 1] > 65)
        image[ink] = 96
    return features(image[13:55, 4:60])


def badge_color(patch):
    # Pool central colors; the outer corners often contain the player's banner.
    h, w = patch.shape[:2]
    center = patch[h//4:h-h//4, w//4:w-w//4]
    lab = cv2.cvtColor(center, cv2.COLOR_BGR2LAB)
    channels = [np.histogram(lab[:, :, c], bins=16, range=(0, 256))[0] for c in range(3)]
    return np.sqrt(np.concatenate(channels) / (3 * center.shape[0] * center.shape[1]))


def badge_descriptor(image):
    chip = cv2.resize(image, (12, 12), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(chip, cv2.COLOR_BGR2LAB).astype(np.float32)
    corners = lab[[0, 0, -1, -1], [0, -1, 0, -1]]
    centered = lab - np.median(corners, axis=0)
    return np.r_[centered.ravel(), np.mean(lab[3:9, 3:9], axis=(0, 1))] / 128


class BadgeArtReader:
    def __init__(self, bank):
        self.bank = bank
        self.groups = {}
        for index, key in enumerate(bank['classes']):
            family = re.sub(r'_Lv[0-9]+$', '', str(key))
            self.groups.setdefault(family, []).append(index)
        self.siblings = [self.groups[re.sub(r'_Lv[0-9]+$', '', str(key))] for key in bank['classes']]

    def candidate(self, patches):
        rows = np.stack([badge_descriptor(p) for p in patches])
        scores = np.einsum('nf,fc->nc', rows, self.bank['w']) + self.bank['b']
        if not np.isfinite(scores).all():
            return None, False, 0., False
        winners = scores.argmax(axis=1)
        first = winners[0]
        top = np.partition(scores, -2, axis=1)[:, -2:]
        margin = float(np.min(top[:, 1] - top[:, 0]))
        siblings = self.siblings[first]
        color = np.mean([badge_color(p) for p in patches], axis=0)
        nearest = siblings[np.linalg.norm(self.bank['color_centers'][siblings] - color, axis=1).argmin()]
        return str(self.bank['classes'][first]), bool(np.all(winners == first)), margin, bool(nearest == first)

    def identify(self, patches):
        if len(patches) < 2:
            return None
        key, stable, margin, color_agrees = self.candidate(patches)
        if not stable or not color_agrees:
            return None
        if margin >= self.bank['margin_threshold']:
            return key
        if margin < 28:
            return None
        # Badge crops can land just off center after scaling and video compression.
        # Accept a narrower lead only if it survives small shifts in every direction.
        for dx, dy in ((-.015, 0), (.015, 0), (0, -.015), (0, .015)):
            shifted = []
            for patch in patches:
                h, w = patch.shape[:2]
                matrix = np.float32([[1, 0, dx*w], [0, 1, dy*h]])
                shifted.append(cv2.warpAffine(patch, matrix, (w, h), borderMode=cv2.BORDER_REPLICATE))
            alternative, agrees, gap, color_matches = self.candidate(shifted)
            if alternative != key or not agrees or not color_matches or gap < 24:
                return None
        return key


@lru_cache(maxsize=1)
def badge_reader():
    with np.load(ASSETS / "badge-classifier.npz", allow_pickle=False) as archive:
        return BadgeArtReader(dict(archive))


def _badge_texture(patch):
    """Measure local contrast and edges, including for monochrome badges on patterned banners."""
    tile = cv2.resize(patch, (24, 24), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(tile, cv2.COLOR_BGR2LAB).astype(np.float32)
    dx = cv2.Sobel(lab, -1, 1, 0, ksize=3) * .125
    dy = cv2.Sobel(lab, -1, 0, 1, ksize=3) * .125
    energy = np.sqrt((dx * dx + dy * dy).sum(axis=2)).reshape(4, 6, 4, 6)
    cells = (1, 3)
    pooled = [energy.mean(axis=cells), energy.max(axis=cells)]
    pooled.extend((energy > threshold).mean(axis=cells) * 100 for threshold in (8, 20, 40))
    color = lab.reshape(4, 6, 4, 6, 3)
    pooled.extend([color.std(axis=cells), np.ptp(color, axis=cells)])
    return np.concatenate([part.ravel() for part in pooled]).astype(np.float32)


@lru_cache(maxsize=1)
def _occupancy_model():
    return cv2.ml.RTrees_load(str(ASSETS / "badge-occupancy.xml.gz"))


def read_badge(patches):
    if len(patches) < 2:
        return "unknown", None
    votes = _occupancy_model().getVotes(np.stack([_badge_texture(p) for p in patches]), 0)
    worn = votes[1:, votes[0] == 1].ravel() / votes[1:].sum(axis=1)
    if np.all(worn >= .70):
        return "observed", badge_reader().identify(patches)
    if np.all(worn <= .25):
        return "empty", None
    return "unknown", None


def _mastery_error(patch, icon):
    # The small star strip in the upper left distinguishes adjacent mastery levels.
    # Check the whole weapon too, allowing for scaling and subpixel placement.
    target = patch.astype(np.float32)
    size = len(target)
    background = np.median(target[[0, 0, -1, -1], [0, -1, 0, -1]], axis=0)
    alpha = icon[:, :, 3:] / np.float32(255)
    art = icon[:, :, :3] * alpha + background * (1 - alpha)
    best = float("inf")
    for width in (size - 2, size - 1, size):
        tile = cv2.resize(art, (width, width), interpolation=cv2.INTER_AREA)
        center = (size - width) / 2
        for dx in (-.5, .5, 1.5):
            for dy in (-.5, .5, 1.5):
                transform = np.float32([[1, 0, center + dx], [0, 1, center + dy]])
                fitted = cv2.warpAffine(tile, transform, (size, size), borderValue=background.tolist())
                errors = np.square(cv2.GaussianBlur(fitted, (3, 3), .8) - target)
                stars = errors[:round(size * .28), :round(size * .55)]
                best = min(best, float(np.sqrt(errors.mean() + stars.mean())))
    return best


def match_mastery_badge(patches, pack, labels):
    """Confirm an ambiguous weapon level against the user's imported illustrations."""
    from .image_files import read_image
    from .local_artwork import artwork_image

    if len(patches) != 2 or any(len(patch) < 40 for patch in patches):
        return None
    reader = badge_reader()
    families = [str(reader.candidate([p])[0]).rsplit("_Lv", 1)[0] for p in patches]
    family = families[0]
    if not family.startswith("WeaponLevel_") or family != families[1]:
        return None
    scores = [[], []]
    for index in reader.groups[family]:
        key = str(reader.bank["classes"][index])
        path = artwork_image(pack, "badges", key, labels.get(key))
        icon = read_image(path, cv2.IMREAD_UNCHANGED) if path else None
        # All competing levels must be present to confirm which one was worn.
        if icon is None or icon.ndim != 3 or icon.shape[2] != 4:
            return None
        for row, patch in zip(scores, patches):
            row.append((_mastery_error(patch, icon), key))
    winners = []
    for row in scores:
        if len(row) < 2:
            return None
        (best, key), (second, _) = sorted(row)[:2]
        if best > 35 or second - best < 8:
            return None
        winners.append(key)
    return winners[0] if winners[0] == winners[1] else None


@lru_cache(maxsize=1)
def weapon_model():
    with np.load(ASSETS / "weapon-classifier.npz", allow_pickle=False) as archive:
        return dict(archive)


def read_hud_weapon(patch):
    model = weapon_model()
    shape = weapon_features(patch) - model["mean"]
    scores = np.einsum("f,fc->c", shape, model["w"])
    runner_up, best = np.argsort(scores)[-2:]
    name = str(model["classes"][best])
    if scores[best] - scores[runner_up] >= model["margin"]:
        return name
    if name in model["scope_classes"]:
        # The sight changes only a small part of the icon. Confirm the leading
        # identity with a classifier trained on the local high-frequency detail.
        tile = cv2.resize(patch, (48, 48), interpolation=cv2.INTER_AREA)
        lab = cv2.cvtColor(tile, cv2.COLOR_BGR2LAB).astype(np.float32)
        detail = lab - cv2.GaussianBlur(lab, (0, 0), 1.8)
        core = cv2.resize(detail[10:36, 4:44], (20, 13), interpolation=cv2.INTER_AREA)
        detail_scores = np.einsum("i,ij->j", core.ravel() / 32, model["scope_w"]) + model["scope_b"]
        index = detail_scores.argmax()
        if (detail_scores[index] >= .70 and np.ptp(detail_scores) >= .35
                and name == model["scope_classes"][index]):
            return name
    return None
