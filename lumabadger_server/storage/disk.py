"""Shared disk-space checks for cache and transcode directories."""

import shutil
from pathlib import Path


def disk_space_available(directory: Path, buffer_percent: int) -> bool:
    """Return whether the volume has more than the configured free-space buffer."""
    try:
        usage = shutil.disk_usage(directory)
    except OSError:
        parent = directory
        while not parent.exists() and parent != parent.parent:
            parent = parent.parent
        try:
            usage = shutil.disk_usage(parent)
        except OSError:
            return False
    threshold = int(usage.total * buffer_percent / 100)
    return usage.free > threshold
