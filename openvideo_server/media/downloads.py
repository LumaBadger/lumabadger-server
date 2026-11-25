"""Offline download preparation for paired clients."""

import asyncio
import hashlib
import logging
import tempfile
from pathlib import Path

from openvideo_server import runtime
from openvideo_server.media.probe import MediaProbeResult, ProbeError, probe_media

logger = logging.getLogger(__name__)
STDERR_TAIL_LENGTH = 2_000
SUPPORTED_DOWNLOAD_FORMATS = frozenset({"mp4", "m4v"})
_COPY_VIDEO_CODECS = frozenset({"h264", "hevc"})
_COPY_AUDIO_CODECS = frozenset({"aac", "mp3", "ac3", "eac3", "alac"})


class DownloadError(Exception):
    """Raised when an offline download cannot be prepared."""


class DownloadFfmpegUnavailableError(DownloadError):
    """Raised when the FFmpeg executable is unavailable."""


def default_download_cache_path() -> Path:
    """Return the standard macOS offline download cache directory."""
    return runtime.download_cache_directory()


async def prepare_offline_download(
    media_id: str,
    media_path: str | Path,
    target_format: str,
    *,
    cache_directory: str | Path | None = None,
    ffmpeg_executable: str = "ffmpeg",
) -> Path:
    """Return a playable MP4 copy, remuxing or transcoding as needed."""
    normalized_format = target_format.strip().casefold().lstrip(".")
    if normalized_format not in SUPPORTED_DOWNLOAD_FORMATS:
        raise ValueError("Unsupported download format")

    source_path = Path(media_path)
    try:
        source_stat = source_path.stat()
    except OSError as exc:
        raise DownloadError("Media file is unavailable") from exc
    if not source_path.is_file():
        raise DownloadError("Media file is unavailable")

    probe_result = await _probe_or_none(source_path)
    copy_streams = _can_copy_streams(probe_result)
    audio_only = probe_result is not None and not any(
        stream.codec_type == "video" for stream in probe_result.streams
    )
    conversion = "copy" if copy_streams else "transcode"

    cache_root = (
        default_download_cache_path()
        if cache_directory is None
        else Path(cache_directory).expanduser()
    )
    cache_digest = hashlib.sha256(
        f"{media_id}\0{normalized_format}\0{conversion}\0{source_stat.st_size}\0"
        f"{source_stat.st_mtime_ns}".encode()
    ).hexdigest()
    cached_path = (
        cache_root / cache_digest[:2] / f"{cache_digest[2:]}.{normalized_format}"
    )

    try:
        if cached_path.stat().st_size > 0:
            return cached_path
    except FileNotFoundError:
        pass

    try:
        cached_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            prefix=".openvideo-",
            suffix=f".{normalized_format}",
            dir=cached_path.parent,
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
    except OSError as exc:
        raise DownloadError("Could not prepare download cache") from exc

    try:
        arguments = ["-nostdin", "-y", "-v", "error", "-i", str(source_path)]
        if copy_streams:
            arguments.extend(["-c", "copy"])
        elif audio_only:
            arguments.extend(["-vn", "-c:a", "aac", "-b:a", "192k"])
        else:
            arguments.extend(
                [
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                ]
            )
        arguments.extend(["-movflags", "+faststart", str(temporary_path)])

        try:
            process = await asyncio.create_subprocess_exec(
                ffmpeg_executable,
                *arguments,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise DownloadFfmpegUnavailableError(
                "ffmpeg executable was not found"
            ) from exc

        _, stderr = await process.communicate()
        if process.returncode != 0:
            stderr_tail = stderr.decode("utf-8", errors="replace")[-STDERR_TAIL_LENGTH:]
            logger.error(
                "Download preparation failed with exit code %s: %s",
                process.returncode,
                stderr_tail,
            )
            raise DownloadError("Could not prepare offline download")

        try:
            if temporary_path.stat().st_size == 0:
                raise DownloadError("ffmpeg did not produce a download")
            temporary_path.replace(cached_path)
        except FileNotFoundError as exc:
            raise DownloadError("ffmpeg did not produce a download") from exc
        except OSError as exc:
            raise DownloadError("Could not store download in cache") from exc
        return cached_path
    finally:
        temporary_path.unlink(missing_ok=True)


async def _probe_or_none(media_path: Path) -> MediaProbeResult | None:
    try:
        return await probe_media(media_path)
    except ProbeError:
        return None


def _can_copy_streams(media: MediaProbeResult | None) -> bool:
    if media is None:
        return False
    video_codecs = [
        stream.codec_name for stream in media.streams if stream.codec_type == "video"
    ]
    audio_codecs = [
        stream.codec_name for stream in media.streams if stream.codec_type == "audio"
    ]
    if not video_codecs and not audio_codecs:
        return False
    return all(
        codec is not None and codec.casefold() in _COPY_VIDEO_CODECS
        for codec in video_codecs
    ) and all(
        codec is not None and codec.casefold() in _COPY_AUDIO_CODECS
        for codec in audio_codecs
    )
