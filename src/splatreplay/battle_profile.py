"""Cadence of recognition, evidence bursts and offline death-card inspection."""
from collections import deque
from dataclasses import dataclass
from functools import lru_cache
import math
import os
import platform
import subprocess


@dataclass(frozen=True)
class SamplingRate:
    name: str
    live: float
    baseline: float
    burst: float
    frame_limit: int


PRESETS = {
    "eco": SamplingRate("eco", 5, 1, 2, 320),
    "balanced": SamplingRate("balanced", 8, 2, 5, 640),
    "detail": SamplingRate("detail", 12, 3, 12, 1200),
}
MODES = ("auto", *PRESETS, "custom")
LABELS = {"eco": "节能", "balanced": "均衡", "detail": "精细"}


@lru_cache(maxsize=1)
def device_capacity():
    cores = os.cpu_count() or 2
    try:
        if platform.system() == "Darwin":
            memory = int(subprocess.check_output(["/usr/sbin/sysctl", "-n", "hw.memsize"],
                         timeout=1, stderr=subprocess.DEVNULL))
        elif platform.system() == "Windows":
            import ctypes
            class MemoryStatus(ctypes.Structure):
                _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32),
                            ("total_physical", ctypes.c_uint64), ("remaining", ctypes.c_uint64 * 6)]
            status = MemoryStatus()
            status.length = ctypes.sizeof(status)
            memory = status.total_physical if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else 0
        else:
            memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (OSError, ValueError, subprocess.SubprocessError):
        memory = 0
    return cores, memory // 2**30


def recommended_mode(cores, gib):
    if cores >= 10 and gib >= 24:
        return "detail"
    return "balanced" if cores >= 6 and (gib >= 8 or not gib) else "eco"


def recommendation_text():
    cores, gib = device_capacity()
    memory = f" · {gib} GB" if gib else ""
    return f"本机 {cores} 核{memory}，建议从{LABELS[recommended_mode(cores, gib)]}档开始。自动档会根据 OBS 取帧和识别的实际耗时调整。"


def sample_rate(mode, custom=5):
    if mode == "auto":
        mode = recommended_mode(*device_capacity())
    if mode == "custom":
        return SamplingRate("custom", custom, min(3., custom), custom, max(320, math.ceil(100*custom)))
    return PRESETS[mode]


class SamplingClock:
    def __init__(self, mode, custom):
        self.auto = mode == "auto"
        self.rate = sample_rate(mode, custom)
        self.ceiling = self.rate
        self.costs = deque(maxlen=32)
        self.fast_windows = 0
        self.last_stats = {}
        self.healthy_intervals = 2

    def observe_obs(self, stats):
        if not self.auto:
            return
        previous, self.last_stats = self.last_stats, dict(stats)
        ratios = []
        for prefix in ("render", "output"):
            frames, skips = prefix+"TotalFrames", prefix+"SkippedFrames"
            if all(isinstance(s.get(key), (int, float)) for s in (previous, stats) for key in (frames, skips)):
                total, dropped = stats[frames]-previous[frames], stats[skips]-previous[skips]
                if total >= 50 and 0 <= dropped <= total:
                    ratios.append(dropped/total)
        if ratios and max(ratios) > .01:
            levels = list(PRESETS.values())
            self.rate = levels[max(0, levels.index(self.rate)-1)]
            self.healthy_intervals = self.fast_windows = 0
        elif ratios:
            self.healthy_intervals = min(2, self.healthy_intervals+1)

    def observe(self, ms):
        if not self.auto:
            return
        self.costs.append(ms)
        if len(self.costs) < self.costs.maxlen:
            return
        p95 = sorted(self.costs)[-2]
        self.costs.clear()
        choices = [p for p in PRESETS.values() if p.live <= self.ceiling.live]
        affordable = [p for p in choices if p95*p.live <= 530]
        target = (affordable or choices[:1])[-1]
        if target.live <= self.rate.live:
            self.fast_windows = 0
            self.rate = target
        elif self.healthy_intervals == 2:
            self.fast_windows += 1
            if self.fast_windows >= 3:
                self.rate = target
                self.fast_windows = 0
