"""Export an explicit, bounded project-only diagnostic bundle."""
from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from heapq import merge
import json
import math
import os
from pathlib import Path
import platform
import re
import tempfile
import zipfile


LOG_LIMIT = 10 * 1024 * 1024
SECRET_WORDS = ("password", "authentication", "credential", "token", "streamkey", "stream_key", "secret")


# Paths can also occur inside an OBS or FFmpeg error. A free-form filename can
# contain spaces, quotes and punctuation, so redact the remainder of that line.
_PRIVATE_PATH = re.compile(
    r"(?i:file:/|(?<![a-z0-9])[a-z]:[\\/]|\\\\|(?<![:/\w])//[^/\s]+/|/(?:Users|home|Volumes)/)[^\r\n]*"
)


def _redact(value, known_secret: str | None = None):
    if isinstance(value, dict):
        return {key: "[已隐藏]" if any(word in key.lower() for word in SECRET_WORDS)
                else _redact(item, known_secret) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact(item, known_secret) for item in value]
    if isinstance(value, str):
        if known_secret:
            value = value.replace(known_secret, "[已隐藏]")
        return _PRIVATE_PATH.sub("[路径已隐藏]", value)
    return value


def _records(path):
    if not path.is_file() or path.is_symlink():
        return
    with path.open("rb") as stream:
        for line in stream:
            try:
                value = json.loads(line)
            except (UnicodeError, ValueError, RecursionError):
                continue
            if isinstance(value, dict):
                yield value


def _match_id(record):
    value = record.get("match_id")
    if not value and isinstance(record.get("clip"), dict):
        value = record["clip"].get("match_id")
    return value if isinstance(value, str) and value else None


def list_diagnostic_matches(cfg):
    """Index journals directly, also including event-only games; never scan or prune the vault."""
    directory = cfg.path(cfg.data_dir)
    dates = {}
    # Clips can survive a rotated event journal. Old entries may have only
    # monotonic timestamps, so fall back to first appearance within the journal.
    for name in ("clips.jsonl", "events.jsonl"):
        for record in _records(directory / name):
            key = _match_id(record)
            if not key or key.startswith("free-"):
                continue
            dates.setdefault(key, 0.)
            value = record.get("recorded_at")
            if isinstance(value, (int, float)) and math.isfinite(value) and 0 < value < 253402214400:
                dates[key] = min(dates[key] or value, value)
    ordered = sorted(reversed(dates), key=dates.get, reverse=True)
    return [(key, (datetime.fromtimestamp(dates[key]).strftime("%m月%d日 %H:%M") if dates[key] else "对局")
             + " · " + key[:8]) for key in ordered]


def _log_tail(path, limit, *, matches=None, include_general=True, known_secret=None):
    """Filter before bounding the output, so an older selected match is still available."""
    rows, general = deque(), deque()
    total = general_bytes = 0
    truncated = False
    secret = known_secret or os.environ.get("OBS_WEBSOCKET_PASSWORD")
    for index, item in enumerate(_records(path)):
        key = _match_id(item)
        if (key and matches is not None and key not in matches) or (not key and not include_general):
            continue
        row = (json.dumps(_redact(item, secret), ensure_ascii=False) + "\n").encode()
        if len(row) > limit:
            truncated = True
            continue
        if not key:
            # Keep setup and connection context bounded independently of the
            # match selection; later system chatter cannot displace an old game.
            general.append((index, row))
            general_bytes += len(row)
            while len(general) > 100 or general_bytes > limit:
                general_bytes -= len(general.popleft()[1])
                truncated = True
            continue
        rows.append((index, row))
        total += len(row)
        while total > limit:
            total -= len(rows.popleft()[1])
            truncated = True
    while total + general_bytes > limit and general:
        general_bytes -= len(general.popleft()[1])
        truncated = True
    return b"".join(row for _, row in merge(rows, general)).decode(), truncated


def export(cfg, path: str | Path, *, match_ids=None, include_general=True, known_secret=None) -> Path:
    """Archive config, recent project JSONL, and versions; never footage or OBS config.

    Existing destinations are preserved. A failed export cannot leave a partial
    zip at the requested filename.
    """
    choices = dict(list_diagnostic_matches(cfg))
    if match_ids is None:
        selected = list(choices)[:3]
    else:
        selected = list(dict.fromkeys(match_ids))
        if not selected or any(key not in choices for key in selected):
            raise ValueError("请选择仍有日志的对局")
    target = Path(path).expanduser().resolve()
    if target.exists():
        raise FileExistsError("目标文件已存在，请选择新的诊断文件名")
    target.parent.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema": 2, "match_ids": selected, "include_general": include_general, "created_utc": datetime.now(timezone.utc).isoformat(),
        "python": platform.python_version(), "system": platform.system(),
        "system_release": platform.release(), "architecture": platform.machine(),
        "versions": {}, "log_limit_bytes_each": LOG_LIMIT, "truncated_logs": [],
        "scope": "仅配置、项目事件/片段登记和软件版本；不含录像、截图、模板或OBS服务配置",
    }
    for package in ("splatreplay", "numpy", "opencv-python-headless", "websockets", "PySide6"):
        try:
            manifest["versions"][package] = version(package)
        except PackageNotFoundError:
            manifest["versions"][package] = "未安装"
    descriptor, temporary = tempfile.mkstemp(prefix=".splatreplay-diagnostics-", suffix=".zip", dir=target.parent)
    os.close(descriptor)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("config.json", json.dumps(_redact(cfg.to_dict(), known_secret or os.environ.get("OBS_WEBSOCKET_PASSWORD")), ensure_ascii=False, indent=2))
            directory = cfg.path(cfg.data_dir)
            for name in ("events.jsonl", "clips.jsonl"):
                content, truncated = _log_tail(directory / name, LOG_LIMIT, matches=set(selected),
                                               include_general=include_general, known_secret=known_secret)
                if content:
                    archive.writestr(name, content)
                if truncated:
                    manifest["truncated_logs"].append(name)
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        # Publish exclusively even if two exports chose the same filename.
        if os.name == "nt":
            os.rename(temporary, target)  # Exclusive on Windows, including FAT/exFAT.
        else:
            os.link(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return target
