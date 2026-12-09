"""Lifecycle management for isolated HLS transcode sessions."""

import asyncio
import logging
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from openvideo_server import runtime
from openvideo_server.config import PlaybackConfig
from openvideo_server.redaction import redact_path
from openvideo_server.storage.disk import disk_space_available

logger = logging.getLogger(__name__)


def _format_ffmpeg_command(
    executable: str,
    arguments: tuple[str, ...],
    media_path: str | Path,
) -> str:
    """Describe an ffmpeg invocation without exposing the media path."""
    media_argument = str(media_path)
    redacted = [
        "<media>" if argument == media_argument else argument for argument in arguments
    ]
    return " ".join([executable, *redacted])


STDERR_TAIL_LENGTH = 2_000
HARDWARE_STARTUP_WAIT_SECONDS = 3.0
SEEK_START_PROBE_SECONDS = 2.0
PLAYLIST_START_TIMEOUT_SECONDS = 15.0
IDLE_CLEANUP_INTERVAL_SECONDS = 30.0
MASTER_PLAYLIST_NAME = "master.m3u8"
MEDIA_PLAYLIST_NAME = "stream.m3u8"
PLAYLIST_START_OFFSET_TAG = "#EXT-X-START:TIME-OFFSET=0.0"
AUDIO_ONLY_VIDEO_ENCODER = "none"
_SEGMENT_NAME_PATTERN = re.compile(r"(?:segment_\d{5,}\.ts|seg_\d{5,}\.m4s|init\.mp4)")

_DIRECT_COPY_VIDEO_CODECS = frozenset({"h264", "hevc"})
_DIRECT_COPY_AUDIO_CODECS = frozenset({"aac", "mp3", "ac3", "eac3", "alac"})
_HEVC_VIDEO_CODECS = frozenset({"hevc", "h265"})
_H264_VIDEO_CODECS = frozenset({"h264", "avc1"})
_CODEC_STRINGS = {
    "hevc": "hvc1",
    "h265": "hvc1",
    "h264": "avc1",
    "aac": "mp4a.40.2",
    "mp3": "mp4a.40.34",
    "ac3": "ac-3",
    "eac3": "ec-3",
    "alac": "alac",
}


class TranscodeError(Exception):
    """Raised when an HLS transcode cannot be started or completed."""


class SessionNotFoundError(Exception):
    """Raised when a playback session is unknown."""


class SessionNotReadyError(Exception):
    """Raised when a requested playlist or segment is not ready yet."""


class SessionCapacityError(Exception):
    """Raised when the maximum number of simultaneous sessions is reached."""


@dataclass(frozen=True)
class HlsRendition:
    """Video bitrate and resolution tuning for one HLS quality choice."""

    name: str
    max_height: int | None
    video_bitrate: str
    max_rate: str
    buffer_size: str


_RENDITIONS: dict[str, HlsRendition] = {
    "auto": HlsRendition("auto", None, "4M", "5M", "8M"),
    "360p": HlsRendition("360p", 360, "800k", "1200k", "1600k"),
    "480p": HlsRendition("480p", 480, "1200k", "1800k", "2400k"),
    "720p": HlsRendition("720p", 720, "3M", "4M", "6M"),
    "1080p": HlsRendition("1080p", 1080, "6M", "8M", "12M"),
}

_QUALITY_RENDITIONS = {
    "low": "480p",
    "medium": "720p",
    "high": "1080p",
}


def resolve_quality(quality: str | None) -> HlsRendition:
    """Map a shared quality value to a bounded HLS rendition."""
    if quality is None:
        return _RENDITIONS["auto"]
    try:
        return _RENDITIONS[_QUALITY_RENDITIONS[quality]]
    except KeyError as exc:
        raise ValueError(f"Unsupported quality: {quality}") from exc


@dataclass
class HlsSession:
    id: str
    directory: Path
    master_playlist_path: Path
    media_playlist_path: Path
    process: asyncio.subprocess.Process
    media_path: str | Path
    video_encoder: str
    audio_only: bool = False
    remux: bool = False
    bandwidth: int = 4_000_000
    start_seconds: float = 0.0
    last_accessed: float = field(default_factory=time.monotonic)
    finished: bool = False
    stopping: bool = False
    error: str | None = None
    monitor_task: asyncio.Task[None] | None = field(default=None, repr=False)

    @property
    def playlist_path(self) -> Path:
        """Backward-compatible alias for the media playlist path."""
        return self.media_playlist_path


@dataclass(frozen=True)
class HlsSessionStatus:
    """A point-in-time view of an HLS session and its produced output."""

    session_id: str
    state: Literal["starting", "transcoding", "completed", "failed"]
    start_seconds: float
    produced_seconds: float
    target_duration: int | None
    endlist: bool
    expires_in_seconds: float
    error: str | None = None


def default_transcode_root() -> Path:
    """Return the standard macOS HLS transcode directory."""
    return runtime.transcode_directory()


def can_remux(media: object) -> bool:
    """Return whether video and audio streams can be copied into an HLS TS."""
    streams = getattr(media, "streams", ())
    video_codecs = [
        stream.codec_name
        for stream in streams
        if stream.codec_type == "video" and not getattr(stream, "attached_pic", False)
    ]
    audio_codecs = [
        stream.codec_name for stream in streams if stream.codec_type == "audio"
    ]
    if not video_codecs:
        return False
    if not all(
        codec is not None and codec.casefold() in _DIRECT_COPY_VIDEO_CODECS
        for codec in video_codecs
    ):
        return False
    return all(
        codec is not None and codec.casefold() in _DIRECT_COPY_AUDIO_CODECS
        for codec in audio_codecs
    )


class HlsSessionManager:
    """Start, serve, and clean up per-session HLS transcodes."""

    def __init__(
        self,
        playback_config: PlaybackConfig,
        transcode_root: str | Path | None = None,
        ffmpeg_executable: str = "ffmpeg",
    ) -> None:
        self._playback_config = playback_config
        self._transcode_root = (
            default_transcode_root()
            if transcode_root is None
            else Path(transcode_root).expanduser()
        )
        self._ffmpeg_executable = ffmpeg_executable
        self._max_sessions = playback_config.max_simultaneous_transcodes
        self._active_sessions = 0
        self._sessions: dict[str, HlsSession] = {}
        self._cleanup_task: asyncio.Task[None] | None = None

    async def start_session(
        self,
        media_path: str | Path,
        *,
        quality: str | None = None,
        start_seconds: float = 0.0,
        audio_only: bool = False,
        remux: bool = False,
        width: int | None = None,
        height: int | None = None,
        source_video_codec: str | None = None,
        source_audio_codec: str | None = None,
        duration_seconds: float | None = None,
    ) -> HlsSession:
        """Start transcoding one media file into a unique HLS session directory."""
        rendition = resolve_quality(quality)
        seek_before_input = duration_seconds is not None
        if audio_only:
            return await self._start_with_encoder(
                media_path,
                AUDIO_ONLY_VIDEO_ENCODER,
                rendition=rendition,
                start_seconds=start_seconds,
                audio_only=True,
                remux=False,
                width=width,
                height=height,
                source_video_codec=source_video_codec,
                source_audio_codec=source_audio_codec,
                seek_before_input=seek_before_input,
            )
        if remux:
            video_encoder = "copy"
            return await self._start_with_encoder(
                media_path,
                video_encoder,
                rendition=rendition,
                start_seconds=start_seconds,
                audio_only=False,
                remux=True,
                width=width,
                height=height,
                source_video_codec=source_video_codec,
                source_audio_codec=source_audio_codec,
                seek_before_input=seek_before_input,
            )

        video_encoder = await self._select_video_encoder()
        session = await self._start_with_encoder(
            media_path,
            video_encoder,
            rendition=rendition,
            start_seconds=start_seconds,
            audio_only=audio_only,
            remux=False,
            width=width,
            height=height,
            source_video_codec=source_video_codec,
            source_audio_codec=source_audio_codec,
            seek_before_input=seek_before_input,
        )
        if video_encoder.endswith("_videotoolbox") and not await self._wait_for_startup(
            session
        ):
            logger.warning(
                "%s failed to start session %s; retrying with %s",
                video_encoder,
                session.id,
                self._software_encoder(),
            )
            await self.close_session(session.id)
            session = await self._start_with_encoder(
                media_path,
                self._software_encoder(),
                rendition=rendition,
                start_seconds=start_seconds,
                audio_only=audio_only,
                remux=False,
                width=width,
                height=height,
                source_video_codec=source_video_codec,
                source_audio_codec=source_audio_codec,
                seek_before_input=seek_before_input,
            )
        if (
            start_seconds > 0
            and seek_before_input
            and await self._input_seek_produced_no_output(session)
        ):
            logger.warning(
                "Input seek produced no media for session %s; "
                "retrying with output seek",
                session.id,
            )
            encoder = session.video_encoder
            await self.close_session(session.id)
            session = await self._start_with_encoder(
                media_path,
                encoder,
                rendition=rendition,
                start_seconds=start_seconds,
                audio_only=audio_only,
                remux=False,
                width=width,
                height=height,
                source_video_codec=source_video_codec,
                source_audio_codec=source_audio_codec,
                seek_before_input=False,
            )
        return session

    async def _start_with_encoder(
        self,
        media_path: str | Path,
        video_encoder: str,
        *,
        rendition: HlsRendition,
        start_seconds: float,
        audio_only: bool,
        remux: bool,
        width: int | None,
        height: int | None,
        source_video_codec: str | None = None,
        source_audio_codec: str | None = None,
        seek_before_input: bool = True,
    ) -> HlsSession:
        self._acquire_slot()
        try:
            await self._ensure_start_capacity()
        except TranscodeError:
            self._release_slot()
            raise

        session_id = uuid.uuid4().hex
        session_directory = self._transcode_root / session_id
        master_playlist_path = session_directory / MASTER_PLAYLIST_NAME
        media_playlist_path = session_directory / MEDIA_PLAYLIST_NAME
        bandwidth = _parse_bitrate_bps(rendition.max_rate)
        video_codec = _output_video_codec(
            video_encoder,
            remux=remux,
            source_video_codec=source_video_codec,
        )
        audio_codec = _output_audio_codec(
            remux=remux,
            source_audio_codec=source_audio_codec,
            preferred_audio_codec=self._playback_config.preferred_audio_codec,
        )
        fmp4 = (
            not audio_only
            and (video_codec or "").strip().casefold() in _HEVC_VIDEO_CODECS
        )
        output_width, output_height = (
            (None, None)
            if audio_only
            else _output_dimensions(
                width,
                height,
                None if remux else rendition.max_height,
            )
        )
        try:
            session_directory.mkdir(parents=True, exist_ok=False)
            master_playlist_path.write_text(
                _master_playlist(
                    rendition=rendition,
                    bandwidth=bandwidth,
                    width=output_width,
                    height=output_height,
                    codecs=_codecs_attribute(video_codec, audio_codec),
                    fmp4=fmp4,
                ),
                encoding="utf-8",
            )
            transcode_arguments = _transcode_arguments(
                media_path=Path(media_path),
                video_encoder=video_encoder,
                video_codec=video_codec,
                rendition=rendition,
                start_seconds=start_seconds,
                audio_only=audio_only,
                remux=remux,
                segment_seconds=self._playback_config.hls_segment_seconds,
                preferred_audio_codec=self._playback_config.preferred_audio_codec,
                fmp4=fmp4,
                seek_before_input=seek_before_input,
            )
            logger.debug(
                "HLS session %s ffmpeg arguments: %s",
                session_id,
                _format_ffmpeg_command(
                    self._ffmpeg_executable,
                    transcode_arguments,
                    media_path,
                ),
            )
            process = await asyncio.create_subprocess_exec(
                self._ffmpeg_executable,
                *transcode_arguments,
                cwd=session_directory,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            self._release_slot()
            await self._remove_directory(session_directory)
            raise TranscodeError("Could not start HLS transcoding") from exc

        session = HlsSession(
            id=session_id,
            directory=session_directory,
            master_playlist_path=master_playlist_path,
            media_playlist_path=media_playlist_path,
            process=process,
            media_path=media_path,
            video_encoder=video_encoder,
            audio_only=audio_only,
            remux=remux,
            bandwidth=bandwidth,
            start_seconds=start_seconds,
        )
        self._sessions[session_id] = session
        session.monitor_task = asyncio.create_task(self._monitor_session(session))
        self._ensure_cleanup_task()
        logger.info(
            "Started HLS session %s (encoder=%s, start=%.1fs, audio_only=%s, remux=%s)",
            session_id,
            video_encoder,
            start_seconds,
            audio_only,
            remux,
        )
        return session

    async def _wait_for_startup(
        self,
        session: HlsSession,
        timeout_seconds: float = HARDWARE_STARTUP_WAIT_SECONDS,
    ) -> bool:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_seconds
        while True:
            if session.error is not None:
                return False
            try:
                if session.media_playlist_path.stat().st_size > 0:
                    return True
            except FileNotFoundError:
                pass
            except OSError:
                return False
            if session.finished:
                return False
            if loop.time() >= deadline:
                return True
            await asyncio.sleep(0.05)

    async def _input_seek_produced_no_output(
        self,
        session: HlsSession,
        timeout_seconds: float = SEEK_START_PROBE_SECONDS,
    ) -> bool:
        """Return True when input-side seeking yielded no playable segment."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_seconds
        while True:
            if session.error is not None:
                return True
            if _playlist_has_positive_segment(session.media_playlist_path):
                return False
            if session.finished:
                return True
            if loop.time() >= deadline:
                return False
            await asyncio.sleep(0.05)

    async def wait_for_playlist(
        self,
        session_id: str,
        timeout_seconds: float | None = None,
    ) -> None:
        """Wait until the transcode is complete and published as VOD."""
        session = self._get_session(session_id)
        loop = asyncio.get_running_loop()
        deadline = None if timeout_seconds is None else loop.time() + timeout_seconds
        while True:
            session.last_accessed = time.monotonic()
            if session.error is not None:
                raise TranscodeError("HLS transcoding failed")
            if session.finished:
                try:
                    playlist = session.media_playlist_path.read_text(encoding="utf-8")
                except FileNotFoundError as exc:
                    raise SessionNotFoundError("HLS playlist is unavailable") from exc
                except OSError as exc:
                    raise TranscodeError("Could not read HLS playlist") from exc
                if "#EXT-X-ENDLIST" not in playlist:
                    raise TranscodeError("HLS playlist is incomplete")
                return

            if deadline is None:
                await asyncio.sleep(0.05)
                continue
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise SessionNotReadyError("HLS playlist is not ready")
            await asyncio.sleep(min(0.05, remaining))

    async def wait_for_playlist_start(
        self,
        session_id: str,
        timeout_seconds: float = PLAYLIST_START_TIMEOUT_SECONDS,
    ) -> None:
        """Wait until the media playlist advertises at least one segment."""
        session = self._get_session(session_id)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_seconds
        while True:
            session.last_accessed = time.monotonic()
            if session.error is not None:
                raise TranscodeError("HLS transcoding failed")
            try:
                playlist = session.media_playlist_path.read_text(encoding="utf-8")
            except FileNotFoundError:
                playlist = ""
            except OSError as exc:
                raise TranscodeError("Could not read HLS playlist") from exc
            if "#EXTINF" in playlist:
                return
            if session.finished:
                if not playlist:
                    raise SessionNotFoundError("HLS playlist is unavailable")
                raise TranscodeError("HLS playlist is incomplete")
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise SessionNotReadyError("HLS playlist is not ready")
            await asyncio.sleep(min(0.05, remaining))

    def get_playlist(self, session_id: str) -> str:
        """Read the master playlist without exposing the session directory."""
        session = self._get_session(session_id)
        session.last_accessed = time.monotonic()
        if session.error is not None:
            raise TranscodeError("HLS transcoding failed")
        try:
            return session.master_playlist_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return self.get_media_playlist(session_id)
        except OSError as exc:
            raise TranscodeError("Could not read HLS playlist") from exc

    def get_media_playlist(self, session_id: str) -> str:
        """Read the FFmpeg-generated media playlist."""
        session = self._get_session(session_id)
        session.last_accessed = time.monotonic()
        if session.error is not None:
            raise TranscodeError("HLS transcoding failed")
        try:
            playlist = session.media_playlist_path.read_text(encoding="utf-8")
        except FileNotFoundError as exc:
            if not session.finished:
                raise SessionNotReadyError("HLS playlist is not ready") from exc
            raise SessionNotFoundError("HLS playlist is unavailable") from exc
        except OSError as exc:
            raise TranscodeError("Could not read HLS playlist") from exc
        return _start_at_first_segment(playlist)

    def get_session_status(self, session_id: str) -> HlsSessionStatus:
        """Read session progress and refresh its idle-keepalive timestamp."""
        session = self._get_session(session_id)
        now = time.monotonic()
        idle_timeout = float(self._playback_config.session_idle_timeout_seconds)
        expires_in_seconds = max(0.0, idle_timeout - (now - session.last_accessed))
        session.last_accessed = now
        try:
            playlist = session.media_playlist_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            playlist = ""
        except OSError as exc:
            raise TranscodeError("Could not read HLS playlist") from exc
        produced_seconds, target_duration, endlist = _playlist_summary(playlist)
        error = session.error
        if error is not None:
            state = "failed"
        elif session.finished:
            if endlist:
                state = "completed"
            else:
                state = "failed"
                error = "HLS playlist is incomplete"
        elif produced_seconds > 0:
            state = "transcoding"
        else:
            state = "starting"
        return HlsSessionStatus(
            session_id=session.id,
            state=state,
            start_seconds=session.start_seconds,
            produced_seconds=produced_seconds,
            target_duration=target_duration,
            endlist=endlist,
            expires_in_seconds=expires_in_seconds,
            error=error,
        )

    def get_segment_path(self, session_id: str, segment_name: str) -> Path:
        """Resolve a generated segment by its restricted filename."""
        if _SEGMENT_NAME_PATTERN.fullmatch(segment_name) is None:
            raise SessionNotFoundError("HLS segment is unavailable")
        session = self._get_session(session_id)
        session.last_accessed = time.monotonic()
        if session.error is not None:
            raise TranscodeError("HLS transcoding failed")
        segment_path = session.directory / segment_name
        if segment_path.is_file():
            return segment_path
        if not session.finished:
            raise SessionNotReadyError("HLS segment is not ready")
        raise SessionNotFoundError("HLS segment is unavailable")

    async def close_session(self, session_id: str) -> None:
        """Stop a session and remove its isolated output directory."""
        session = self._sessions.pop(session_id, None)
        if session is None:
            raise SessionNotFoundError("Playback session is unavailable")

        if not session.finished:
            session.stopping = True
            try:
                session.process.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(session.process.wait(), timeout=5)
            except TimeoutError:
                session.process.kill()
                await session.process.wait()

        if session.monitor_task is not None:
            await session.monitor_task
        await self._remove_directory(session.directory)
        logger.info("Closed HLS session %s", session_id)

    async def close_all(self) -> None:
        """Stop all active processes and remove all session directories."""
        if self._cleanup_task is not None:
            self._cleanup_task.cancel()
            try:
                await self._cleanup_task
            except asyncio.CancelledError:
                pass
            self._cleanup_task = None
        session_ids = tuple(self._sessions)
        if session_ids:
            logger.info("Closing %d active playback session(s)", len(session_ids))
        for session_id in session_ids:
            await self.close_session(session_id)

    def _get_session(self, session_id: str) -> HlsSession:
        session = self._sessions.get(session_id)
        if session is None:
            raise SessionNotFoundError("Playback session is unavailable")
        return session

    def _acquire_slot(self) -> None:
        if self._active_sessions >= self._max_sessions:
            raise SessionCapacityError("Too many simultaneous playback sessions")
        self._active_sessions += 1

    def _release_slot(self) -> None:
        self._active_sessions = max(0, self._active_sessions - 1)

    def _quota_bytes(self) -> int:
        return self._playback_config.transcode_cache_quota_gb * 1024**3

    async def _ensure_start_capacity(self) -> None:
        if not disk_space_available(
            self._transcode_root,
            self._playback_config.disk_buffer_percent,
        ):
            raise TranscodeError("Not enough free disk space for HLS transcoding")
        quota_bytes = self._quota_bytes()
        if quota_bytes <= 0:
            return
        await self._enforce_transcode_quota()
        used = await asyncio.to_thread(_directory_size, self._transcode_root)
        if used >= quota_bytes:
            raise TranscodeError("HLS transcode cache quota is exhausted")

    async def _enforce_transcode_quota(self) -> None:
        quota_bytes = self._quota_bytes()
        if quota_bytes <= 0:
            return
        used = await asyncio.to_thread(_directory_size, self._transcode_root)
        if used <= quota_bytes:
            return
        sessions = sorted(
            self._sessions.values(),
            key=lambda session: session.last_accessed,
        )
        for session in sessions:
            if used <= quota_bytes:
                return
            session_bytes = await asyncio.to_thread(
                _directory_size,
                session.directory,
            )
            logger.warning(
                "Stopping HLS session %s to keep transcode cache under quota",
                session.id,
            )
            try:
                await self.close_session(session.id)
            except SessionNotFoundError:
                continue
            except Exception as exc:
                logger.warning(
                    "Could not stop session %s under cache pressure: %s",
                    session.id,
                    exc,
                )
            used = max(0, used - session_bytes)

    def _ensure_cleanup_task(self) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._cleanup_task is None or self._cleanup_task.done():
            self._cleanup_task = loop.create_task(self._idle_cleanup_loop())

    async def _idle_cleanup_loop(self) -> None:
        idle_timeout = self._playback_config.session_idle_timeout_seconds
        while True:
            await asyncio.sleep(IDLE_CLEANUP_INTERVAL_SECONDS)
            now = time.monotonic()
            expired = [
                session_id
                for session_id, session in self._sessions.items()
                if now - session.last_accessed >= idle_timeout
            ]
            for session_id in expired:
                try:
                    await self.close_session(session_id)
                except SessionNotFoundError:
                    continue
                except Exception as exc:
                    logger.warning(
                        "Could not clean up idle session %s: %s", session_id, exc
                    )
            try:
                await self._enforce_transcode_quota()
            except Exception:
                logger.exception("Could not enforce the transcode cache quota")

    def _software_encoder(self) -> str:
        preferred = self._playback_config.preferred_video_codec.casefold()
        if preferred in {"hevc", "h265"}:
            return "libx265"
        return "libx264"

    async def _select_video_encoder(self) -> str:
        software_encoder = self._software_encoder()
        if not self._playback_config.hardware_acceleration:
            return software_encoder
        preferred = self._playback_config.preferred_video_codec.casefold()
        hardware_encoder = (
            "hevc_videotoolbox"
            if preferred in {"hevc", "h265"}
            else "h264_videotoolbox"
        )
        try:
            process = await asyncio.create_subprocess_exec(
                self._ffmpeg_executable,
                "-hide_banner",
                "-encoders",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise TranscodeError("ffmpeg executable was not found") from exc

        stdout, stderr = await process.communicate()
        if process.returncode != 0:
            stderr_tail = stderr.decode("utf-8", errors="replace")[-STDERR_TAIL_LENGTH:]
            logger.error(
                "Could not inspect ffmpeg encoders (exit code %s): %s",
                process.returncode,
                stderr_tail,
            )
            raise TranscodeError("Could not inspect available video encoders")

        encoder_output = (stdout + stderr).decode("utf-8", errors="replace")
        if hardware_encoder in encoder_output:
            return hardware_encoder
        return software_encoder

    async def _monitor_session(self, session: HlsSession) -> None:
        try:
            _, stderr = await session.process.communicate()
            if session.process.returncode != 0 and not session.stopping:
                stderr_tail = redact_path(
                    stderr.decode("utf-8", errors="replace"), session.media_path
                )[-STDERR_TAIL_LENGTH:]
                logger.error(
                    "HLS transcode %s failed with exit code %s: %s",
                    session.id,
                    session.process.returncode,
                    stderr_tail,
                )
                session.error = "HLS transcoding failed"
        except OSError as exc:
            logger.error("Could not monitor HLS transcode %s: %s", session.id, exc)
            session.error = "Could not monitor HLS transcode"
        finally:
            session.finished = True
            logger.debug(
                "HLS session %s process exited with code %s",
                session.id,
                session.process.returncode,
            )
            self._release_slot()

    async def _remove_directory(self, directory: Path) -> None:
        try:
            await asyncio.to_thread(shutil.rmtree, directory)
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise TranscodeError("Could not clean up HLS session") from exc


def _output_video_codec(
    video_encoder: str,
    *,
    remux: bool,
    source_video_codec: str | None,
) -> str | None:
    """Return the video codec written into the HLS output."""
    if remux:
        codec = (source_video_codec or "").strip().casefold()
        return codec or None
    if video_encoder in {"hevc_videotoolbox", "libx265"}:
        return "hevc"
    if video_encoder in {"h264_videotoolbox", "libx264"}:
        return "h264"
    return None


def _encoded_audio_codec(preferred_audio_codec: str) -> str:
    codec = preferred_audio_codec.strip().casefold()
    return codec if codec in {"aac", "mp3"} else "aac"


def _output_audio_codec(
    *,
    remux: bool,
    source_audio_codec: str | None,
    preferred_audio_codec: str,
) -> str | None:
    """Return the audio codec written into the HLS output, if any."""
    if source_audio_codec is None:
        return None
    if remux:
        codec = source_audio_codec.strip().casefold()
        return codec or None
    return _encoded_audio_codec(preferred_audio_codec)


def _codecs_attribute(
    video_codec: str | None,
    audio_codec: str | None,
) -> str | None:
    """Return an RFC 6381 CODECS value for HEVC renditions AVPlayer must render."""
    if (video_codec or "").strip().casefold() not in _HEVC_VIDEO_CODECS:
        return None
    values = ["hvc1"]
    if audio_codec is not None:
        audio_value = _CODEC_STRINGS.get(audio_codec.strip().casefold())
        if audio_value is not None:
            values.append(audio_value)
    return ",".join(values)


def _start_at_first_segment(playlist: str) -> str:
    """Hint players to begin at segment zero instead of the live edge.

    FFmpeg publishes EVENT playlists incrementally, so an unfinished
    playlist has no ENDLIST and AVPlayer would otherwise start near the
    newest segment. EXT-X-START pins the initial position to the first
    segment, which is correct for both full and resume transcodes.
    """
    if "#EXT-X-START:" in playlist:
        return playlist
    header, separator, remainder = playlist.partition("\n")
    if header.strip() != "#EXTM3U":
        return playlist
    if not separator:
        return f"{header}\n{PLAYLIST_START_OFFSET_TAG}\n"
    return f"{header}\n{PLAYLIST_START_OFFSET_TAG}\n{remainder}"


def _output_dimensions(
    width: int | None,
    height: int | None,
    max_height: int | None,
) -> tuple[int | None, int | None]:
    """Return the even dimensions FFmpeg writes after scaling and cropping."""
    if width is None or height is None or width <= 0 or height <= 0:
        return (None, None)
    target_width = width
    target_height = height
    if max_height is not None and height > max_height:
        target_height = max_height
        scaled_width = width * target_height / height
        target_width = max(2, int(round(scaled_width / 2)) * 2)
    return (
        max(2, target_width - target_width % 2),
        max(2, target_height - target_height % 2),
    )


def _directory_size(directory: Path) -> int:
    """Return the total size of regular files below a directory."""
    if not directory.exists():
        return 0
    total = 0
    for path in directory.rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except OSError:
            continue
    return total


def _master_playlist(
    *,
    rendition: HlsRendition,
    bandwidth: int,
    width: int | None,
    height: int | None,
    codecs: str | None = None,
    fmp4: bool = False,
) -> str:
    stream_inf = (
        f"#EXT-X-STREAM-INF:BANDWIDTH={bandwidth},AVERAGE-BANDWIDTH={bandwidth}"
    )
    if width is not None and height is not None:
        stream_inf += f",RESOLUTION={width}x{height}"
    if codecs:
        stream_inf += f',CODECS="{codecs}"'
    stream_inf += f',NAME="{rendition.name}"'
    return (
        "#EXTM3U\n"
        f"#EXT-X-VERSION:{7 if fmp4 else 3}\n"
        "#EXT-X-INDEPENDENT-SEGMENTS\n"
        f"{stream_inf}\n"
        f"{MEDIA_PLAYLIST_NAME}\n"
    )


def _parse_bitrate_bps(value: str) -> int:
    text = value.strip().casefold()
    multiplier = 1
    if text.endswith("k"):
        multiplier = 1_000
        text = text[:-1]
    elif text.endswith("m"):
        multiplier = 1_000_000
        text = text[:-1]
    try:
        return int(float(text) * multiplier)
    except ValueError:
        return 0


def _video_arguments(
    video_encoder: str,
    rendition: HlsRendition,
) -> tuple[str, ...]:
    if video_encoder == "h264_videotoolbox":
        return (
            "-c:v",
            video_encoder,
            "-allow_sw",
            "1",
            "-b:v",
            rendition.video_bitrate,
            "-maxrate",
            rendition.max_rate,
            "-bufsize",
            rendition.buffer_size,
        )
    if video_encoder == "hevc_videotoolbox":
        return (
            "-c:v",
            video_encoder,
            "-allow_sw",
            "1",
            "-b:v",
            rendition.video_bitrate,
            "-maxrate",
            rendition.max_rate,
            "-bufsize",
            rendition.buffer_size,
        )
    preset = "-preset"
    preset_value = "veryfast"
    tune = ("-tune", "zerolatency")
    if video_encoder == "libx265":
        tune = ()
    return (
        "-c:v",
        video_encoder,
        preset,
        preset_value,
        *tune,
        "-b:v",
        rendition.video_bitrate,
        "-maxrate",
        rendition.max_rate,
        "-bufsize",
        rendition.buffer_size,
    )


def _transcode_arguments(
    *,
    media_path: Path,
    video_encoder: str,
    video_codec: str | None = None,
    rendition: HlsRendition,
    start_seconds: float,
    audio_only: bool,
    remux: bool,
    segment_seconds: int,
    preferred_audio_codec: str,
    fmp4: bool = False,
    seek_before_input: bool = True,
) -> tuple[str, ...]:
    arguments: list[str] = ["-nostdin", "-y", "-v", "error"]
    seek_arguments: list[str] = []
    if start_seconds > 0:
        seek_arguments = ["-ss", f"{start_seconds:.3f}"]
    if seek_before_input:
        arguments.extend(seek_arguments)
    arguments.extend(["-i", str(media_path)])
    if not seek_before_input:
        arguments.extend(seek_arguments)

    if audio_only:
        arguments.extend(["-map", "0:a:0", "-vn"])
    else:
        arguments.extend(["-map", "0:V:0", "-map", "0:a:0?"])

    if remux:
        arguments.extend(["-c", "copy"])
    else:
        if not audio_only:
            filters: list[str] = []
            if rendition.max_height is not None:
                filters.append(f"scale=-2:min(ih\\,{rendition.max_height})")
            filters.append("crop=trunc(iw/2)*2:trunc(ih/2)*2")
            arguments.extend(["-vf", ",".join(filters)])
            arguments.extend(_video_arguments(video_encoder, rendition))
            arguments.extend(["-pix_fmt", "yuv420p"])
        audio_codec = _encoded_audio_codec(preferred_audio_codec)
        arguments.extend(["-c:a", audio_codec, "-ac", "2", "-b:a", "192k"])

    if not audio_only and (video_codec or "").strip().casefold() in _HEVC_VIDEO_CODECS:
        arguments.extend(["-tag:v", "hvc1"])

    arguments.extend(
        [
            "-f",
            "hls",
            "-hls_time",
            str(segment_seconds),
            "-force_key_frames",
            f"expr:gte(t,n_forced*{segment_seconds})",
            "-hls_playlist_type",
            "event",
            "-hls_list_size",
            "0",
            "-hls_flags",
            "independent_segments",
        ]
    )
    if fmp4:
        arguments.extend(
            [
                "-hls_segment_type",
                "fmp4",
                "-hls_fmp4_init_filename",
                "init.mp4",
                "-hls_segment_filename",
                "seg_%05d.m4s",
            ]
        )
    else:
        arguments.extend(["-hls_segment_filename", "segment_%05d.ts"])
    arguments.append(MEDIA_PLAYLIST_NAME)
    return tuple(arguments)


def _playlist_has_positive_segment(playlist_path: Path) -> bool:
    """Return True when the media playlist advertises a non-empty segment."""
    try:
        playlist = playlist_path.read_text(encoding="utf-8")
    except (FileNotFoundError, OSError):
        return False
    return _playlist_summary(playlist)[0] > 0


def _playlist_summary(playlist: str) -> tuple[float, int | None, bool]:
    """Return produced seconds, target duration, and ENDLIST presence."""
    produced_seconds = 0.0
    target_duration: int | None = None
    endlist = False
    for line in playlist.splitlines():
        if line.startswith("#EXTINF:"):
            value = line[len("#EXTINF:") :].split(",", 1)[0].strip()
            try:
                duration = float(value)
            except ValueError:
                continue
            if duration > 0:
                produced_seconds += duration
        elif line.startswith("#EXT-X-TARGETDURATION:"):
            value = line.split(":", 1)[1].strip()
            try:
                target_duration = int(float(value))
            except ValueError:
                target_duration = None
        elif line.strip() == "#EXT-X-ENDLIST":
            endlist = True
    return produced_seconds, target_duration, endlist
