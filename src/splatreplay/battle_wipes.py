"""A team wipe needs four crossed HUD slots on the same side of the battle clock."""
from pathlib import Path
import subprocess

import cv2
import numpy as np

from .hud_text import marker_scores


def hud_strip(frame):
    h, w = frame.shape[:2]
    if h < 300 or abs(w/h - 16/9) > .025:
        return None
    return cv2.resize(frame[:round(h*64/540)], (960, 64), interpolation=cv2.INTER_AREA)


def wiped_side(strip):
    if strip is None:
        return None
    clock = strip[25:45, 455:505]
    # The countdown changes from white to yellow in the final seconds.
    bright = (clock[:, :, 1] >= 165) & (clock[:, :, 2] >= 165)
    if not .04 < bright.mean() < .58 or (clock.max(axis=2) < 62).mean() < .28:
        return None
    band = strip[5:62, 252:705]
    low, high = band.min(axis=2), band.max(axis=2)
    grey = ((high-low < 19) & (high < 144) & (low > 72)).astype(np.uint8)*255
    # A lower count may be an ordinary splat, the map or an animation.
    def all_down(centers):
        return all(marker_scores(grey[:, x-252-26:x-252+27], "cross").max() >= .53
                   for x in centers)

    left = all_down((284, 328, 372, 416))
    right = all_down((542, 586, 631, 675))
    if left != right:
        standing = band[:, 285:] if left else band[:, :190]
        if (np.ptp(standing, axis=2) > 42).mean() > .07:
            return "ally" if left else "enemy"
    return "playing"


class WipeTracker:
    def __init__(self):
        self.candidate = self.active = None
        self.since = self.last = self.clearing = float("-inf")

    def observe(self, strip, at):
        if at - self.last < .19:
            return None
        gap, self.last = at-self.last, at
        side = wiped_side(strip)
        if side not in {"ally", "enemy"}:
            self.candidate = None
            if side == "playing" and self.active:
                if self.clearing == float("-inf") or gap > 1.1:
                    self.clearing = at
                if at-self.clearing >= 1.4:
                    self.active = None
            else:
                self.clearing = float("-inf")
            return None
        self.clearing = float("-inf")
        if self.candidate != side or gap > 1.1:
            self.candidate, self.since = side, at
        if side != self.active and at - self.since >= .28:
            self.active = side
            return self.since, side
        return None


def movie_wipes(check, duration):
    from .share_export import BACKGROUND_PROCESS_FLAGS, ffmpeg_binary
    path = check.get("media_path")
    offset = check.get("movie_start_relative_seconds")
    if (check.get("alignment_pairs", 0) < 3 or not path or not isinstance(offset, (float, int))
            or not Path(path).is_file() or duration <= offset):
        return []
    cmd = [ffmpeg_binary(), "-nostdin", "-loglevel", "error", "-threads", "2", "-filter_threads", "1",
           "-i", path, "-an", "-sn", "-threads", "1", "-t", str(duration-offset),
           "-vf", "fps=3,scale=960:540:flags=area,crop=960:64:0:0",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    tracker, events = WipeTracker(), []
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=BACKGROUND_PROCESS_FLAGS) as process:
        size, frame = 960*64*3, 0
        while len(raw := process.stdout.read(size)) == size:
            found = tracker.observe(np.frombuffer(raw, np.uint8).reshape(64, 960, 3), offset+frame/3)
            if found:
                at, side = found
                events.append({"at": round(at, 3), "side": side, "movie_second": round(at-offset, 3)})
            frame += 1
        if process.wait() != 0:
            return []
    return events
