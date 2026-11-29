"""Resolve the eight live HUD slots against the color icons for individual weapon kits."""
from collections import defaultdict
from functools import lru_cache
import json

import cv2
import numpy as np

from .battle_reading import ASSETS


@lru_cache(maxsize=1)
def weapon_kits():
    return json.loads((ASSETS / "battle_weapon_kits.json").read_text(encoding="utf-8"))


def slot_patch(image, index):
    h, w = image.shape[:2]
    if h < 480 or abs(w / h - 16 / 9) > .02:
        return None
    x = HudWeapons.centers[index]
    return image[round(23*h/1080):round(115*h/1080),
                 round((x-46)*w/1920):round((x+46)*w/1920)]


def hud_species(patch):
    """Read the exposed crown around a confirmed HUD weapon. Occluded crowns stay unknown."""
    if patch is None:
        return None
    hsv = cv2.cvtColor(cv2.resize(patch, (92, 92), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2HSV)
    core = hsv[7:15, 43:49].reshape(-1, 3)
    colored = core[(core[:, 1] > 80) & (core[:, 2] > 65)]
    if len(colored) < 36:
        return None
    hue = np.bincount(colored[:, 0], minlength=180).argmax()
    delta = np.abs(hsv[:, :, 0].astype(int) - hue)
    ink = (np.minimum(delta, 180 - delta) < 7) & (hsv[:, :, 1] > 75) & (hsv[:, :, 2] > 60)
    y, x = np.mgrid[7:21, 0:92]
    dx = np.abs(x - 46)
    crown = ink[7:21]
    if ink[7:15, 43:49].mean() < .79 or crown[dx > 36].mean() > .24:
        return None
    # These two bands fall inside a round crown and outside the sloping sides of a pointed one.
    shoulders = (dx > y * .83 + 4) & (dx < y * .83 + 9)
    left, right = (crown[shoulders & side].mean() for side in (x < 46, x > 46))
    if min(left, right) > .78:
        return "octopus"
    inner = (dx > y * .55 - 1) & (dx < y * .70 + 1)
    if max(left, right) < .23 and crown[inner].mean() > .68:
        return "squid"
    return None


def agreed_species(readings):
    observed = [kind for kind in readings if kind]
    return observed[0] if len(observed) >= 3 and len(set(observed)) == 1 else None


class HudWeapons:
    # Centers of the two teams on the standard 16:9 battle HUD, normalized from a 1080p frame.
    centers = (568, 656, 745, 833, 1085, 1173, 1262, 1350)

    def __init__(self):
        with np.load(ASSETS / "battle_hud_icons.npz", allow_pickle=False) as archive:
            self.names = archive["names"].tolist()
            icons = archive["icons"].astype(np.float32)
        self.alpha = icons[:, :, :, 3] / 255
        self.rgb = icons[:, :, :, :3] / np.maximum(.01, self.alpha[:, :, :, None])
        self.opaque = (self.alpha > .92).astype(np.float32)
        self.colors = (self.rgb * self.opaque[:, :, :, None]).reshape(len(icons), -1)
        self.squares = (self.colors**2).sum(axis=1)
        self.weights = self.opaque.reshape(len(icons), -1)
        self.area = 3 * self.weights.sum(axis=1)

    def _distinguishable(self, image, first, other):
        # A sticker or scope occupies little of the silhouette. Compare those pixels directly.
        a, b = self.rgb[first], self.rgb[other]
        alpha, beta = self.alpha[first], self.alpha[other]
        overlap = (alpha > .92) & (beta > .92) & (((a-b)**2).mean(axis=2) > 20**2)
        if np.count_nonzero(overlap) < 16:
            return False
        error_a = np.sqrt(((a[overlap] - image[overlap])**2).mean(axis=1))
        error_b = np.sqrt(((b[overlap] - image[overlap])**2).mean(axis=1))
        advantage = np.median(error_b - error_a)
        if advantage >= 12:
            return True
        extension = (alpha > .92) & (beta < .08)
        if advantage < 6 or np.count_nonzero(extension) < 32:
            return False
        return np.median(np.sqrt(((a[extension] - image[extension])**2).mean(axis=1))) < 25

    def read_slot(self, patch):
        image = cv2.resize(patch, (64, 64), interpolation=cv2.INTER_AREA).astype(np.float32)
        energy = (image**2).sum(axis=2).ravel()
        squared = self.squares + np.einsum("ij,j->i", self.weights, energy)
        squared -= 2 * np.einsum("ij,j->i", self.colors, image.ravel())
        error = np.sqrt(np.maximum(0, squared) / self.area)
        best = error.argmin()
        if error[best] > 43:
            return None
        for other in np.flatnonzero(error < error[best] + 8):
            if other != best and not self._distinguishable(image, best, other):
                return None
        return self.names[best]

    def read_frame(self, image):
        h, w = image.shape[:2]
        if h < 480 or abs(w/h - 16/9) > .02:
            return [None] * 8
        slots = [self.read_slot(slot_patch(image, i)) for i in range(len(self.centers))]
        # Maps, the countdown overlay, postgame and fades can contain isolated icon-like shapes.
        if sum(bool(name) for name in slots) < 5 or not any(slots[:4]) or not any(slots[4:]):
            return [None] * 8
        return slots

    def identify(self, frames):
        votes = [defaultdict(list) for _ in self.centers]
        species = [defaultdict(list) for _ in self.centers]
        last = -float("inf")
        for at, file, image in frames:
            if at < last + .55:
                continue
            last = at
            for i, (tally, name) in enumerate(zip(votes, self.read_frame(image))):
                if name and file not in tally[name]:
                    tally[name].append(file)
                    species[i][name].append(hud_species(slot_patch(image, i)))
        result = {}
        for i, tally in enumerate(votes):
            ranked = sorted(tally.items(), key=lambda item: -len(item[1]))
            if ranked and len(ranked[0][1]) >= 3 and not any(len(files) >= 2 for _, files in ranked[1:]):
                name, files = ranked[0]
                row = {"main_weapon": name, "evidence": files[:3],
                       "species": agreed_species(species[i][name]) or "unknown"}
                result[("ally" if i < 4 else "enemy", i % 4 + 1)] = row
        return result



class ModelHudWeapons(HudWeapons):
    """Use the trained HUD classifier with the same independent-frame voting and slot bindings."""

    def __init__(self):
        # The learned reader only needs coefficients, which are cached on first use.
        pass

    def read_slot(self, patch):
        from .equipment import read_hud_weapon
        return read_hud_weapon(patch)

    def read_frame(self, image):
        from .battle_wipes import hud_strip, wiped_side
        if wiped_side(hud_strip(image)) is None:
            return [None] * len(self.centers)
        return super().read_frame(image)
