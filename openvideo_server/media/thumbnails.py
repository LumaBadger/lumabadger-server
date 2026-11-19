"""On-demand thumbnail extraction and filesystem caching."""

import asyncio
import hashlib
import logging
import math
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)
STDERR_TAIL_LENGTH = 2_000


class ThumbnailError(Exception):
    """Raised when a thumbnail cannot be generated or cached."""


class ThumbnailFfmpegUnavailableError(ThumbnailError):
    """Raised when the FFmpeg executable is unavailable."""


def default_thumbnail_cache_path() -> Path:
    """Return the standard macOS thumbnail cache directory."""
    return Path.home() / "Library/Application Support/OpenVideo/cache/thumbnails"


async def get_or_create_thumbnail(
    media_id: str,
    media_path: str | Path,
    duration_seconds: float | None = None,
    *,
    cache_directory: str | Path | None = None,
    max_dimension: int = 480,
    ffmpeg_executable: str = "ffmpeg",
) -> Path:
    """Return a cached thumbnail or extract a frame and cache it as JPEG."""
    if max_dimension < 1:
        raise ValueError("max_dimension must be positive")
    if duration_seconds is not None and (
        not math.isfinite(duration_seconds) or duration_seconds < 0
    ):
        raise ValueError("duration_seconds must be finite and non-negative")

    source_path = Path(media_path)
    try:
        source_stat = source_path.stat()
    except OSError as exc:
        raise ThumbnailError("Media file is unavailable") from exc
    if not source_path.is_file():
        raise ThumbnailError("Media file is unavailable")

    cache_root = (
        default_thumbnail_cache_path()
        if cache_directory is None
        else Path(cache_directory).expanduser()
    )
    cache_digest = hashlib.sha256(
        f"{media_id}\0{source_stat.st_size}\0{source_stat.st_mtime_ns}".encode()
    ).hexdigest()
    cached_path = cache_root / cache_digest[:2] / f"{cache_digest[2:]}.jpg"

    try:
        if cached_path.stat().st_size > 0:
            return cached_path
    except FileNotFoundError:
        pass

    try:
        cached_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            prefix=".openvideo-",
            suffix=".jpg",
            dir=cached_path.parent,
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
    except OSError as exc:
        raise ThumbnailError("Could not prepare thumbnail cache") from exc

    try:
        seek_seconds = (duration_seconds or 0.0) * 0.1
        filter_expression = (
            f"scale=w='min({max_dimension},iw)':"
            f"h='min({max_dimension},ih)':force_original_aspect_ratio=decrease"
        )
        try:
            process = await asyncio.create_subprocess_exec(
                ffmpeg_executable,
                "-nostdin",
                "-y",
                "-v",
                "error",
                "-ss",
                f"{seek_seconds:.3f}",
                "-i",
                str(source_path),
                "-map",
                "0:v:0",
                "-an",
                "-sn",
                "-dn",
                "-frames:v",
                "1",
                "-vf",
                filter_expression,
                "-q:v",
                "2",
                str(temporary_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise ThumbnailFfmpegUnavailableError(
                "ffmpeg executable was not found"
            ) from exc

        _, stderr = await process.communicate()
        if process.returncode != 0:
            stderr_tail = stderr.decode("utf-8", errors="replace")[-STDERR_TAIL_LENGTH:]
            logger.error(
                "ffmpeg thumbnail extraction failed with exit code %s: %s",
                process.returncode,
                stderr_tail,
            )
            raise ThumbnailError("Could not extract a thumbnail")

        try:
            if temporary_path.stat().st_size == 0:
                raise ThumbnailError("ffmpeg did not produce a thumbnail")
            temporary_path.replace(cached_path)
        except FileNotFoundError as exc:
            raise ThumbnailError("ffmpeg did not produce a thumbnail") from exc
        except OSError as exc:
            raise ThumbnailError("Could not store thumbnail in cache") from exc
        return cached_path
    finally:
        temporary_path.unlink(missing_ok=True)
