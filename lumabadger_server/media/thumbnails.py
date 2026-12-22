"""On-demand thumbnail extraction and filesystem caching."""

import asyncio
import hashlib
import logging
import math
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

from lumabadger_server import runtime
from lumabadger_server.redaction import redact_path

logger = logging.getLogger(__name__)
STDERR_TAIL_LENGTH = 2_000
THUMBNAIL_TIMEOUT_SECONDS = 60.0
THUMBNAIL_CONCURRENCY = 4

_THUMBNAIL_SEMAPHORE = asyncio.Semaphore(THUMBNAIL_CONCURRENCY)


class ThumbnailError(Exception):
    """Raised when a thumbnail cannot be generated or cached."""


class ThumbnailFfmpegUnavailableError(ThumbnailError):
    """Raised when the FFmpeg executable is unavailable."""


def default_thumbnail_cache_path() -> Path:
    """Return the standard macOS thumbnail cache directory."""
    return runtime.thumbnail_cache_directory()


def _has_content(path: Path) -> bool:
    try:
        return path.stat().st_size > 0
    except OSError:
        return False


async def _stop_process(process: asyncio.subprocess.Process) -> None:
    try:
        process.kill()
    except ProcessLookupError:
        pass
    await process.wait()


async def _communicate(process: asyncio.subprocess.Process) -> bytes:
    try:
        _, stderr = await asyncio.wait_for(
            process.communicate(),
            timeout=THUMBNAIL_TIMEOUT_SECONDS,
        )
    except TimeoutError as exc:
        await _stop_process(process)
        raise ThumbnailError("Thumbnail generation timed out") from exc
    return stderr


async def _write_generic_audio_thumbnail(
    ffmpeg_executable: str,
    output_path: Path,
    *,
    max_dimension: int,
) -> None:
    """Render a neutral placeholder image for audio without embedded artwork."""
    source = f"color=c=0x2E3440:s={max_dimension}x{max_dimension}"
    async with _THUMBNAIL_SEMAPHORE:
        try:
            process = await asyncio.create_subprocess_exec(
                ffmpeg_executable,
                "-nostdin",
                "-y",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                source,
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(output_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise ThumbnailFfmpegUnavailableError(
                "ffmpeg executable was not found"
            ) from exc

        stderr = await _communicate(process)
    if process.returncode != 0:
        stderr_tail = stderr.decode("utf-8", errors="replace")[-STDERR_TAIL_LENGTH:]
        logger.error(
            "ffmpeg generic audio thumbnail failed with exit code %s: %s",
            process.returncode,
            stderr_tail,
        )
        raise ThumbnailError("Could not create a generic audio thumbnail")


async def get_or_create_thumbnail(
    media_id: str,
    media_path: str | Path,
    duration_seconds: float | None = None,
    *,
    cache_directory: str | Path | None = None,
    max_dimension: int = 480,
    audio: bool = False,
    ffmpeg_executable: str = "ffmpeg",
    duration_provider: Callable[[], Awaitable[float | None]] | None = None,
) -> Path:
    """Return a cached thumbnail, extracting a frame or audio artwork as JPEG."""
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
    kind_token = "audio" if audio else "frame"
    cache_digest = hashlib.sha256(
        (
            f"{media_id}\0{source_stat.st_size}\0{source_stat.st_mtime_ns}\0"
            f"{kind_token}\0{max_dimension}"
        ).encode()
    ).hexdigest()
    cached_path = cache_root / cache_digest[:2] / f"{cache_digest[2:]}.jpg"

    try:
        if cached_path.stat().st_size > 0:
            logger.debug("Thumbnail cache hit for %s", media_id)
            return cached_path
    except FileNotFoundError:
        pass

    if not audio and duration_seconds is None and duration_provider is not None:
        duration_seconds = await duration_provider()
        if duration_seconds is not None and (
            not math.isfinite(duration_seconds) or duration_seconds < 0
        ):
            duration_seconds = None

    try:
        cached_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            prefix=".lumabadger-",
            suffix=".jpg",
            dir=cached_path.parent,
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
    except OSError as exc:
        raise ThumbnailError("Could not prepare thumbnail cache") from exc

    try:
        filter_expression = (
            f"scale=w='min({max_dimension},iw)':"
            f"h='min({max_dimension},ih)':force_original_aspect_ratio=decrease"
        )
        seek_attempts: list[float | None] = [None]
        if not audio:
            seek_seconds = (duration_seconds or 0.0) * 0.1
            seek_attempts = [seek_seconds]
            if seek_seconds > 0:
                seek_attempts.append(None)
        process: asyncio.subprocess.Process | None = None
        stderr = b""
        for attempt_index, seek_seconds in enumerate(seek_attempts):
            video_map = "0:v:0" if audio else "0:V:0"
            arguments: list[str] = ["-nostdin", "-y", "-v", "error"]
            if seek_seconds is not None:
                arguments.extend(["-ss", f"{seek_seconds:.3f}"])
            arguments.extend(
                [
                    "-i",
                    str(source_path),
                    "-map",
                    video_map,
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
                ]
            )
            temporary_path.unlink(missing_ok=True)
            async with _THUMBNAIL_SEMAPHORE:
                try:
                    process = await asyncio.create_subprocess_exec(
                        ffmpeg_executable,
                        *arguments,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                except FileNotFoundError as exc:
                    raise ThumbnailFfmpegUnavailableError(
                        "ffmpeg executable was not found"
                    ) from exc

                stderr = await _communicate(process)
            if (
                process.returncode == 0 and _has_content(temporary_path)
            ) or attempt_index == len(seek_attempts) - 1:
                break
            logger.info(
                "Seek-based thumbnail extraction for %s produced no frame; "
                "retrying from the first frame",
                media_id,
            )
        if process is None:
            raise ThumbnailError("Could not extract a thumbnail")
        artwork_missing = process.returncode != 0 or not _has_content(temporary_path)
        if audio and artwork_missing:
            logger.info(
                "No embedded audio artwork for %s; using a generic thumbnail",
                media_id,
            )
            await _write_generic_audio_thumbnail(
                ffmpeg_executable,
                temporary_path,
                max_dimension=max_dimension,
            )
        elif process.returncode != 0:
            stderr_tail = redact_path(
                stderr.decode("utf-8", errors="replace"), source_path
            )[-STDERR_TAIL_LENGTH:]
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
        logger.debug(
            "Created %s thumbnail for %s (max_dimension=%d)",
            "audio" if audio else "frame",
            media_id,
            max_dimension,
        )
        return cached_path
    finally:
        temporary_path.unlink(missing_ok=True)
