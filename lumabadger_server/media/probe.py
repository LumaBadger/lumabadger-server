"""Asynchronous ffprobe integration."""

import asyncio
import logging
import math
from collections import OrderedDict
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from lumabadger_server.redaction import redact_path

logger = logging.getLogger(__name__)
STDERR_TAIL_LENGTH = 2_000
PROBE_CACHE_LIMIT = 512
PROBE_TIMEOUT_SECONDS = 30.0
PROBE_CONCURRENCY = 4

_PROBE_CACHE: OrderedDict[tuple[str, int, int], "MediaProbeResult"] = OrderedDict()
_PROBE_SEMAPHORE = asyncio.Semaphore(PROBE_CONCURRENCY)


class ProbeError(Exception):
    """Raised when ffprobe cannot inspect a media file."""


class ProbeExecutableUnavailableError(ProbeError):
    """Raised when the ffprobe executable is unavailable."""


class MediaStreamInfo(BaseModel):
    index: int
    codec_type: str
    codec_name: str | None = None
    width: int | None = None
    height: int | None = None
    sample_aspect_ratio: str | None = None
    display_aspect_ratio: str | None = None
    aspect_ratio: float | None = None
    rotation_degrees: int = 0
    sample_rate: int | None = None
    channels: int | None = None
    channel_layout: str | None = None
    language: str | None = None
    title: str | None = None
    attached_pic: bool = False


class MediaProbeResult(BaseModel):
    format_name: str | None = None
    duration_seconds: float | None = None
    streams: list[MediaStreamInfo]

    def primary_video_stream(self) -> MediaStreamInfo | None:
        """Return the first video stream that is not embedded cover art."""
        return next(
            (
                stream
                for stream in self.streams
                if stream.codec_type == "video" and not stream.attached_pic
            ),
            None,
        )


class _RawSideData(BaseModel):
    model_config = ConfigDict(extra="ignore")

    rotation: str | int | float | None = None


class _RawStream(BaseModel):
    model_config = ConfigDict(extra="ignore")

    index: int
    codec_type: str
    codec_name: str | None = None
    width: int | None = None
    height: int | None = None
    sample_aspect_ratio: str | None = None
    display_aspect_ratio: str | None = None
    sample_rate: int | None = None
    channels: int | None = None
    channel_layout: str | None = None
    tags: dict[str, str | int | float] = Field(default_factory=dict)
    side_data_list: list[_RawSideData] = Field(default_factory=list)
    disposition: dict[str, int] = Field(default_factory=dict)

    def to_stream_info(self) -> MediaStreamInfo:
        rotation = _stream_rotation(self)
        aspect_ratio = _aspect_ratio(self)
        if rotation is not None and abs(rotation) % 180 == 90:
            aspect_ratio = 1 / aspect_ratio if aspect_ratio is not None else None
        return MediaStreamInfo(
            index=self.index,
            codec_type=self.codec_type,
            codec_name=self.codec_name,
            width=self.width,
            height=self.height,
            sample_aspect_ratio=self.sample_aspect_ratio,
            display_aspect_ratio=self.display_aspect_ratio,
            aspect_ratio=aspect_ratio,
            rotation_degrees=rotation or 0,
            sample_rate=self.sample_rate,
            channels=self.channels,
            channel_layout=self.channel_layout,
            language=_tag_text(self.tags.get("language")),
            title=_tag_text(self.tags.get("title")),
            attached_pic=bool(self.disposition.get("attached_pic", 0)),
        )


class _RawFormat(BaseModel):
    model_config = ConfigDict(extra="ignore")

    format_name: str | None = None
    duration: str | int | float | None = None


class _RawProbeResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    streams: list[_RawStream] = Field(default_factory=list)
    format: _RawFormat = Field(default_factory=_RawFormat)

    def to_result(self) -> MediaProbeResult:
        return MediaProbeResult(
            format_name=self.format.format_name,
            duration_seconds=_duration_seconds(self.format.duration),
            streams=[stream.to_stream_info() for stream in self.streams],
        )


async def probe_media(
    media_path: str | Path,
    ffprobe_executable: str = "ffprobe",
) -> MediaProbeResult:
    """Inspect one media file using ffprobe's JSON output."""
    source_path = Path(media_path)
    cache_key: tuple[str, int, int] | None = None
    try:
        source_stat = source_path.stat()
    except OSError:
        pass
    else:
        cache_key = (str(source_path), source_stat.st_size, source_stat.st_mtime_ns)
        cached = _PROBE_CACHE.get(cache_key)
        if cached is not None:
            _PROBE_CACHE.move_to_end(cache_key)
            logger.debug(
                "Probe cache hit (format=%s, duration=%ss)",
                cached.format_name,
                cached.duration_seconds,
            )
            return cached

    async with _PROBE_SEMAPHORE:
        try:
            process = await asyncio.create_subprocess_exec(
                ffprobe_executable,
                "-v",
                "error",
                "-show_format",
                "-show_streams",
                "-of",
                "json",
                str(media_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise ProbeExecutableUnavailableError(
                "ffprobe executable was not found"
            ) from exc

        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(),
                timeout=PROBE_TIMEOUT_SECONDS,
            )
        except TimeoutError as exc:
            await _stop_process(process)
            raise ProbeError(
                "ffprobe timed out while inspecting the media file"
            ) from exc

    if process.returncode != 0:
        stderr_tail = redact_path(
            stderr.decode("utf-8", errors="replace"), source_path
        )[-STDERR_TAIL_LENGTH:]
        logger.error(
            "ffprobe failed with exit code %s: %s", process.returncode, stderr_tail
        )
        raise ProbeError("ffprobe could not inspect the media file")

    try:
        raw_result = _RawProbeResult.model_validate_json(stdout)
    except ValidationError as exc:
        raise ProbeError("ffprobe returned invalid media metadata") from exc
    result = raw_result.to_result()
    if cache_key is not None:
        _PROBE_CACHE[cache_key] = result
        _PROBE_CACHE.move_to_end(cache_key)
        while len(_PROBE_CACHE) > PROBE_CACHE_LIMIT:
            _PROBE_CACHE.popitem(last=False)
    logger.debug(
        "Probed media (format=%s, duration=%ss, streams=%d)",
        result.format_name,
        result.duration_seconds,
        len(result.streams),
    )
    return result


async def _stop_process(process: asyncio.subprocess.Process) -> None:
    try:
        process.kill()
    except ProcessLookupError:
        pass
    await process.wait()


def _duration_seconds(duration: str | int | float | None) -> float | None:
    if duration is None:
        return None
    try:
        seconds = float(duration)
    except ValueError:
        return None
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


def _stream_rotation(stream: _RawStream) -> int | None:
    candidates: list[str | int | float] = [
        side_data.rotation
        for side_data in stream.side_data_list
        if side_data.rotation is not None
    ]
    tag_rotation = stream.tags.get("rotate")
    if tag_rotation is not None:
        candidates.append(tag_rotation)

    for candidate in candidates:
        try:
            degrees = float(candidate)
        except ValueError:
            continue
        if math.isfinite(degrees):
            return round(degrees)
    return None


def _aspect_ratio(stream: _RawStream) -> float | None:
    display_ratio = _parse_ratio(stream.display_aspect_ratio)
    if display_ratio is not None:
        return display_ratio
    if stream.width is None or stream.height is None or stream.height <= 0:
        return None

    sample_ratio = _parse_ratio(stream.sample_aspect_ratio) or 1.0
    ratio = stream.width * sample_ratio / stream.height
    return ratio if math.isfinite(ratio) and ratio > 0 else None


def _parse_ratio(value: str | None) -> float | None:
    if value is None:
        return None
    parts = value.split(":")
    try:
        ratio = float(parts[0]) / float(parts[1]) if len(parts) == 2 else float(value)
    except (ValueError, ZeroDivisionError):
        return None
    return ratio if math.isfinite(ratio) and ratio > 0 else None


def _tag_text(value: str | int | float | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
