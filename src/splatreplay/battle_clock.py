"""Read the in-game clock from a calibrated 600 × 300 objective HUD crop."""

import cv2
import numpy as np

from .hud_text import digit_class, marker_scores


def read_clock(hud):
    if hud is None or hud.shape[:2] != (300, 600):
        return {}
    region = hud[40:100, 235:365]
    blue, green, red = cv2.split(region.astype(np.int16))
    # The orange Chinese overtime banner replaces all three clock digits.
    warm = np.uint8((red > 140) & (green > 55) & (red - blue > 65) & (green - blue > 14)) * 255
    if marker_scores(warm[15:54, 15:115], "overtime").max() >= .82:
        return {"overtime": True}

    mask = np.uint8(np.minimum(red, green) > 176) * 255
    stats = cv2.connectedComponentsWithStats(mask)[2][1:]
    dots = sorted((y for x, y, w, h, area in stats
                   if 44 <= x <= 51 and 5 <= w <= 11 and 5 <= h <= 11 and area >= 24))
    if len(dots) != 2 or not 11 <= dots[1] - dots[0] <= 19:
        return {}
    result = []
    for left, right in ((15, 46), (57, 84), (81, 111)):
        parts = [(x, y, w, h) for x, y, w, h, area in stats if left <= x < right and x + w <= right + 3
                 and 13 <= y <= 23 and 28 <= h <= 38 and 6 <= w <= 24 and area >= 105]
        if len(parts) != 1:
            return {}
        x, y, w, h = parts[0]
        glyph = cv2.resize(mask[y:y+h, x:x+w], (20, 32), interpolation=cv2.INTER_AREA)
        digit = digit_class(glyph, "clock")
        if digit is None:
            return {}
        result.append(digit)
    mins, tens, units = result
    seconds = 60 * mins + 10 * tens + units
    return {"remaining_sec": seconds} if tens <= 5 and seconds <= 300 else {}


def verify_clock_samples(samples):
    """Corroborate a numeric read with another observed HUD; never extrapolate through maps or results."""
    observed = [row for row in samples if row.get("remaining_sec") is not None]
    confirmed = set()
    for i, a in enumerate(observed):
        for j in range(i + 1, len(observed)):
            b = observed[j]
            elapsed = b["at"] - a["at"]
            if elapsed > 8:
                break
            delta = a["remaining_sec"] - b["remaining_sec"]
            if elapsed > 0 and delta >= 0 and abs(delta - elapsed) <= 1.05:
                confirmed.update((i, j))
    for i, row in enumerate(observed):
        if i not in confirmed:
            del row["remaining_sec"]
