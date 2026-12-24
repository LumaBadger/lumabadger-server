"""Background conversion queue and artifact lifecycle for downloads."""

import asyncio
import hashlib
import logging
import os
import shlex
import shutil
import sqlite3
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from lumabadger_server.config import DownloadConfig
from lumabadger_server.core.session_manager import HARDWARE_STARTUP_WAIT_SECONDS
from lumabadger_server.media.binaries import executable_available
from lumabadger_server.media.downloads import (
    DownloadProfile,
    build_conversion_arguments,
    parse_progress_line,
    source_fingerprint,
)
from lumabadger_server.media.probe import MediaProbeResult
from lumabadger_server.redaction import redact_path
from lumabadger_server.storage.db import connect_database
from lumabadger_server.storage.disk import disk_space_available
from lumabadger_server.storage.repository import (
    DownloadJob,
    acknowledge_download_job,
    count_download_jobs,
    count_pending_download_jobs,
    count_queued_download_jobs,
    create_download_job,
    delete_download_job,
    expire_due_download_jobs,
    find_active_download_job,
    get_download_job,
    list_download_jobs,
    list_download_output_paths,
    mark_download_job_canceled,
    mark_download_job_converting,
    mark_download_job_failed,
    mark_download_job_ready,
    recover_interrupted_download_jobs,
    update_download_job_progress,
)

logger = logging.getLogger(__name__)

FFMPEG_UNAVAILABLE = "FFMPEG_UNAVAILABLE"
UNSUPPORTED_MEDIA = "UNSUPPORTED_MEDIA"
SOURCE_MISSING = "SOURCE_MISSING"
SOURCE_CHANGED = "SOURCE_CHANGED"
DISK_LOW = "DISK_LOW"
CONVERSION_FAILED = "CONVERSION_FAILED"
OUTPUT_INVALID = "OUTPUT_INVALID"
CANCELED = "CANCELED"
QUEUE_FULL = "QUEUE_FULL"
DEVICE_LIMIT = "DEVICE_LIMIT"

_PROGRESS_INTERVAL_SECONDS = 1.5
_PROGRESS_STEP = 0.02
_NICE_LEVEL = "10"


class DownloadRequestError(Exception):
    """Raised when the server cannot accept a conversion request."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class DownloadRequest:
    """Validated inputs for one conversion request."""

    device_id: str
    media_id: str
    media_path: Path
    source_stat: os.stat_result
    probe_result: MediaProbeResult
    profile: DownloadProfile


@dataclass(frozen=True)
class DownloadJobResult:
    """A job plus whether this request created it."""

    job: DownloadJob
    created: bool


class ConversionRunner(Protocol):
    """Minimal process interface used for cancellation."""

    @property
    def returncode(self) -> int | None: ...

    async def wait(self) -> int: ...

    def kill(self) -> None: ...


AsyncRunner = Callable[
    [str, str, DownloadProfile, Path, Path, "DownloadManager", str],
    Awaitable[tuple[int, str]],
]


class DownloadManager:
    """Own the conversion queue, artifacts and expiry sweeping."""

    def __init__(
        self,
        config: DownloadConfig,
        *,
        database_path: str | Path,
        cache_directory: str | Path,
        ffmpeg_executable: str = "ffmpeg",
        sweeper_interval_seconds: float = 60.0,
        runner: AsyncRunner | None = None,
    ) -> None:
        self._config = config
        self._database_path = database_path
        self._cache_directory = Path(cache_directory).expanduser()
        self._ffmpeg_executable = ffmpeg_executable
        self._sweeper_interval = sweeper_interval_seconds
        self._semaphore = asyncio.Semaphore(config.conversion_sessions)
        self._processes: dict[str, ConversionRunner] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._durations: dict[str, float | None] = {}
        self._open_streams: dict[str, int] = {}
        self._deferred_expiry: dict[str, Path] = {}
        self._sweeper_task: asyncio.Task[None] | None = None
        self._closed = False
        self._runner: AsyncRunner = runner or _run_ffmpeg

    async def start(self) -> None:
        """Recover interrupted jobs and start the expiry sweeper."""
        await self.recover()
        if self._sweeper_task is None:
            self._sweeper_task = asyncio.create_task(self._sweeper_loop())

    async def close(self) -> None:
        """Stop the sweeper and terminate any active conversions."""
        self._closed = True
        if self._sweeper_task is not None:
            self._sweeper_task.cancel()
            try:
                await self._sweeper_task
            except asyncio.CancelledError:
                pass
            self._sweeper_task = None
        tasks = list(self._tasks.values())
        for process in list(self._processes.values()):
            _terminate(process)
        for task in tasks:
            if not task.cancelling():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._processes.clear()

    async def recover(self) -> None:
        """Fail jobs left queued or converting by a previous process."""
        self._cache_directory.mkdir(parents=True, exist_ok=True)
        async with connect_database(self._database_path) as database:
            await recover_interrupted_download_jobs(database, int(time.time()))
            referenced = set(await list_download_output_paths(database))
        for path in self._cache_directory.glob("*"):
            if path.is_file() and str(path) not in referenced:
                _unlink(path)

    async def request_job(self, request: DownloadRequest) -> DownloadJobResult:
        """Return an existing active job or queue a new conversion."""
        fingerprint = source_fingerprint(request.source_stat)
        dedup_key = _dedup_key(
            request.device_id,
            request.media_id,
            fingerprint,
            request.profile.key,
        )
        async with connect_database(self._database_path) as database:
            existing = await find_active_download_job(database, dedup_key)
            if existing is not None:
                logger.debug(
                    "Reusing active download job %s for device %s (profile=%s)",
                    existing.id,
                    request.device_id,
                    request.profile.key,
                )
                return DownloadJobResult(job=existing, created=False)

            pending = await count_pending_download_jobs(database, request.device_id)
            if pending >= self._config.max_active_jobs_per_device:
                raise DownloadRequestError(
                    DEVICE_LIMIT,
                    "Too many active conversions for this device",
                )
            queued = await count_queued_download_jobs(database)
            converting = pending - queued
            if queued >= self._config.queue_depth and (
                converting >= self._config.conversion_sessions
            ):
                raise DownloadRequestError(
                    QUEUE_FULL,
                    "The conversion queue is full",
                )
            if not _executable_available(self._ffmpeg_executable):
                raise DownloadRequestError(
                    FFMPEG_UNAVAILABLE,
                    "FFmpeg is unavailable for conversions",
                )
            if not disk_space_available(
                self._cache_directory,
                self._config.disk_buffer_percent,
            ):
                raise DownloadRequestError(
                    DISK_LOW,
                    "Not enough free disk space for conversions",
                )

            now = int(time.time())
            job = DownloadJob(
                id=str(uuid.uuid4()),
                device_id=request.device_id,
                dedup_key=dedup_key,
                media_id=request.media_id,
                source_path=str(request.media_path),
                source_fingerprint=fingerprint,
                profile=request.profile.key,
                extension=request.profile.extension,
                status="queued",
                progress=None,
                error_code=None,
                error_message=None,
                output_path=None,
                size_bytes=None,
                created_at=now,
                updated_at=now,
                ready_at=None,
                acked_at=None,
                expires_at=None,
            )
            try:
                job = await create_download_job(database, job)
            except sqlite3.IntegrityError:
                existing = await find_active_download_job(database, dedup_key)
                if existing is not None:
                    return DownloadJobResult(job=existing, created=False)
                raise

        self._durations[job.id] = request.probe_result.duration_seconds
        logger.info(
            "Accepted download job %s for device %s (profile=%s, extension=%s)",
            job.id,
            request.device_id,
            request.profile.key,
            request.profile.extension,
        )
        task = asyncio.create_task(self._run_job(job, request.profile))
        self._tasks[job.id] = task
        task.add_done_callback(
            lambda _task, job_id=job.id: self._tasks.pop(job_id, None)
        )
        return DownloadJobResult(job=job, created=True)

    async def get_job(self, device_id: str, job_id: str) -> DownloadJob | None:
        """Return one job owned by the device."""
        async with connect_database(self._database_path) as database:
            job = await get_download_job(database, job_id)
        if job is None or job.device_id != device_id:
            return None
        return job

    async def list_jobs(
        self,
        device_id: str,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[DownloadJob]:
        """List one device's jobs, optionally paginated."""
        async with connect_database(self._database_path) as database:
            return await list_download_jobs(
                database,
                device_id,
                limit=limit,
                offset=offset,
            )

    async def count_jobs(self, device_id: str) -> int:
        """Count one device's jobs."""
        async with connect_database(self._database_path) as database:
            return await count_download_jobs(database, device_id)

    async def acknowledge(self, device_id: str, job_id: str) -> bool:
        """Record a completed download and move expiry to the earlier bound."""
        async with connect_database(self._database_path) as database:
            job = await get_download_job(database, job_id)
            if job is None or job.device_id != device_id or job.status != "ready":
                return False
            now = int(time.time())
            grace_expiry = now + self._config.ack_grace_seconds
            expires_at = min(
                grace_expiry,
                job.expires_at if job.expires_at is not None else grace_expiry,
            )
            acknowledged = await acknowledge_download_job(
                database,
                job_id,
                acked_at=now,
                expires_at=expires_at,
            )
            if acknowledged:
                logger.info(
                    "Download job %s acknowledged by device %s", job_id, device_id
                )
            return acknowledged

    async def cancel(self, device_id: str, job_id: str) -> bool:
        """Cancel a job and remove its artifact."""
        async with connect_database(self._database_path) as database:
            job = await get_download_job(database, job_id)
            if job is None or job.device_id != device_id:
                return False
            if job.status in {"canceled", "expired", "failed"}:
                return True
            self._stop_job(job_id)
            _unlink_path(job.output_path)
            _unlink_path(self._artifact_path(job.id, job.extension, suffix=".part"))
            await mark_download_job_canceled(database, job_id, int(time.time()))
        self._durations.pop(job_id, None)
        logger.info("Canceled download job %s for device %s", job_id, device_id)
        return True

    async def delete(self, device_id: str, job_id: str) -> bool:
        """Cancel a job, remove its artifact and delete its record."""
        job = await self.get_job(device_id, job_id)
        if job is None:
            return False
        self._stop_job(job_id)
        _unlink_path(job.output_path)
        _unlink_path(self._artifact_path(job.id, job.extension, suffix=".part"))
        async with connect_database(self._database_path) as database:
            deleted = await delete_download_job(database, job_id)
        self._durations.pop(job_id, None)
        if deleted:
            logger.info("Deleted download job %s for device %s", job_id, device_id)
        return deleted

    def stream_opened(self, job_id: str) -> None:
        """Prevent expiry from removing an artifact while it is streaming."""
        self._open_streams[job_id] = self._open_streams.get(job_id, 0) + 1

    def stream_closed(self, job_id: str) -> None:
        """Release a stream reference and delete deferred artifacts."""
        remaining = self._open_streams.get(job_id, 0) - 1
        if remaining > 0:
            self._open_streams[job_id] = remaining
            return
        self._open_streams.pop(job_id, None)
        deferred = self._deferred_expiry.pop(job_id, None)
        if deferred is not None:
            _unlink(deferred)

    async def sweep_once(self) -> None:
        """Expire due jobs and delete their artifacts."""
        now = int(time.time())
        async with connect_database(self._database_path) as database:
            expired = await expire_due_download_jobs(database, now)
        if expired:
            logger.info("Expired %d download job(s)", len(expired))
        for job in expired:
            if job.output_path is None:
                continue
            if job.id in self._open_streams:
                self._deferred_expiry[job.id] = Path(job.output_path)
                logger.debug(
                    "Deferred expiry for download job %s while it is streaming",
                    job.id,
                )
                continue
            _unlink_path(job.output_path)
            _unlink_path(self._artifact_path(job.id, job.extension, suffix=".part"))
            logger.debug("Removed expired download artifact %s", job.id)

    def artifact_path(self, job: DownloadJob) -> Path | None:
        """Return the artifact path for a ready job that still exists."""
        if job.status != "ready" or job.output_path is None:
            return None
        path = Path(job.output_path)
        return path if path.is_file() else None

    @property
    def database_path(self) -> str | Path:
        return self._database_path

    @property
    def cache_directory(self) -> Path:
        return self._cache_directory

    def register_process(self, job_id: str, process: ConversionRunner) -> None:
        self._processes[job_id] = process

    def unregister_process(self, job_id: str) -> None:
        self._processes.pop(job_id, None)

    def duration_for(self, job_id: str) -> float | None:
        return self._durations.get(job_id)

    def _stop_job(self, job_id: str) -> None:
        process = self._processes.pop(job_id, None)
        if process is not None:
            _terminate(process)
        # The done callback removes it after cleanup. Shutdown must still see it.
        task = self._tasks.get(job_id)
        if (
            task is not None
            and task is not asyncio.current_task()
            and not task.cancelling()
        ):
            task.cancel()

    async def _sweeper_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(self._sweeper_interval)
                await self.sweep_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Download expiry sweep failed")

    async def _run_job(self, job: DownloadJob, profile: DownloadProfile) -> None:
        try:
            async with self._semaphore:
                if self._closed:
                    return
                currently = await self.get_job(job.device_id, job.id)
                if currently is None or currently.status != "queued":
                    return
                now = int(time.time())
                async with connect_database(self._database_path) as database:
                    await mark_download_job_converting(database, job.id, now)

                await self._convert(currently, profile)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Download conversion failed for job %s", job.id)
            await self._fail(job.id, CONVERSION_FAILED, str(exc))

    async def _convert(
        self, job: DownloadJob, profile: DownloadProfile, *, software: bool = False
    ) -> None:
        source_path = Path(job.source_path)
        if not source_path.is_file():
            await self._fail(job.id, SOURCE_MISSING, "Source media is missing")
            return
        try:
            current_fingerprint = source_fingerprint(source_path.stat())
        except OSError:
            await self._fail(job.id, SOURCE_MISSING, "Source media is missing")
            return
        if current_fingerprint != job.source_fingerprint:
            await self._fail(job.id, SOURCE_CHANGED, "Source media changed")
            return
        if not disk_space_available(
            self._cache_directory,
            self._config.disk_buffer_percent,
        ):
            await self._fail(job.id, DISK_LOW, "Not enough free disk space")
            return

        output_path = self._artifact_path(job.id, profile.extension)
        temp_path = self._artifact_path(job.id, profile.extension, suffix=".part")
        self._cache_directory.mkdir(parents=True, exist_ok=True)
        _unlink_path(temp_path)
        _unlink_path(output_path)
        video_encoder = _video_encoder_for(profile)
        if software:
            video_encoder = "libx265" if profile.video_codec == "hevc" else "libx264"
        logger.info(
            "Starting download conversion job %s (profile=%s, encoder=%s)",
            job.id,
            profile.key,
            "copy" if profile.remux or profile.audio_only else video_encoder,
        )

        started = time.monotonic()
        try:
            return_code, stderr_tail = await self._runner(
                self._ffmpeg_executable,
                job.id,
                profile,
                source_path,
                temp_path,
                self,
                video_encoder,
            )
        except FileNotFoundError as exc:
            await self._fail(job.id, FFMPEG_UNAVAILABLE, str(exc))
            return

        if return_code != 0:
            _unlink_path(temp_path)
            if (
                not software
                and not self._closed
                and not profile.audio_only
                and not profile.copy_video
                and time.monotonic() - started <= HARDWARE_STARTUP_WAIT_SECONDS
            ):
                logger.warning(
                    "Early %s failure for job %s, retrying in software",
                    video_encoder,
                    job.id,
                )
                # Recheck the source fingerprint and available storage on retry.
                await self._convert(job, profile, software=True)
                return
            message = stderr_tail.strip() or "FFmpeg conversion failed"
            await self._fail(job.id, CONVERSION_FAILED, message[-1000:])
            return
        if not temp_path.is_file() or temp_path.stat().st_size == 0:
            _unlink_path(temp_path)
            await self._fail(job.id, OUTPUT_INVALID, "Conversion produced no output")
            return
        temp_path.replace(output_path)
        size_bytes = output_path.stat().st_size
        ready_at = int(time.time())
        expires_at = ready_at + self._config.ttl_hours * 3600
        async with connect_database(self._database_path) as database:
            await mark_download_job_ready(
                database,
                job.id,
                output_path=str(output_path),
                extension=profile.extension,
                size_bytes=size_bytes,
                ready_at=ready_at,
                expires_at=expires_at,
            )
        self._durations.pop(job.id, None)
        logger.info(
            "Download job %s ready (extension=%s, %.1f MB)",
            job.id,
            profile.extension,
            size_bytes / (1024 * 1024),
        )

    async def _fail(self, job_id: str, code: str, message: str) -> None:
        logger.error("Download job %s failed (%s): %s", job_id, code, message)
        async with connect_database(self._database_path) as database:
            await mark_download_job_failed(
                database,
                job_id,
                error_code=code,
                error_message=message,
                now=int(time.time()),
            )
        self._durations.pop(job_id, None)

    def _artifact_path(self, job_id: str, extension: str, *, suffix: str = "") -> Path:
        return self._cache_directory / f"{job_id}.{extension}{suffix}"


def _redact_source_path(command: list[str], source_path: Path) -> list[str]:
    """Replace the user media path in a command with a placeholder."""
    source_argument = str(source_path)
    return [
        "<media>" if argument == source_argument else argument for argument in command
    ]


async def _run_ffmpeg(
    ffmpeg_executable: str,
    job_id: str,
    profile: DownloadProfile,
    source_path: Path,
    output_path: Path,
    manager: DownloadManager,
    video_encoder: str,
) -> tuple[int, str]:
    arguments = build_conversion_arguments(
        profile,
        source_path=source_path,
        output_path=output_path,
        video_encoder=video_encoder,
    )
    command = [ffmpeg_executable, *arguments]
    nice_executable = shutil.which("nice")
    if nice_executable is not None:
        command = [nice_executable, "-n", _NICE_LEVEL, *command]

    redacted_command = _redact_source_path(command, source_path)
    logger.debug(
        "Download job %s ffmpeg command: %s", job_id, shlex.join(redacted_command)
    )
    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    manager.register_process(job_id, process)
    stderr_tail: deque[str] = deque(maxlen=20)
    duration = manager.duration_for(job_id)

    async def drain_stderr() -> None:
        assert process.stderr is not None
        async for raw_line in process.stderr:
            line = redact_path(
                raw_line.decode("utf-8", errors="replace").rstrip(), source_path
            )
            if line:
                stderr_tail.append(line)

    stderr_task = asyncio.create_task(drain_stderr())
    last_update = time.monotonic()
    last_progress = 0.0
    try:
        assert process.stdout is not None
        async for raw_line in process.stdout:
            line = raw_line.decode("utf-8", errors="replace")
            fraction = parse_progress_line(line, duration_seconds=duration)
            if fraction is None:
                continue
            now_monotonic = time.monotonic()
            if (
                fraction - last_progress < _PROGRESS_STEP
                and now_monotonic - last_update < _PROGRESS_INTERVAL_SECONDS
                and fraction < 1.0
            ):
                continue
            last_progress = fraction
            last_update = now_monotonic
            async with connect_database(manager.database_path) as database:
                await update_download_job_progress(
                    database,
                    job_id,
                    fraction,
                    int(time.time()),
                )
        return_code = await process.wait()
    finally:
        manager.unregister_process(job_id)
    await stderr_task
    return return_code, "\n".join(stderr_tail)


def _dedup_key(
    device_id: str,
    media_id: str,
    fingerprint: str,
    profile_key: str,
) -> str:
    payload = "\0".join((device_id, media_id, fingerprint, profile_key))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _executable_available(executable: str) -> bool:
    return executable_available(executable)


def _video_encoder_for(profile: DownloadProfile) -> str:
    if profile.video_codec == "hevc":
        return "hevc_videotoolbox"
    return "h264_videotoolbox"


def _terminate(process: ConversionRunner) -> None:
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass


def _unlink_path(path: str | Path | None) -> None:
    if path is not None:
        _unlink(Path(path))


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        logger.warning("Could not remove download artifact %s", path)
