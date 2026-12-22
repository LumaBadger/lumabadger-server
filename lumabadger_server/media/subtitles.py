"""On-demand subtitle extraction and WebVTT caching."""

import asyncio
import hashlib
import logging
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from lumabadger_server import runtime
from lumabadger_server.redaction import redact_path

logger = logging.getLogger(__name__)
STDERR_TAIL_LENGTH = 2_000
SIDECAR_SUBTITLE_EXTENSIONS = (".srt", ".vtt", ".ass", ".ssa", ".sub")
_COPYABLE_SIDECAR_EXTENSIONS = frozenset({".vtt"})


@dataclass(frozen=True)
class SidecarSubtitle:
    """A subtitle file stored next to its media file."""

    index: int
    path: Path
    language: str | None
    label: str
    codec: str


def discover_sidecar_subtitles(media_path: str | Path) -> list[SidecarSubtitle]:
    """Find subtitle files alongside one media file in deterministic order."""
    source_path = Path(media_path)
    try:
        candidates = sorted(
            (
                candidate
                for candidate in source_path.parent.iterdir()
                if candidate.is_file()
                and candidate.suffix.casefold() in SIDECAR_SUBTITLE_EXTENSIONS
                and candidate.stem.startswith(source_path.stem)
                and candidate != source_path
            ),
            key=lambda candidate: candidate.name.casefold(),
        )
    except OSError:
        return []

    logger.debug("Found %d sidecar subtitle(s)", len(candidates))
    sidecars: list[SidecarSubtitle] = []
    for index, candidate in enumerate(candidates):
        suffix = candidate.stem[len(source_path.stem) :]
        language = _sidecar_language(suffix)
        sidecars.append(
            SidecarSubtitle(
                index=index,
                path=candidate,
                language=language,
                label=candidate.stem,
                codec=candidate.suffix.casefold().lstrip("."),
            )
        )
    return sidecars


def _sidecar_language(suffix: str) -> str | None:
    for token in reversed(suffix.split(".")):
        candidate = token.strip()
        if not candidate:
            continue
        normalized = candidate.casefold()
        if normalized in {"forced", "sdh", "cc", "default"}:
            continue
        if 2 <= len(normalized) <= 3 and normalized.isalpha():
            return normalized
        if normalized.isalpha() and len(normalized) <= 12:
            return normalized
    return None


async def convert_sidecar_subtitle_to_webvtt(
    media_id: str,
    sidecar_path: str | Path,
    index: int,
    *,
    cache_directory: str | Path | None = None,
    ffmpeg_executable: str = "ffmpeg",
) -> Path:
    """Convert one sidecar subtitle file to cached WebVTT."""
    if index < 0:
        raise ValueError("index cannot be negative")
    source_path = Path(sidecar_path)
    try:
        source_stat = source_path.stat()
    except OSError as exc:
        raise SubtitleError("Subtitle file is unavailable") from exc
    if not source_path.is_file():
        raise SubtitleError("Subtitle file is unavailable")

    cache_root = (
        default_subtitle_cache_path()
        if cache_directory is None
        else Path(cache_directory).expanduser()
    )
    cache_digest = hashlib.sha256(
        f"{media_id}\0sidecar\0{index}\0{source_stat.st_size}\0"
        f"{source_stat.st_mtime_ns}".encode()
    ).hexdigest()
    cached_path = cache_root / cache_digest[:2] / f"{cache_digest[2:]}.vtt"

    try:
        if cached_path.read_bytes().startswith(b"WEBVTT"):
            logger.debug("Sidecar subtitle cache hit for %s", media_id)
            return cached_path
    except FileNotFoundError:
        pass

    try:
        cached_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SubtitleError("Could not prepare subtitle cache") from exc

    if source_path.suffix.casefold() in _COPYABLE_SIDECAR_EXTENSIONS:
        try:
            shutil.copyfile(source_path, cached_path)
        except OSError as exc:
            raise SubtitleError("Could not store subtitle in cache") from exc
        return cached_path

    try:
        with tempfile.NamedTemporaryFile(
            prefix=".lumabadger-",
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
            stderr_tail = redact_path(
                stderr.decode("utf-8", errors="replace"), source_path
            )[-STDERR_TAIL_LENGTH:]
            logger.error(
                "Sidecar subtitle conversion failed with exit code %s: %s",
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


class SubtitleError(Exception):
    """Raised when a subtitle cannot be extracted or cached."""


class SubtitleFfmpegUnavailableError(SubtitleError):
    """Raised when the FFmpeg executable is unavailable."""


def default_subtitle_cache_path() -> Path:
    """Return the standard macOS subtitle cache directory."""
    return runtime.subtitle_cache_directory()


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
            logger.debug(
                "Embedded subtitle cache hit for %s (stream=%d)",
                media_id,
                stream_index,
            )
            return cached_path
    except FileNotFoundError:
        pass

    try:
        cached_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            prefix=".lumabadger-",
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
            stderr_tail = redact_path(
                stderr.decode("utf-8", errors="replace"), source_path
            )[-STDERR_TAIL_LENGTH:]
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
