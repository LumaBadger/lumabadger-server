"""On-demand subtitle extraction and WebVTT caching."""

import asyncio
import hashlib
import logging
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)
STDERR_TAIL_LENGTH = 2_000


class SubtitleError(Exception):
    """Raised when a subtitle cannot be extracted or cached."""


class SubtitleFfmpegUnavailableError(SubtitleError):
    """Raised when the FFmpeg executable is unavailable."""


def default_subtitle_cache_path() -> Path:
    """Return the standard macOS subtitle cache directory."""
    return Path.home() / "Library/Application Support/OpenVideo/cache/subtitles"


async def convert_subtitle_to_webvtt(
    media_id: str,
    media_path: str | Path,
    stream_index: int,
    *,
    cache_directory: str | Path | None = None,
    ffmpeg_executable: str = "ffmpeg",
) -> Path:
    """Extract one ffprobe-indexed subtitle stream and cache it as WebVTT."""
    if stream_index < 0:
        raise ValueError("stream_index cannot be negative")

    source_path = Path(media_path)
    try:
        source_stat = source_path.stat()
    except OSError as exc:
        raise SubtitleError("Media file is unavailable") from exc
    if not source_path.is_file():
        raise SubtitleError("Media file is unavailable")

    cache_root = (
        default_subtitle_cache_path()
        if cache_directory is None
        else Path(cache_directory).expanduser()
    )
    cache_digest = hashlib.sha256(
        f"{media_id}\0{stream_index}\0{source_stat.st_size}\0"
        f"{source_stat.st_mtime_ns}".encode()
    ).hexdigest()
    cached_path = cache_root / cache_digest[:2] / f"{cache_digest[2:]}.vtt"

    try:
        if cached_path.read_bytes().startswith(b"WEBVTT"):
            return cached_path
    except FileNotFoundError:
        pass

    try:
        cached_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            prefix=".openvideo-",
            suffix=".vtt",
            dir=cached_path.parent,
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
    except OSError as exc:
        raise SubtitleError("Could not prepare subtitle cache") from exc

    try:
        try:
            process = await asyncio.create_subprocess_exec(
                ffmpeg_executable,
                "-nostdin",
                "-y",
                "-v",
                "error",
                "-i",
                str(source_path),
                "-map",
                f"0:{stream_index}",
                "-c:s",
                "webvtt",
                "-f",
                "webvtt",
                str(temporary_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise SubtitleFfmpegUnavailableError(
                "ffmpeg executable was not found"
            ) from exc

        _, stderr = await process.communicate()
        if process.returncode != 0:
            stderr_tail = stderr.decode("utf-8", errors="replace")[-STDERR_TAIL_LENGTH:]
            logger.error(
                "Subtitle conversion failed with exit code %s: %s",
                process.returncode,
                stderr_tail,
            )
            raise SubtitleError("Could not convert subtitle to WebVTT")

        try:
            if not temporary_path.read_bytes().startswith(b"WEBVTT"):
                raise SubtitleError("FFmpeg did not produce valid WebVTT")
            temporary_path.replace(cached_path)
        except FileNotFoundError as exc:
            raise SubtitleError("FFmpeg did not produce valid WebVTT") from exc
        except OSError as exc:
            raise SubtitleError("Could not store subtitle in cache") from exc
        return cached_path
    finally:
        temporary_path.unlink(missing_ok=True)
