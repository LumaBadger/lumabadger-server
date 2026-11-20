"""Helpers for pruning expired on-disk caches."""

import logging
import shutil
import time
from pathlib import Path

logger = logging.getLogger(__name__)
SECONDS_PER_DAY = 86_400


def purge_old_cache_files(root: str | Path, retention_days: int) -> int:
    """Delete cache files older than the retention window.

    Returns the number of files removed. A retention of zero disables pruning.
    """
    if retention_days <= 0:
        return 0

    cache_root = Path(root).expanduser()
    try:
        if not cache_root.is_dir():
            return 0
    except OSError:
        return 0

    cutoff = time.time() - retention_days * SECONDS_PER_DAY
    removed = 0
    for candidate in cache_root.rglob("*"):
        try:
            if not candidate.is_file():
                continue
            if candidate.stat().st_mtime >= cutoff:
                continue
            candidate.unlink(missing_ok=True)
            removed += 1
        except OSError:
            continue

    for directory in sorted(cache_root.rglob("*"), reverse=True):
        if not directory.is_dir():
            continue
        try:
            if not any(directory.iterdir()):
                shutil.rmtree(directory, ignore_errors=True)
        except OSError:
            continue

    if removed:
        logger.info("Removed %d expired cache files from %s", removed, cache_root)
    return removed
