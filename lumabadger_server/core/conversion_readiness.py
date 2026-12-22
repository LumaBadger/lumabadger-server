"""Readiness probing for offline conversion jobs.

The public capability list is recomputed from this probe on every
`GET /api/v1/server/info` request, so a server that loses ffmpeg, ffprobe, or
free disk space stops advertising the conversion capabilities.
"""

from dataclasses import dataclass
from pathlib import Path

from lumabadger_server.media.binaries import executable_available
from lumabadger_server.storage.disk import disk_space_available


@dataclass(frozen=True)
class ConversionReadiness:
    """Whether offline conversions can run on this machine right now."""

    ffmpeg_available: bool
    ffprobe_available: bool
    disk_available: bool

    @property
    def ready(self) -> bool:
        """Return whether a conversion job could start right now."""
        return self.ffmpeg_available and self.ffprobe_available and self.disk_available


def probe_conversion_readiness(
    *,
    ffmpeg_executable: str,
    ffprobe_executable: str,
    cache_directory: Path,
    disk_buffer_percent: int,
) -> ConversionReadiness:
    """Probe ffmpeg, ffprobe, and free disk space for offline conversions."""
    return ConversionReadiness(
        ffmpeg_available=executable_available(ffmpeg_executable),
        ffprobe_available=executable_available(ffprobe_executable),
        disk_available=disk_space_available(cache_directory, disk_buffer_percent),
    )
