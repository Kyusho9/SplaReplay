"""Release only this assistant's last playlist entry from the designated OBS player."""
from pathlib import Path
import json

from .match_history import _confirmed_missing


def release_replay_reference(client, cfg, *, repair_missing=False, only_missing=False):
    if not cfg.media_input or cfg.media_input == cfg.source_name:
        return False
    info = client.request("GetInputSettings", {"inputName": cfg.media_input})
    settings = info.get("inputSettings", {})
    path = settings.get("local_file")
    if (info.get("inputKind", "ffmpeg_source") != "ffmpeg_source" or not path
            or not isinstance(path, str) or settings.get("is_local_file") is False):
        return False
    marked = settings.get("splatreplay_loaded_path") == path
    if not marked or only_missing:
        # Pre-marker installations can be repaired only for a missing file
        # registered in this project's clip journal. Never clear a user's movie.
        candidate = Path(path)
        if not repair_missing or not candidate.is_absolute():
            return False
        if not _confirmed_missing(candidate):
            return False
    if not marked:
        journal = cfg.path(cfg.data_dir) / "clips.jsonl"
        if not journal.is_file() or journal.is_symlink():
            return False
        with journal.open(encoding="utf-8") as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("path") == path:
                    break
            else:
                return False
    if repair_missing:
        current = client.request("GetInputSettings", {"inputName": cfg.media_input}).get("inputSettings", {})
        if current.get("local_file") != path:
            return False
    client.request("SetInputSettings", {"inputName": cfg.media_input, "overlay": True,
                   "inputSettings": {"local_file": "", "splatreplay_loaded_path": ""}})
    return True
