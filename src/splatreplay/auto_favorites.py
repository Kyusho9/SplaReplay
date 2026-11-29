"""Apply favorite rules to newly completed library videos on the serial archive worker."""
from collections import defaultdict

from .replay_library import load_library
from .storage import ArchiveStore, StorageError, read_archive_index, set_favorite


def save_match_favorites(cfg, journal, match_id, candidates, *, previous_pending=()):
    """Use the same final cuts, deduplication and confirmed kill counts as the vault."""
    groups = load_library(journal.directory, cfg.multikill_window, only_match=match_id)
    obsolete = set(previous_pending)
    errors = []
    for group in groups:
        for entry in group.clips:
            clip = entry.clip
            if (not entry.available or clip.kind not in {"manual", "death", "multikill", "kill"}
                    or clip.superseded_by or clip.selection_parent_id
                    or (clip.candidate_id not in candidates and candidates.isdisjoint(entry.manual_capture_ids))):
                continue
            manual = cfg.auto_favorite_manual and entry.manual
            kill_count = entry.event_summary.get("kill_count", 0)
            if not isinstance(kill_count, int) or isinstance(kill_count, bool):
                kill_count = 0
            kills = cfg.auto_favorite_multikill and kill_count >= cfg.auto_favorite_min_kills
            if not (manual or kills):
                continue
            obsolete.discard(clip.id)
            try:
                result = set_favorite(journal.directory, entry, cfg.favorite_directory, automatic=True)
                if result["favorite"] and not entry.favorite:
                    journal.event("auto_favorite_saved", match_id=match_id, clip_id=clip.id,
                                  manual=manual, kill_count=kill_count)
            except (OSError, ValueError, StorageError) as exc:
                journal.event("auto_favorite_failed", match_id=match_id, clip_id=clip.id, reason=str(exc))
                errors.append(str(exc))
    if obsolete:
        # After a restart an old buffer may have been superseded or the user
        # may have disabled the rule. Its retention hold can now be released.
        ArchiveStore(journal.directory).release_auto_favorite_holds(obsolete)
    return "自动收藏未完成，可检查收藏文件夹后重试：" + errors[0] if errors else ""


def retry_pending_favorites(cfg, journal):
    """Retry recorded copy failures only; opening an older vault never enrolls its contents."""
    pending = defaultdict(dict)
    for key, row in read_archive_index(journal.directory)["owned"].items():
        if row.get("auto_favorite_pending") and not row.get("deleted"):
            clip = row["clip"]
            pending[clip["match_id"]][key] = clip["candidate_id"]
    messages = []
    for match_id, entries in pending.items():
        message = save_match_favorites(cfg, journal, match_id, set(entries.values()), previous_pending=entries)
        if message:
            messages.append(message)
    return next(iter(messages), "")
