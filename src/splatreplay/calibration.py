"""Small, explicit calibration API shared by CLI and the Qt ROI editor."""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from pathlib import Path

import cv2
import numpy as np

from .vision import KINDS, crop, normalized_rect, pixel_rect


def _atomic_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _frame(frame: np.ndarray) -> np.ndarray:
    if not isinstance(frame, np.ndarray) or frame.ndim not in (2, 3) or frame.size == 0:
        raise ValueError("请先载入真实游戏截图")
    if frame.dtype != np.uint8:
        raise ValueError("校准截图必须是 8 位图像")
    if min(frame.shape[:2]) < 16:
        raise ValueError("校准截图过小")
    return frame


def create_calibration(path: Path | str, frame: np.ndarray,
                       game_roi=(0, 0, 1, 1)) -> dict:
    """Create a new profile. Existing profiles are preserved, never overwritten.

    The user explicitly marks the game rectangle including any intentional HUD;
    black borders outside it are excluded. Changing this rectangle later requires
    a new profile so templates from different geometries are not silently mixed.
    """
    path = Path(path)
    if path.exists():
        raise ValueError("校准文件已存在；继续添加模板，或选择新文件重新标定游戏范围")
    _frame(frame)
    normalized_rect(game_roi)
    game = crop(frame, game_roi)
    if min(game.shape[:2]) < 16:
        raise ValueError("游戏范围过小")
    profile = {
        "schema_version": 1, "game": "splatoon3", "locale": "zh-CN",
        "reference_size": [frame.shape[1], frame.shape[0]],
        "game_roi": list(game_roi), "aspect_tolerance": 0.03,
        "max_frame_gap": 1.0, "rules": [],
        "validation": "用户采样模板；尚未通过代表性对局准确率验证",
    }
    _atomic_json(path, profile)
    return profile


def load_calibration(path: Path | str) -> dict:
    path = Path(path)
    if path.stat().st_size > 2_000_000:
        raise ValueError("校准文件过大")
    profile = json.loads(path.read_text(encoding="utf-8"))
    if profile.get("schema_version") != 1 or profile.get("locale") != "zh-CN":
        raise ValueError("校准格式或游戏语言不符")
    return profile


def _canonical_game(profile: dict, frame: np.ndarray) -> np.ndarray:
    _frame(frame)
    rw, rh = profile["reference_size"]
    if abs((frame.shape[1] / frame.shape[0]) / (rw / rh) - 1) > profile.get("aspect_tolerance", 0.03):
        raise ValueError("截图长宽比改变，不能混用不同留黑、裁切或缩放的模板")
    game = crop(frame, profile["game_roi"])
    x0, y0, x1, y1 = pixel_rect(profile["game_roi"], rw, rh)
    if game.shape[1::-1] != (x1 - x0, y1 - y0):
        game = cv2.resize(game, (x1 - x0, y1 - y0), interpolation=cv2.INTER_AREA)
    return game


def _save_template(path: Path, image: np.ndarray, prefix: str) -> str:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    if min(gray.shape[:2]) < 3 or float(gray.std()) < 4:
        raise ValueError("模板过小或接近纯色；请框选清晰且可区分的图案/提示")
    directory = path.parent / f"{path.stem}_templates"
    directory.mkdir(parents=True, exist_ok=True)
    filename = f"{prefix}-{uuid.uuid4().hex}.png"
    target = directory / filename
    # PNG encoding is deterministic lossless image storage, not a model download.
    success, encoded = cv2.imencode(".png", image)
    if not success:
        raise ValueError("无法编码校准模板")
    with target.open("xb") as handle:
        handle.write(encoded.tobytes())
    return str(target.relative_to(path.parent))


def add_template(path: Path | str, frame: np.ndarray, kind: str, roi,
                 *, name: str | None = None, threshold: float = 0.93,
                 confirm_frames: int | None = None, release_frames: int = 3,
                 evidence_group: str = "primary") -> dict:
    """Add real evidence. Different groups within a rule are AND; variants OR.

    Different rule names for the same kind are alternative visual situations.
    Example: a normal death rule can require two independent regions, while a
    separate user-observed fall-death rule has its own evidence. We provide no
    invented Chinese game text or preset HUD coordinates.
    """
    if kind not in KINDS - {"kill"}:
        raise ValueError("事件类型无效；本人击倒请校准通知行跟踪")
    if not 0.5 <= threshold <= 1:
        raise ValueError("模板阈值必须在 0.5～1")
    confirm_frames = confirm_frames if confirm_frames is not None else (1 if kind == "match_start" else 2)
    if not 1 <= confirm_frames <= 30 or not 1 <= release_frames <= 60:
        raise ValueError("确认/释放帧数无效")
    path = Path(path)
    profile = load_calibration(path)
    roi = normalized_rect(roi)
    game = _canonical_game(profile, frame)
    name = name or kind
    if not name or len(name) > 120 or not evidence_group or len(evidence_group) > 120:
        raise ValueError("规则名和证据组不能为空或过长")
    rules = profile.setdefault("rules", [])
    existing = [r for r in rules if r["name"] == name]
    if existing and existing[0]["kind"] != kind:
        raise ValueError("同一规则名不能对应不同事件类型")
    rule = existing[0] if existing else {
        "name": name, "kind": kind, "confirm_frames": confirm_frames,
        "release_frames": release_frames, "evidence": []}
    groups = [e for e in rule["evidence"] if e["name"] == evidence_group]
    if groups and tuple(groups[0]["roi"]) != roi:
        raise ValueError("同一证据组的变体须使用相同识别区域；需要独立区域时请使用新证据组")
    filename = _save_template(path, crop(game, roi), kind)
    if groups:
        groups[0]["templates"].append(filename)
        groups[0]["threshold"] = threshold
    else:
        rule["evidence"].append({"name": evidence_group, "roi": list(roi),
                                 "threshold": threshold, "templates": [filename]})
    rule["confirm_frames"] = confirm_frames
    rule["release_frames"] = release_frames
    if not existing:
        rules.append(rule)
    _atomic_json(path, profile)
    return profile


def configure_notifications(path: Path | str, frame: np.ndarray, notification_roi,
                            anchor_roi, row_roi, fingerprint_roi, *, threshold: float = 0.94,
                            confirm_frames: int = 2, release_seconds: float = 0.8,
                            similarity_threshold: float = 0.90, max_rows: int = 4,
                            visibility_rules: list[str] | None = None) -> dict:
    """Calibrate personal notification rows from one real representative frame.

    notification_roi/anchor_roi/row_roi are relative to the game. fingerprint_roi
    is relative to the example row, usually the varying name/content excluding
    the stable anchor. The anchor must be specific to the player's notification,
    never team HUD icons or a team-wipe banner.
    visibility_rules names positive personal-HUD rules; when they are obscured,
    row identities are held instead of expiring as if the notification vanished.
    """
    path = Path(path)
    profile = load_calibration(path)
    if visibility_rules is None:
        visibility_rules = profile.get("kill_notifications", {}).get("visibility_rules", [])
    names = {rule["name"] for rule in profile.get("rules", [])}
    if any(name not in names for name in visibility_rules):
        raise ValueError("通知可见性规则必须引用已有校准规则")
    game = _canonical_game(profile, frame)
    notification_roi, anchor_roi, row_roi, fingerprint_roi = map(
        normalized_rect, (notification_roi, anchor_roi, row_roi, fingerprint_roi))
    nx, ny, nw, nh = notification_roi
    ax, ay, aw, ah = anchor_roi
    rx, ry, rw, rh = row_roi
    if not (nx <= rx and ny <= ry and rx + rw <= nx + nw + 1e-6 and ry + rh <= ny + nh + 1e-6):
        raise ValueError("示例通知行须完全位于通知总区域内")
    if not (rx <= ax and ry <= ay and ax + aw <= rx + rw + 1e-6 and ay + ah <= ry + rh + 1e-6):
        raise ValueError("稳定锚点须完全位于示例通知行内")
    if not 0.5 <= threshold <= 1 or not 0.5 <= similarity_threshold <= 1:
        raise ValueError("通知阈值必须在 0.5～1")
    if not 1 <= confirm_frames <= 30 or not 0.05 <= release_seconds <= 10 or not 1 <= max_rows <= 16:
        raise ValueError("通知跟踪参数无效")
    signature = crop(crop(game, row_roi), fingerprint_roi)
    if min(signature.shape[:2]) < 3 or float(signature.std()) < 4:
        raise ValueError("通知内容框缺少可区分纹理")
    filename = _save_template(path, crop(game, anchor_roi), "personal-notification-anchor")
    profile["kill_notifications"] = {
        "roi": list(notification_roi), "anchor_templates": [filename],
        "row_size": [rw, rh], "anchor_offset": [ax - rx, ay - ry],
        "fingerprint_roi": list(fingerprint_roi), "threshold": threshold,
        "confirm_frames": confirm_frames, "release_seconds": release_seconds,
        "similarity_threshold": similarity_threshold, "max_rows": max_rows,
        "visibility_rules": list(visibility_rules),
        "provenance": "用户从本人新增击倒通知中框选；需用持续、滚动、同时新增和再现样本验证",
    }
    _atomic_json(path, profile)
    return profile


def configure_death_lifecycle(path: Path | str, *, enabled: bool = True) -> dict:
    """Merge early and respawn evidence until positively observed alive again."""
    path = Path(path)
    profile = load_calibration(path)
    if enabled and not any(r["kind"] == "player_alive" for r in profile.get("rules", [])):
        raise ValueError("合并死亡证据前请先校准本人存活提示")
    profile["death_lifecycle"] = {"enabled": enabled, "rearm_kind": "player_alive"}
    _atomic_json(path, profile)
    return profile
