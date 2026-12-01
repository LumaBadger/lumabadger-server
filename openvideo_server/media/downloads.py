"""Resolve downloadable profiles and build FFmpeg conversion commands."""

import os
from dataclasses import dataclass
from pathlib import Path

from openvideo_server import runtime
from openvideo_server.media.probe import MediaProbeResult, MediaStreamInfo

CONTAINER_MP4 = "mp4"
CONTAINER_M4A = "m4a"

_VIDEO_CONTAINERS = frozenset({"mp4", "m4v", "mov"})
_AUDIO_CONTAINERS = frozenset({"m4a", "mp4", "m4v", "aac", "mov"})
_COPY_VIDEO_CODECS = frozenset({"h264", "hevc"})
_COPY_AUDIO_CODECS = frozenset({"aac", "mp3", "ac3", "eac3", "alac"})
_HEVC_NAMES = frozenset({"hevc", "h265"})

_QUALITY_PRESETS: dict[str, tuple[str, str, str]] = {
    "low": ("2M", "2500k", "4M"),
    "medium": ("5M", "6M", "10M"),
    "high": ("8M", "10M", "16M"),
}


def default_download_cache_path() -> Path:
    """Return the standard macOS download artifact directory."""
    return runtime.download_cache_directory()


class DownloadError(Exception):
    """Raised when a download profile cannot be resolved."""


@dataclass(frozen=True)
class DownloadProfile:
    """A resolved output profile for one conversion request."""

    container: str
    extension: str
    video_codec: str | None
    audio_codec: str | None
    copy_video: bool
    copy_audio: bool
    audio_only: bool
    source_video_codec: str | None
    source_audio_codec: str | None
    video_bitrate: str | None = None
    max_rate: str | None = None
    buffer_size: str | None = None

    @property
    def remux(self) -> bool:
        """Whether both selected streams are copied without re-encoding."""
        return self.copy_video and self.copy_audio

    @property
    def key(self) -> str:
        """Stable identity for deduplicating equivalent requests."""
        video_mode = "copy" if self.copy_video else "encode"
        audio_mode = "copy" if self.copy_audio else "encode"
        parts = [
            self.container,
            self.video_codec or "none",
            self.audio_codec or "none",
            video_mode,
            audio_mode,
        ]
        if self.video_bitrate is not None:
            parts.append(self.video_bitrate)
        return ":".join(parts)


def source_fingerprint(source_stat: os.stat_result) -> str:
    """Return a change-detecting identity for one source file."""
    return f"{source_stat.st_size}:{source_stat.st_mtime_ns}"


def resolve_download_profile(
    probe_result: MediaProbeResult | None,
    *,
    video_codecs: set[str] | frozenset[str] = frozenset(),
    audio_codecs: set[str] | frozenset[str] = frozenset(),
    containers: set[str] | frozenset[str] = frozenset(),
    quality: str | None = None,
) -> DownloadProfile:
    """Choose a client-compatible output, preferring stream copy over encoding."""
    streams = [] if probe_result is None else probe_result.streams
    video_streams = [
        stream
        for stream in streams
        if stream.codec_type == "video" and not getattr(stream, "attached_pic", False)
    ]
    audio_streams = [stream for stream in streams if stream.codec_type == "audio"]
    if not video_streams and not audio_streams:
        raise DownloadError("Media has no playable streams")

    video_caps = {value.strip().casefold() for value in video_codecs}
    audio_caps = {value.strip().casefold() for value in audio_codecs}
    container_caps = {value.strip().casefold() for value in containers}

    source_video = _stream_codec(video_streams[0]) if video_streams else None
    source_audio = _stream_codec(audio_streams[0]) if audio_streams else None

    if not video_streams:
        audio_copy = (
            source_audio in {"aac", "alac"}
            and (not audio_caps or source_audio in audio_caps)
            and (not container_caps or bool(container_caps & _AUDIO_CONTAINERS))
        )
        return DownloadProfile(
            container=CONTAINER_M4A,
            extension=CONTAINER_M4A,
            video_codec=None,
            audio_codec=source_audio if audio_copy else "aac",
            copy_video=False,
            copy_audio=audio_copy,
            audio_only=True,
            source_video_codec=None,
            source_audio_codec=source_audio,
        )

    bitrate, max_rate, buffer_size = _quality_preset(quality)
    container_ok = not container_caps or bool(container_caps & _VIDEO_CONTAINERS)
    video_copy = (
        source_video in _COPY_VIDEO_CODECS
        and _client_accepts_video(source_video, video_caps)
        and container_ok
    )
    audio_copy = (
        source_audio is not None
        and source_audio in _COPY_AUDIO_CODECS
        and (not audio_caps or source_audio in audio_caps)
        and container_ok
    )
    encoded_video = _encoded_video_codec(video_caps)

    return DownloadProfile(
        container=CONTAINER_MP4,
        extension=CONTAINER_MP4,
        video_codec=source_video if video_copy else encoded_video,
        audio_codec=source_audio if audio_copy else "aac",
        copy_video=video_copy,
        copy_audio=audio_copy,
        audio_only=False,
        source_video_codec=source_video,
        source_audio_codec=source_audio,
        video_bitrate=None if video_copy else bitrate,
        max_rate=None if video_copy else max_rate,
        buffer_size=None if video_copy else buffer_size,
    )


def build_conversion_arguments(
    profile: DownloadProfile,
    *,
    source_path: str | Path,
    output_path: str | Path,
    video_encoder: str,
) -> tuple[str, ...]:
    """Build the FFmpeg argument list for one download conversion."""
    arguments: list[str] = [
        "-nostdin",
        "-y",
        "-v",
        "error",
        "-hide_banner",
        "-i",
        str(source_path),
    ]

    if profile.audio_only:
        arguments.extend(["-map", "0:a:0", "-vn"])
    else:
        arguments.extend(["-map", "0:V:0", "-map", "0:a:0?"])

    if profile.remux:
        arguments.extend(["-c", "copy"])
    else:
        if not profile.audio_only and not profile.copy_video:
            arguments.extend(["-vf", "crop=trunc(iw/2)*2:trunc(ih/2)*2"])
            arguments.extend(_video_encoder_arguments(video_encoder, profile))
            arguments.extend(["-pix_fmt", "yuv420p"])
        if profile.copy_audio:
            arguments.extend(["-c:a", "copy"])
        else:
            arguments.extend(["-c:a", "aac", "-ac", "2", "-b:a", "192k"])

    if not profile.audio_only and profile.video_codec in _HEVC_NAMES:
        arguments.extend(["-tag:v", "hvc1"])

    arguments.extend(["-movflags", "+faststart"])
    arguments.extend(["-f", _muxer_for(profile)])
    arguments.extend(["-progress", "pipe:1", "-nostats", str(output_path)])
    return tuple(arguments)


def _muxer_for(profile: DownloadProfile) -> str:
    """Return the FFmpeg muxer name for the profile's final container.

    The conversion writes to a temporary ``*.part`` path, so FFmpeg cannot infer
    the format from the file extension.
    """
    if profile.extension == CONTAINER_M4A:
        return "ipod"
    return "mp4"


def parse_progress_line(
    line: str,
    *,
    duration_seconds: float | None,
) -> float | None:
    """Parse one ``-progress`` line into a clamped 0.0-1.0 fraction."""
    key, separator, value = line.strip().partition("=")
    if not separator:
        return None
    if key == "progress":
        return 1.0 if value.strip() == "end" else None
    if duration_seconds is None or duration_seconds <= 0:
        return None
    if key in {"out_time_us", "out_time_ms"}:
        try:
            seconds = int(value) / 1_000_000
        except ValueError:
            return None
    elif key == "out_time":
        seconds = _parse_timestamp(value)
        if seconds is None:
            return None
    else:
        return None
    return max(0.0, min(0.999, seconds / duration_seconds))


def _stream_codec(stream: MediaStreamInfo) -> str:
    return (stream.codec_name or "").strip().casefold()


def _client_accepts_video(codec: str | None, video_caps: set[str]) -> bool:
    if codec is None:
        return False
    if not video_caps:
        return codec == "h264"
    if codec == "hevc":
        return bool(video_caps & _HEVC_NAMES)
    return codec in video_caps


def _encoded_video_codec(video_caps: set[str]) -> str:
    if video_caps and "h264" not in video_caps and video_caps & _HEVC_NAMES:
        return "hevc"
    return "h264"


def _quality_preset(quality: str | None) -> tuple[str, str, str]:
    text = (quality or "").strip().casefold()
    if text in {"low", "480p", "540p"}:
        return _QUALITY_PRESETS["low"]
    if text in {"high", "1080p", "1440p", "2160p", "4k"}:
        return _QUALITY_PRESETS["high"]
    return _QUALITY_PRESETS["medium"]


def _video_encoder_arguments(
    video_encoder: str,
    profile: DownloadProfile,
) -> tuple[str, ...]:
    bitrate = profile.video_bitrate or _QUALITY_PRESETS["medium"][0]
    max_rate = profile.max_rate or _QUALITY_PRESETS["medium"][1]
    buffer_size = profile.buffer_size or _QUALITY_PRESETS["medium"][2]
    if video_encoder in {"h264_videotoolbox", "hevc_videotoolbox"}:
        return (
            "-c:v",
            video_encoder,
            "-allow_sw",
            "1",
            "-b:v",
            bitrate,
            "-maxrate",
            max_rate,
            "-bufsize",
            buffer_size,
        )
    return (
        "-c:v",
        video_encoder,
        "-preset",
        "veryfast",
        "-b:v",
        bitrate,
        "-maxrate",
        max_rate,
        "-bufsize",
        buffer_size,
    )


def _parse_timestamp(value: str) -> float | None:
    parts = value.strip().split(":")
    if len(parts) != 3:
        return None
    try:
        hours, minutes, seconds = (float(part) for part in parts)
    except ValueError:
        return None
    total = hours * 3600 + minutes * 60 + seconds
    return total if total >= 0 else None
