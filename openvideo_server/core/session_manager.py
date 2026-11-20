"""Lifecycle management for isolated HLS transcode sessions."""

import asyncio
import logging
import re
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from openvideo_server.config import PlaybackConfig

logger = logging.getLogger(__name__)
STDERR_TAIL_LENGTH = 2_000
PLAYLIST_WAIT_TIMEOUT_SECONDS = 10.0
HARDWARE_STARTUP_WAIT_SECONDS = 3.0
_SEGMENT_NAME_PATTERN = re.compile(r"segment_\d{5,}\.ts")


class TranscodeError(Exception):
    """Raised when an HLS transcode cannot be started or completed."""


class SessionNotFoundError(Exception):
    """Raised when a playback session is unknown."""


class SessionNotReadyError(Exception):
    """Raised when a requested playlist or segment is not ready yet."""


@dataclass
class HlsSession:
    id: str
    directory: Path
    playlist_path: Path
    process: asyncio.subprocess.Process
    video_encoder: str
    finished: bool = False
    error: str | None = None
    monitor_task: asyncio.Task[None] | None = field(default=None, repr=False)


def default_transcode_root() -> Path:
    """Return the standard macOS HLS transcode directory."""
    return Path.home() / "Library/Application Support/OpenVideo/transcode"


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
        self._slots = asyncio.Semaphore(playback_config.max_simultaneous_transcodes)
        self._sessions: dict[str, HlsSession] = {}

    async def start_session(self, media_path: str | Path) -> HlsSession:
        """Start transcoding one media file into a unique HLS session directory."""
        video_encoder = await self._select_video_encoder()
        session = await self._start_with_encoder(media_path, video_encoder)
        if video_encoder == "h264_videotoolbox" and not await self._wait_for_startup(
            session
        ):
            logger.warning(
                "h264_videotoolbox failed to start session %s; retrying with libx264",
                session.id,
            )
            await self.close_session(session.id)
            session = await self._start_with_encoder(media_path, "libx264")
        return session

    async def _start_with_encoder(
        self,
        media_path: str | Path,
        video_encoder: str,
    ) -> HlsSession:
        await self._slots.acquire()

        session_id = uuid.uuid4().hex
        session_directory = self._transcode_root / session_id
        playlist_path = session_directory / "master.m3u8"
        try:
            session_directory.mkdir(parents=True, exist_ok=False)
            process = await asyncio.create_subprocess_exec(
                self._ffmpeg_executable,
                *_transcode_arguments(
                    media_path=Path(media_path),
                    video_encoder=video_encoder,
                ),
                cwd=session_directory,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            self._slots.release()
            await self._remove_directory(session_directory)
            raise TranscodeError("Could not start HLS transcoding") from exc

        session = HlsSession(
            id=session_id,
            directory=session_directory,
            playlist_path=playlist_path,
            process=process,
            video_encoder=video_encoder,
        )
        self._sessions[session_id] = session
        session.monitor_task = asyncio.create_task(self._monitor_session(session))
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
                if session.playlist_path.stat().st_size > 0:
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

    async def wait_for_playlist(
        self,
        session_id: str,
        timeout_seconds: float = PLAYLIST_WAIT_TIMEOUT_SECONDS,
    ) -> None:
        """Wait until FFmpeg has written a non-empty HLS playlist."""
        session = self._get_session(session_id)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_seconds
        while True:
            if session.error is not None:
                raise TranscodeError("HLS transcoding failed")
            try:
                if session.playlist_path.stat().st_size > 0:
                    return
            except FileNotFoundError:
                pass
            except OSError as exc:
                raise TranscodeError("Could not read HLS playlist") from exc

            if session.finished:
                raise SessionNotFoundError("HLS playlist is unavailable")
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise SessionNotReadyError("HLS playlist is not ready")
            await asyncio.sleep(min(0.05, remaining))

    def get_playlist(self, session_id: str) -> str:
        """Read a ready playlist without exposing the session directory."""
        session = self._get_session(session_id)
        if session.error is not None:
            raise TranscodeError("HLS transcoding failed")
        try:
            return session.playlist_path.read_text(encoding="utf-8")
        except FileNotFoundError as exc:
            if not session.finished:
                raise SessionNotReadyError("HLS playlist is not ready") from exc
            raise SessionNotFoundError("HLS playlist is unavailable") from exc
        except OSError as exc:
            raise TranscodeError("Could not read HLS playlist") from exc

    def get_segment_path(self, session_id: str, segment_name: str) -> Path:
        """Resolve a generated segment by its restricted filename."""
        if _SEGMENT_NAME_PATTERN.fullmatch(segment_name) is None:
            raise SessionNotFoundError("HLS segment is unavailable")
        session = self._get_session(session_id)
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

    async def close_all(self) -> None:
        """Stop all active processes and remove all session directories."""
        for session_id in tuple(self._sessions):
            await self.close_session(session_id)

    def _get_session(self, session_id: str) -> HlsSession:
        session = self._sessions.get(session_id)
        if session is None:
            raise SessionNotFoundError("Playback session is unavailable")
        return session

    async def _select_video_encoder(self) -> str:
        if not self._playback_config.hardware_acceleration:
            return "libx264"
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
        return (
            "h264_videotoolbox" if "h264_videotoolbox" in encoder_output else "libx264"
        )

    async def _monitor_session(self, session: HlsSession) -> None:
        try:
            _, stderr = await session.process.communicate()
            if session.process.returncode != 0:
                stderr_tail = stderr.decode("utf-8", errors="replace")[
                    -STDERR_TAIL_LENGTH:
                ]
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
            self._slots.release()

    async def _remove_directory(self, directory: Path) -> None:
        try:
            await asyncio.to_thread(shutil.rmtree, directory)
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise TranscodeError("Could not clean up HLS session") from exc


def _transcode_arguments(media_path: Path, video_encoder: str) -> tuple[str, ...]:
    video_arguments = (
        ("-c:v", "h264_videotoolbox", "-allow_sw", "1", "-b:v", "4M")
        if video_encoder == "h264_videotoolbox"
        else ("-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency")
    )
    return (
        "-nostdin",
        "-y",
        "-v",
        "error",
        "-i",
        str(media_path),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        *video_arguments,
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ac",
        "2",
        "-b:a",
        "192k",
        "-f",
        "hls",
        "-hls_time",
        "4",
        "-force_key_frames",
        "expr:gte(t,n_forced*4)",
        "-hls_playlist_type",
        "event",
        "-hls_list_size",
        "0",
        "-hls_flags",
        "independent_segments",
        "-hls_segment_filename",
        "segment_%05d.ts",
        "master.m3u8",
    )
