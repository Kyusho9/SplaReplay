"""Calibrated local detectors; no bundled language/model assumptions.

Templates are user-provided evidence from the actual source. Confidence is a
template similarity, *not* a measured probability or a claimed accuracy rate.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .image_files import read_image
import cv2
import numpy as np

KINDS = {"death", "kill", "match_end", "match_start", "match_active", "lobby",
         "player_alive", "results_personal", "results_team", "results_exit", "results_skip", "match_intro"}
REQUIRED_KINDS = {"death", "match_end", "match_start"}


@dataclass(frozen=True)
class Detection:
    kind: str
    observed_at: float
    confidence: float
    count: int = 1
    reason: str = ""
    uncertain: bool = False


@dataclass
class Observation:
    status: str
    events: list[Detection] = field(default_factory=list)
    scores: dict[str, float] = field(default_factory=dict)
    reason: str = ""
    issue: str = ""


class GameAdapter(Protocol):
    def process(self, frame: np.ndarray, observed_at: float) -> Observation: ...
    def reset(self) -> None: ...


def normalized_rect(value: object) -> tuple[float, float, float, float]:
    """Validate x, y, width, height; coordinates refer to the enclosing region."""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ValueError("识别区域必须为 [x, y, width, height]")
    rect = tuple(float(v) for v in value)
    x, y, w, h = rect
    if not all(math.isfinite(v) for v in rect):
        raise ValueError("识别区域不能包含非有限数")
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > 1.000001 or y + h > 1.000001:
        raise ValueError("识别区域必须完全位于 0～1 的归一化范围")
    return rect


def pixel_rect(rect: object, width: int, height: int) -> tuple[int, int, int, int]:
    x, y, w, h = normalized_rect(rect)
    x0, y0 = round(x * width), round(y * height)
    x1, y1 = round((x + w) * width), round((y + h) * height)
    if x1 <= x0 or y1 <= y0:
        raise ValueError("识别区域不足一个像素")
    return x0, y0, min(x1, width), min(y1, height)


def crop(image: np.ndarray, rect: object) -> np.ndarray:
    x0, y0, x1, y1 = pixel_rect(rect, image.shape[1], image.shape[0])
    return image[y0:y1, x0:x1]


def _gray(image: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image


def _score(image: np.ndarray, template: np.ndarray) -> float:
    if image.shape[0] < template.shape[0] or image.shape[1] < template.shape[1]:
        return 0.0
    result = cv2.matchTemplate(image, template, cv2.TM_CCOEFF_NORMED)
    return float(np.clip(np.nan_to_num(result, nan=0).max(), 0, 1))


@dataclass
class _Latch:
    hits: int = 0
    misses: int = 0
    fired: bool = False

    def update(self, present: bool, confirm: int, release: int) -> bool:
        if present:
            self.misses = 0
            self.hits += 1
            if not self.fired and self.hits >= confirm:
                self.fired = True
                return True
        else:
            self.hits = 0
            self.misses += 1
            if self.misses >= release:
                self.fired = False
        return False


@dataclass
class NotificationRow:
    """Row identity is a visual signature, not an OCR nickname."""

    signature: np.ndarray
    y: float
    confidence: float = 1.0


@dataclass
class _Track:
    signature: np.ndarray
    y: float
    last_seen: float
    hits: int = 1
    counted: bool = False
    eligible: bool = True
    missing_since: float | None = None


def _signature_similarity(a: np.ndarray, b: np.ndarray) -> float:
    # Small translated crops tolerate anchor jitter and a few pixels of text animation.
    aa = cv2.resize(_gray(a), (96, 24), interpolation=cv2.INTER_AREA).astype(np.float32)
    bb = cv2.resize(_gray(b), (96, 24), interpolation=cv2.INTER_AREA).astype(np.float32)
    if float(aa.std()) < 2 or float(bb.std()) < 2:
        return 0.0
    padded = cv2.copyMakeBorder(aa, 2, 2, 3, 3, cv2.BORDER_REPLICATE)
    return _score(padded, bb)


class NotificationTracker:
    """Conservative finite-lived multiset of visual notification rows.

    Startup rows are a baseline, never retrospectively counted. Rows that change
    identity while the visible count is unchanged are ambiguous (e.g. animation
    versus replacement), so they are not invented as kills. Absence expires an
    identity; the same nickname can then be a new notification later.
    """

    def __init__(self, confirm_frames: int = 2, release_seconds: float = 0.8,
                 similarity_threshold: float = 0.90, max_rows: int = 4,
                 *, settle_new_row: bool = False):
        self.confirm_frames = confirm_frames
        self.release_seconds = release_seconds
        self.similarity_threshold = similarity_threshold
        self.max_rows = max_rows
        self.settle_new_row = settle_new_row
        self.reset()

    def reset(self) -> None:
        self.tracks: list[_Track] = []
        self.initialized = False
        self.previous_count = 0
        self.last_at: float | None = None

    def suspend(self, now: float) -> None:
        """An obscured HUD is not observed absence of its notification rows."""
        if self.last_at is not None and now < self.last_at:
            self.reset()
        self.last_at = now
        for track in self.tracks:
            track.hits = 0
            track.missing_since = None

    def update(self, rows: list[NotificationRow], now: float,
               *, reliable: bool = True) -> tuple[int, bool, str]:
        if not reliable or len(rows) > self.max_rows:
            # A moving/fading row may momentarily extend outside its calibrated
            # area. Retain established identities so animation cannot establish
            # a new baseline or turn a reappearing old row into another kill.
            self.suspend(now)
            return 0, True, "通知区域不完整或无法确定新增数量"
        if self.last_at is not None and now < self.last_at:
            self.reset()
        self.last_at = now
        # Slow sampling alone is not evidence that a row disappeared. Only
        # observed absence starts the expiry clock, so a 1 fps profile can still
        # confirm persistent rows with a sub-second absence threshold.
        self.tracks = [t for t in self.tracks if t.missing_since is None or
                       now - t.missing_since < self.release_seconds]
        if not self.initialized:
            self.tracks = [_Track(r.signature.copy(), r.y, now, counted=True) for r in rows]
            self.initialized = True
            self.previous_count = len(rows)
            return 0, bool(rows), "已有通知作为初始基线" if rows else "通知基线就绪"

        # One-to-one matching makes two simultaneous identical-looking rows two
        # objects, while scrolling the same rows does not create additional ones.
        pairs = []
        for ri, row in enumerate(rows):
            for ti, track in enumerate(self.tracks):
                similarity = _signature_similarity(row.signature, track.signature)
                if similarity >= self.similarity_threshold:
                    pairs.append((similarity, -abs(row.y - track.y), ri, ti))
        used_rows: set[int] = set()
        used_tracks: set[int] = set()
        count = 0
        for _, _, ri, ti in sorted(pairs, reverse=True):
            if ri in used_rows or ti in used_tracks:
                continue
            used_rows.add(ri)
            used_tracks.add(ti)
            row, track = rows[ri], self.tracks[ti]
            # A missing observation breaks confirmation without discarding identity.
            if track.last_seen < now and track.hits == 0:
                track.hits = 1
            else:
                track.hits += 1
            track.y, track.last_seen, track.missing_since = row.y, now, None
            if track.hits >= self.confirm_frames and not track.counted:
                if track.eligible:
                    count += 1
                track.counted = True

        unmatched = [r for i, r in enumerate(rows) if i not in used_rows]
        # Stable existing tracks plus new rows, or a new notification after a
        # fully empty display, are countable. Same-count visual substitutions
        # are deliberately uncertain until real samples justify a stronger rule.
        eligible = (not unmatched or self.previous_count == 0 or
                    (len(rows) > self.previous_count and len(used_rows) >= self.previous_count))
        # An animated first appearance can change fingerprint before confirmation.
        # Transfer only one pending onset; stable rows and obscured HUDs cannot mint a kill.
        if (self.settle_new_row and not eligible and len(rows) == len(unmatched) == len(self.tracks) == 1):
            pending = self.tracks[0]
            if (pending.eligible and not pending.counted and pending.hits > 0 and
                    pending.missing_since is None and 0 < now - pending.last_seen <= .35 and
                    abs(pending.y - rows[0].y) < .012):
                self.tracks.clear()
                eligible = True
        uncertain = bool(unmatched) and not eligible
        for ti, track in enumerate(self.tracks):
            if ti not in used_tracks:
                track.hits = 0
                if track.missing_since is None:
                    track.missing_since = now
        for row in unmatched:
            track = _Track(row.signature.copy(), row.y, now, eligible=eligible)
            if self.confirm_frames <= 1:
                track.counted = True
                if eligible:
                    count += 1
            self.tracks.append(track)
        self.previous_count = len(rows)
        return count, uncertain, ("通知外观替换，新增数量不确定" if uncertain else "已跟踪本人通知新增")


def _has_replay_marker(game):
    """Detect the pink replay lozenge and its white ring/play glyph at the top left."""
    if game.ndim != 3:
        return False
    h, w = game.shape[:2]
    corner = game[round(.03*h):round(.104*h), round(.02*w):round(.077*w), :3]
    if not corner.size:
        return False
    icon = cv2.resize(corner, (54, 40), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(icon, cv2.COLOR_BGR2HSV)
    pink = cv2.inRange(hsv, (146, 141, 121), (176, 255, 255)) != 0
    white = (icon.min(axis=2) > 175) & (np.ptp(icon, axis=2) < 110)
    return (pink[7:32, 8:45].mean() >= .41 and white[5:35, 10:44].mean() >= .10
            and white[15:26, 24:33].mean() >= .18
            and white[15:24, 13:17].mean() >= .4 and white[29:33, 23:30].mean() >= .38
            and pink[15:25, 6:12].mean() >= .65)


class SplatoonAdapter:
    # Finish ribbons can leave and re-enter the frame during the same animation.
    FINISH_ANIMATION_GAP = 8.0

    def __init__(self, calibration_path: Path | str | None):
        self.path = Path(calibration_path) if calibration_path else None
        self.profile: dict = {}
        self.rules: list[dict] = []
        self.notification_config: dict | None = None
        self.error = "识别未校准"
        self.last_boxes: list[tuple[str, tuple[int, int, int, int], float]] = []
        self.notification_tracker: NotificationTracker | None = None
        self.death_lifecycle_enabled = False
        if self.path and self.path.is_file():
            try:
                self._load()
                self.error = ""
            except (ValueError, TypeError, KeyError, OSError, cv2.error) as exc:
                self.rules = []
                self.error = f"校准文件无效：{exc}"
        self.reset()

    @property
    def missing_kinds(self) -> list[str]:
        return sorted(REQUIRED_KINDS - {r["kind"] for r in self.rules})

    @property
    def ready(self) -> bool:
        return not self.error and not self.missing_kinds

    @property
    def calibrated(self) -> bool:
        return self.ready

    @property
    def reason(self) -> str:
        if self.error:
            return self.error
        return ("识别未校准：缺少 " + ", ".join(self.missing_kinds)
                if self.missing_kinds else "识别已校准；实际准确率仍需样本验证")

    def _read_template(self, filename: str) -> np.ndarray:
        p = (self.path.parent / filename).resolve()
        # Profiles can refer to any user-selected local image, but cannot fetch
        # network models. The paths are never executed.
        template = read_image(str(p), cv2.IMREAD_GRAYSCALE)
        if template is None or min(template.shape) < 3 or float(template.std()) < 4:
            raise ValueError(f"模板不可读、过小或缺少可区分纹理：{p.name}")
        return template

    def _load(self) -> None:
        if self.path.stat().st_size > 2_000_000:
            raise ValueError("校准文件过大")
        self.profile = json.loads(self.path.read_text(encoding="utf-8"))
        if self.profile.get("schema_version") != 1 or self.profile.get("locale") != "zh-CN":
            raise ValueError("仅支持 schema_version=1、locale=zh-CN 的本地校准")
        self.game_roi = normalized_rect(self.profile.get("game_roi", [0, 0, 1, 1]))
        size = self.profile["reference_size"]
        if len(size) != 2 or min(size) < 16 or max(size) > 16384:
            raise ValueError("参考画面尺寸无效")
        self.reference_size = tuple(int(v) for v in size)
        x0, y0, x1, y1 = pixel_rect(self.game_roi, *self.reference_size)
        self.canonical_size = (x1 - x0, y1 - y0)
        for key, default, minimum, maximum in (
            ("aspect_tolerance", 0.03, 0, 0.1), ("max_frame_gap", 1.0, 0.05, 60),
        ):
            value = float(self.profile.get(key, default))
            if not math.isfinite(value) or not minimum <= value <= maximum:
                raise ValueError(f"校准参数 {key} 超出有效范围")
            self.profile[key] = value
        for source_rule in self.profile.get("rules", []):
            rule = dict(source_rule)
            rule.setdefault("name", rule["kind"])
            if rule["kind"] not in KINDS - {"kill"}:
                raise ValueError("本人击倒必须使用通知跟踪器，不能用单个模板直接计数")
            if not 1 <= int(rule.get("confirm_frames", 2)) <= 30:
                raise ValueError("confirm_frames 必须在 1～30")
            if not 1 <= int(rule.get("release_frames", 3)) <= 60:
                raise ValueError("release_frames 必须在 1～60")
            recent_alive = rule.get("recent_alive_seconds")
            if recent_alive is not None:
                if (rule["kind"] != "death" or isinstance(recent_alive, bool)
                        or not isinstance(recent_alive, (int, float)) or not math.isfinite(recent_alive)
                        or not .2 <= recent_alive <= 5):
                    raise ValueError("环境阵亡规则的近期存活窗口无效")
            rule["evidence"] = [dict(e) for e in rule.get("evidence", [])]
            if not rule["evidence"]:
                raise ValueError("每条规则至少需要一项真实模板证据")
            rule["preceding_alive_evidence"] = [dict(e) for e in rule.get("preceding_alive_evidence", [])]
            if rule["preceding_alive_evidence"] and recent_alive is None:
                raise ValueError("阵亡前的 HUD 证据需要近期存活窗口")
            for evidence in (*rule["evidence"], *rule["preceding_alive_evidence"]):
                evidence["roi"] = normalized_rect(evidence["roi"])
                threshold = float(evidence.get("threshold", 0.93))
                if not 0.5 <= threshold <= 1:
                    raise ValueError("模板阈值必须在 0.5～1")
                evidence["threshold"] = threshold
                evidence["images"] = [self._read_template(p) for p in evidence["templates"]]
                if not evidence["images"]:
                    raise ValueError("模板列表不能为空")
                ex0, ey0, ex1, ey1 = pixel_rect(evidence["roi"], *self.canonical_size)
                if any(image.shape[0] > ey1 - ey0 or image.shape[1] > ex1 - ex0 for image in evidence["images"]):
                    raise ValueError("模板大于识别区域，不能匹配；请重新校准")
            self.rules.append(rule)
        lifecycle = self.profile.get("death_lifecycle", {})
        if (not isinstance(lifecycle, dict) or
                not isinstance(lifecycle.get("enabled", False), bool) or
                lifecycle.get("rearm_kind", "player_alive") != "player_alive"):
            raise ValueError("死亡生命周期配置无效")
        self.death_lifecycle_enabled = bool(lifecycle.get("enabled", False))
        if self.death_lifecycle_enabled and not any(r["kind"] == "player_alive" for r in self.rules):
            raise ValueError("合并死亡证据需要本人存活的正向校准规则")
        if any(r.get("recent_alive_seconds") for r in self.rules) and not any(r["kind"] == "player_alive" for r in self.rules):
            raise ValueError("环境阵亡规则需要本人存活的正向证据")
        config = self.profile.get("kill_notifications")
        if config:
            self.notification_config = dict(config)
            for key in ("roi", "fingerprint_roi"):
                self.notification_config[key] = normalized_rect(config[key])
            self.notification_config["images"] = [self._read_template(p) for p in config["anchor_templates"]]
            if not self.notification_config["images"]:
                raise ValueError("通知锚点模板不能为空")
            for key in ("row_size", "anchor_offset"):
                if len(config[key]) != 2 or not all(math.isfinite(float(v)) for v in config[key]):
                    raise ValueError("通知行尺寸与锚点偏移无效")
            if min(config["row_size"]) <= 0 or max(config["row_size"]) > 1:
                raise ValueError("通知行尺寸必须在 0～1")
            if min(config["anchor_offset"]) < 0:
                raise ValueError("锚点必须位于通知行内")
            if not 0.5 <= float(config.get("threshold", 0.94)) <= 1:
                raise ValueError("通知阈值无效")
            if not 1 <= int(config.get("confirm_frames", 2)) <= 30:
                raise ValueError("通知确认帧数无效")
            if not 0.05 <= float(config.get("release_seconds", 0.8)) <= 10:
                raise ValueError("通知身份保留时间无效")
            if not 0.5 <= float(config.get("similarity_threshold", 0.9)) <= 1:
                raise ValueError("通知相似度阈值无效")
            if not 1 <= int(config.get("max_rows", 4)) <= 16:
                raise ValueError("通知最大行数无效")
            self.notification_config["threshold"] = float(config.get("threshold", 0.94))
            self.notification_config["confirm_frames"] = int(config.get("confirm_frames", 2))
            self.notification_config["release_seconds"] = float(config.get("release_seconds", 0.8))
            self.notification_config["similarity_threshold"] = float(config.get("similarity_threshold", 0.9))
            self.notification_config["max_rows"] = int(config.get("max_rows", 4))
            visibility_rules = config.get("visibility_rules", [])
            if (not isinstance(visibility_rules, list) or
                    any(name not in {r["name"] for r in self.rules} for name in visibility_rules)):
                raise ValueError("通知可见性规则必须引用已有校准规则")
            self.notification_config["visibility_rules"] = list(visibility_rules)
            self.notification_config["row_size"] = tuple(float(v) for v in config["row_size"])
            self.notification_config["anchor_offset"] = tuple(float(v) for v in config["anchor_offset"])
            cw, ch = self.canonical_size
            rw, rh = round(float(config["row_size"][0]) * cw), round(float(config["row_size"][1]) * ch)
            ox, oy = round(float(config["anchor_offset"][0]) * cw), round(float(config["anchor_offset"][1]) * ch)
            nx0, ny0, nx1, ny1 = pixel_rect(config["roi"], cw, ch)
            if min(rw, rh) < 3 or rw > nx1 - nx0 or rh > ny1 - ny0:
                raise ValueError("通知行尺寸超出通知区域或不足三个像素")
            if any(ox + image.shape[1] > rw or oy + image.shape[0] > rh for image in self.notification_config["images"]):
                raise ValueError("通知锚点超出通知行")
            fx0, fy0, fx1, fy1 = pixel_rect(config["fingerprint_roi"], rw, rh)
            if min(fx1 - fx0, fy1 - fy0) < 3:
                raise ValueError("通知内容框不足三个像素")
            self.notification_tracker = NotificationTracker(
                int(config.get("confirm_frames", 2)), float(config.get("release_seconds", 0.8)),
                float(config.get("similarity_threshold", 0.9)), int(config.get("max_rows", 4)))

    def reset(self) -> None:
        self.replay_until = -math.inf
        self.latches: dict[str, _Latch] = {}
        self.last_finish_evidence = -math.inf
        self.death_active = False
        self.alive_hits = 0
        self.last_alive_at: float | None = None
        self.recent_hud: dict[str, float] = {}
        self.last_at: float | None = None
        self.last_boxes = []
        if self.notification_tracker:
            self.notification_tracker.reset()

    def _unknown(self, reason: str, scores: dict[str, float] | None = None,
                 *, issue: str = "") -> Observation:
        # Keep fired latches through missing input; a transient black frame is
        # not evidence that the same death or finish notification disappeared.
        for latch in self.latches.values():
            latch.hits = latch.misses = 0
        self.alive_hits = 0
        self.last_alive_at = None
        self.recent_hud.clear()
        if self.notification_tracker:
            self.notification_tracker.reset()
        return Observation("unknown", scores=scores or {}, reason=reason, issue=issue)

    def game_image(self, frame: np.ndarray) -> np.ndarray:
        if frame is None or not isinstance(frame, np.ndarray) or frame.ndim not in (2, 3) or frame.size == 0:
            raise ValueError("没有有效画面")
        if frame.ndim == 3 and frame.shape[2] not in (3, 4):
            raise ValueError("画面颜色通道无效")
        if frame.dtype != np.uint8:
            raise ValueError("画面必须是 8 位图像")
        expected = self.reference_size[0] / self.reference_size[1]
        actual = frame.shape[1] / frame.shape[0]
        if abs(actual / expected - 1) > float(self.profile.get("aspect_tolerance", 0.03)):
            raise ValueError("源长宽比改变；检查留黑、裁切、缩放后重新校准")
        game = crop(frame, self.game_roi)
        if game.shape[1::-1] != self.canonical_size:
            game = cv2.resize(game, self.canonical_size, interpolation=cv2.INTER_AREA)
        return game

    def _evidence_score(self, area, evidence):
        return max(_score(area, template) for template in evidence["images"])

    def _rows(self, game: np.ndarray) -> tuple[list[NotificationRow], bool, float]:
        config = self.notification_config
        width, height = game.shape[1], game.shape[0]
        x0, y0, x1, y1 = pixel_rect(config["roi"], width, height)
        area = game[y0:y1, x0:x1]
        peaks: list[tuple[float, int, int, int, int]] = []
        best = 0.0
        for template in config["images"]:
            th, tw = template.shape
            if th > area.shape[0] or tw > area.shape[1]:
                return [], False, 0
            result = cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED)
            result = np.nan_to_num(result, nan=0)
            best = max(best, float(result.max()))
            # At most max_rows+1 peaks needed; excessive anchors are ambiguous.
            for _ in range(config.get("max_rows", 4) + 1):
                _, value, _, (px, py) = cv2.minMaxLoc(result)
                if value < config.get("threshold", 0.94):
                    break
                peaks.append((value, x0 + px, y0 + py, tw, th))
                result[max(0, py - th // 2):py + th // 2 + 1,
                       max(0, px - tw // 2):px + tw // 2 + 1] = -1
        selected = []
        for peak in sorted(peaks, reverse=True):
            _, px, py, tw, th = peak
            if any(abs(px - q[1]) < max(tw, q[3]) * 0.6 and
                   abs(py - q[2]) < max(th, q[4]) * 0.6 for q in selected):
                continue
            selected.append(peak)
        if len(selected) > config.get("max_rows", 4):
            return [], False, best
        rw, rh = round(config["row_size"][0] * width), round(config["row_size"][1] * height)
        ox, oy = round(config["anchor_offset"][0] * width), round(config["anchor_offset"][1] * height)
        rows = []
        for value, ax, ay, _, _ in sorted(selected, key=lambda p: p[2]):
            rx, ry = ax - ox, ay - oy
            if rx < x0 or ry < y0 or rx + rw > x1 or ry + rh > y1:
                return [], False, best
            signature = crop(game[ry:ry + rh, rx:rx + rw], config["fingerprint_roi"])
            if float(signature.std()) < 3:
                return [], False, best
            rows.append(NotificationRow(signature.copy(), ry / height, value))
            self.last_boxes.append(("kill-row", (rx, ry, rx + rw, ry + rh), value))
        return rows, True, best

    def process(self, frame: np.ndarray, observed_at: float) -> Observation:
        self.last_boxes = []
        if not math.isfinite(observed_at):
            return self._unknown("观测时间无效")
        if not self.rules:
            return self._unknown(self.error or "识别未校准")
        if self.last_at is not None:
            if observed_at <= self.last_at:
                self.reset()
                self.last_at = observed_at
                return self._unknown("输入时间重置；旧通知跟踪已失效")
            if observed_at - self.last_at > float(self.profile.get("max_frame_gap", 1.0)):
                self._unknown("采样中断，重建通知基线")
        self.last_at = observed_at
        try:
            picture = self.game_image(frame)
            if _has_replay_marker(picture):
                # The marker disappears during white flashes and the final victory animation.
                self.replay_until = observed_at + 20.
            if observed_at < self.replay_until:
                return self._unknown("游戏内回放机，暂停识别", issue="game_replay")
            game = _gray(picture)
        except (ValueError, cv2.error) as exc:
            return self._unknown(str(exc))
        # Frame format, aspect ratio and game crop must be valid before assigning
        # this label. A black image alone does not prove normal loading.
        if float(np.percentile(game, 99)) < 8:
            if not self.ready:
                return self._unknown(self.reason)
            return self._unknown("黑画面，暂时无法确认游戏状态", issue="black_frame")
        scores: dict[str, float] = {}
        present_by_kind: dict[str, list[dict]] = {}
        for rule in self.rules:
            accepted = True
            values = []
            for i, evidence in enumerate(rule["evidence"]):
                area = crop(game, evidence["roi"])
                value = self._evidence_score(area, evidence)
                key = f"{rule['name']}/{evidence.get('name', i)}"
                scores[key] = value
                values.append(value)
                accepted &= value >= evidence["threshold"]
                self.last_boxes.append((key, pixel_rect(evidence["roi"], game.shape[1], game.shape[0]), value))
            if accepted and rule.get("recent_alive_seconds") is not None:
                seen = (self.recent_hud.get(rule["name"]) if rule["preceding_alive_evidence"]
                        else self.last_alive_at)
                accepted = seen is not None and 0 <= observed_at - seen <= rule["recent_alive_seconds"]
            if accepted:
                present_by_kind.setdefault(rule["kind"], []).append({**rule, "confidence": min(values)})
        if not self.ready:
            return self._unknown("识别未校准：缺少 " + ", ".join(self.missing_kinds), scores)

        events = []
        opening = any(k in present_by_kind for k in ("match_start", "match_intro"))
        if opening or any(k in present_by_kind for k in ("match_end", "lobby", "results_personal", "results_team",
                                                          "results_skip", "results_exit")):
            self.last_alive_at = None
            self.recent_hud.clear()
            if "death" in present_by_kind:
                present_by_kind["death"] = [r for r in present_by_kind["death"] if not r.get("recent_alive_seconds")]
                if not present_by_kind["death"]:
                    del present_by_kind["death"]
        elif "player_alive" in present_by_kind and "death" not in present_by_kind:
            self.last_alive_at = observed_at
            for rule in self.rules:
                cues = rule["preceding_alive_evidence"]
                if cues and all(self._evidence_score(crop(game, e["roi"]), e) >= e["threshold"]
                                for e in cues):
                    self.recent_hud[rule["name"]] = observed_at
        if self.death_lifecycle_enabled:
            # A map, fade or intermittent missing text must never turn one death
            # into several. Re-arm only from positive live-player HUD evidence.
            alive = present_by_kind.get("player_alive", [])
            if opening:
                self.death_active = False
                self.alive_hits = 0
                self.latches.pop("death", None)
            elif alive and "death" not in present_by_kind:
                self.alive_hits += 1
                confirm = min(int(r.get("confirm_frames", 2)) for r in alive)
                if self.death_active and self.alive_hits >= confirm:
                    self.death_active = False
                    self.latches.pop("death", None)
            else:
                self.alive_hits = 0
        # The opening signal preempts contradictory match/death/kill evidence.
        # This is a safety priority, not a claim that these visual rules cannot overlap.
        priority = ["match_start", "match_intro", "match_end", "results_personal",
                    "results_team", "results_skip", "results_exit", "match_active", "lobby", "player_alive", "death"]
        for kind in priority:
            alternatives = [r for r in self.rules if r["kind"] == kind]
            if not alternatives:
                continue
            matches = present_by_kind.get(kind, [])
            latch = self.latches.setdefault(kind, _Latch())
            confirm = min(int(r.get("confirm_frames", 2)) for r in matches or alternatives)
            release = max(int(r.get("release_frames", 3)) for r in alternatives)
            # All non-opening evidence is suppressed for the entire visible
            # opening signal, including its initial confirmation frames.
            allowed = kind in {"match_start", "match_intro"} or not opening
            if kind == "player_alive" and "death" in present_by_kind:
                allowed = False
            if kind == "death" and self.death_lifecycle_enabled and self.death_active:
                allowed = False
            fired = latch.update(bool(matches) and allowed, confirm, release)
            if kind == "match_end" and matches and allowed:
                continuing = observed_at - self.last_finish_evidence <= self.FINISH_ANIMATION_GAP
                if fired or continuing:
                    self.last_finish_evidence = observed_at
                fired = fired and not continuing
            if fired:
                if kind in {"match_intro", "match_start"}:
                    self.last_finish_evidence = -math.inf
                best = max(matches, key=lambda r: r["confidence"])
                events.append(Detection(kind, observed_at, best["confidence"], reason=f"模板证据：{best['name']}"))
                if kind == "death" and self.death_lifecycle_enabled:
                    self.death_active = True
        notification_reason = ""
        if self.notification_tracker:
            visibility = self.notification_config.get("visibility_rules", [])
            visible_rules = {r["name"] for matches in present_by_kind.values() for r in matches}
            if any(k in present_by_kind for k in ("match_start", "match_intro", "match_end",
                                                  "results_personal", "results_team", "results_exit", "results_skip", "lobby")):
                self.notification_tracker.reset()
            elif visibility and not any(name in visible_rules for name in visibility):
                self.notification_tracker.suspend(observed_at)
                scores["kill_notifications_visible"] = 0.0
                notification_reason = "本人通知区域可见性未确认，保留旧通知身份"
            else:
                scores["kill_notifications_visible"] = 1.0
                rows, reliable, value = self._rows(game)
                scores["kill_notifications"] = value
                count, uncertain, reason = self.notification_tracker.update(rows, observed_at, reliable=reliable)
                if count:
                    events.append(Detection("kill", observed_at, min(r.confidence for r in rows), count, reason))
                elif uncertain:
                    events.append(Detection("kill", observed_at, max(value, 0), 0, reason, uncertain=True))
        confirmed = any(not e.uncertain for e in events)
        return Observation("confirmed" if confirmed else "valid", events, scores,
                           "; ".join(e.reason for e in events) if events else
                           notification_reason or "有效识别，无新事件")


BUILTIN_MODEL = Path(__file__).parent / "assets" / "battle-cues.npz"


def open_adapter(path):
    if path:
        path = Path(path)
        if path.parts[-2:] == ("calibration", "profile.json") and not path.exists():
            path = BUILTIN_MODEL
        elif path.name == "profile.json" and path.parent.name == "识别模板-e27757b616ad":
            # Migrate our previously seeded profile; keep edited/local calibrations.
            from hashlib import sha256
            if path.is_file() and sha256(path.read_bytes()).hexdigest() == "e27757b616adab112654629b5db0166b76d0daa908d7ae4ea98ee45392e1f858":
                path = BUILTIN_MODEL
    if path and Path(path).suffix.lower() == ".npz":
        from .learned_vision import LearnedAdapter

        return LearnedAdapter(path)
    return SplatoonAdapter(path)


def draw_debug(frame: np.ndarray, adapter: SplatoonAdapter, observation: Observation) -> np.ndarray:
    """Draw calibrated bounds/similarity; Chinese status belongs in the Qt UI."""
    output = frame.copy()
    if output.ndim == 2:
        output = cv2.cvtColor(output, cv2.COLOR_GRAY2BGR)
    if not adapter.profile or not hasattr(adapter, "canonical_size"):
        return output
    gx0, gy0, gx1, gy1 = pixel_rect(adapter.game_roi, output.shape[1], output.shape[0])
    cv2.rectangle(output, (gx0, gy0), (gx1 - 1, gy1 - 1), (255, 180, 0), 2)
    sx = (gx1 - gx0) / adapter.canonical_size[0]
    sy = (gy1 - gy0) / adapter.canonical_size[1]
    for name, (x0, y0, x1, y1), value in adapter.last_boxes:
        p = (gx0 + round(x0 * sx), gy0 + round(y0 * sy))
        q = (gx0 + round(x1 * sx), gy0 + round(y1 * sy))
        color = (0, 200, 0) if value >= 0.93 else (0, 170, 255)
        cv2.rectangle(output, p, q, color, 1)
        # ASCII identifiers and scores render consistently with OpenCV's bundled font.
        label = f"{name.encode('ascii', 'replace').decode()}: {value:.3f}"
        cv2.putText(output, label, (p[0], max(12, p[1] - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.4, color, 1)
    return output
