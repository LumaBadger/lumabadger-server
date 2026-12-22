"""Parameterized playback-history, paired-device and download-job queries."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

import aiosqlite

DOWNLOAD_ACTIVE_STATUSES = ("queued", "converting", "ready")
DOWNLOAD_PENDING_STATUSES = ("queued", "converting")

_DOWNLOAD_JOB_COLUMNS = """
    id, device_id, dedup_key, media_id, source_path, source_fingerprint,
    profile, extension, status, progress, error_code, error_message,
    output_path, size_bytes, created_at, updated_at, ready_at, acked_at, expires_at
"""


def _status_placeholders(statuses: Sequence[str]) -> str:
    """Build the placeholder list for a SQL IN clause."""
    return ", ".join("?" for _ in statuses)


@dataclass(frozen=True)
class PairedDevice:
    """A device authorized to access this server."""

    id: str
    device_name: str
    paired_at: int
    last_seen_at: int


@dataclass(frozen=True)
class PlaybackHistoryEntry:
    """One media item's most recent playback progress."""

    media_id: str
    position_seconds: float
    duration_seconds: float
    completed: bool
    updated_at: int


@dataclass(frozen=True)
class DownloadJob:
    """One device-scoped conversion job and its artifact metadata."""

    id: str
    device_id: str
    dedup_key: str
    media_id: str
    source_path: str
    source_fingerprint: str
    profile: str
    extension: str
    status: str
    progress: float | None
    error_code: str | None
    error_message: str | None
    output_path: str | None
    size_bytes: int | None
    created_at: int
    updated_at: int
    ready_at: int | None
    acked_at: int | None
    expires_at: int | None


def _download_job_from_row(row: aiosqlite.Row) -> DownloadJob:
    values = tuple(row)
    return DownloadJob(
        id=str(values[0]),
        device_id=str(values[1]),
        dedup_key=str(values[2]),
        media_id=str(values[3]),
        source_path=str(values[4]),
        source_fingerprint=str(values[5]),
        profile=str(values[6]),
        extension=str(values[7]),
        status=str(values[8]),
        progress=None if values[9] is None else float(values[9]),
        error_code=None if values[10] is None else str(values[10]),
        error_message=None if values[11] is None else str(values[11]),
        output_path=None if values[12] is None else str(values[12]),
        size_bytes=None if values[13] is None else int(values[13]),
        created_at=int(values[14]),
        updated_at=int(values[15]),
        ready_at=None if values[16] is None else int(values[16]),
        acked_at=None if values[17] is None else int(values[17]),
        expires_at=None if values[18] is None else int(values[18]),
    )


async def upsert_playback_progress(
    database: aiosqlite.Connection,
    media_id: str,
    position_seconds: float,
    duration_seconds: float,
    completed: bool,
    updated_at: int,
    device_id: str | None = None,
) -> None:
    """Insert or update the progress record for one media item."""
    history_id = str(
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"lumabadger:playback-history:{media_id}:{device_id or 'global'}",
        )
    )
    async with database.execute(
        """
        INSERT INTO playback_history (
            id, media_id, device_id, position_seconds, duration_seconds, completed,
            updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            device_id = excluded.device_id,
            position_seconds = excluded.position_seconds,
            duration_seconds = excluded.duration_seconds,
            completed = excluded.completed,
            updated_at = excluded.updated_at
        """,
        (
            history_id,
            media_id,
            device_id,
            position_seconds,
            duration_seconds,
            int(completed),
            updated_at,
        ),
    ):
        pass
    await database.commit()


async def list_playback_history(
    database: aiosqlite.Connection,
    device_id: str,
    *,
    limit: int,
    offset: int,
) -> tuple[int, list[PlaybackHistoryEntry]]:
    """List one device's playback progress records, most recently updated first."""
    # Keep count and page on the same snapshot even during playback updates.
    await database.execute("SAVEPOINT history_page")
    try:
        async with database.execute(
            "SELECT COUNT(*) FROM playback_history WHERE device_id = ?", (device_id,)
        ) as cursor:
            count = await cursor.fetchone()
        query = """
            SELECT media_id, position_seconds, duration_seconds, completed, updated_at
            FROM playback_history
            WHERE device_id = ?
            ORDER BY updated_at DESC, media_id ASC
            LIMIT ? OFFSET ?
        """

        async with database.execute(query, (device_id, limit, offset)) as cursor:
            rows = await cursor.fetchall()
    finally:
        await database.execute("RELEASE history_page")
    return int(count[0]) if count else 0, [
        PlaybackHistoryEntry(
            media_id=row[0],
            position_seconds=row[1],
            duration_seconds=row[2],
            completed=bool(row[3]),
            updated_at=row[4],
        )
        for row in rows
    ]


async def get_playback_progress(
    database: aiosqlite.Connection,
    media_id: str,
    device_id: str | None = None,
) -> PlaybackHistoryEntry | None:
    """Return one device's most recent progress for a media identifier."""
    history_id = str(
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"lumabadger:playback-history:{media_id}:{device_id or 'global'}",
        )
    )
    async with database.execute(
        """
        SELECT media_id, position_seconds, duration_seconds, completed, updated_at
        FROM playback_history
        WHERE id = ?
        """,
        (history_id,),
    ) as cursor:
        row = await cursor.fetchone()
    if row is None:
        return None
    return PlaybackHistoryEntry(
        media_id=row[0],
        position_seconds=row[1],
        duration_seconds=row[2],
        completed=bool(row[3]),
        updated_at=row[4],
    )


async def delete_playback_progress(
    database: aiosqlite.Connection,
    media_id: str,
    device_id: str | None = None,
) -> bool:
    """Delete one media's progress for a device or global scope."""
    history_id = str(
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"lumabadger:playback-history:{media_id}:{device_id or 'global'}",
        )
    )
    async with database.execute(
        "DELETE FROM playback_history WHERE id = ?",
        (history_id,),
    ) as cursor:
        await database.commit()
        return cursor.rowcount > 0


async def clear_playback_history(
    database: aiosqlite.Connection,
    device_id: str,
) -> int:
    """Delete one device's playback progress records."""
    async with database.execute(
        "DELETE FROM playback_history WHERE device_id = ?",
        (device_id,),
    ) as cursor:
        await database.commit()
        return cursor.rowcount


async def purge_orphaned_playback_history(
    database: aiosqlite.Connection,
) -> int:
    """Delete progress left behind by devices that are no longer paired.

    Current databases cascade device deletion to its history, but databases
    created before that foreign key existed kept their playback rows when a
    device was revoked. Optimize uses this to reclaim them.
    """
    async with database.execute(
        """
        DELETE FROM playback_history
        WHERE device_id IS NOT NULL
          AND device_id NOT IN (SELECT id FROM paired_devices)
        """
    ) as cursor:
        await database.commit()
        return cursor.rowcount


async def create_paired_device(
    database: aiosqlite.Connection,
    *,
    device_id: str,
    device_name: str,
    client_token_hash: str,
    paired_at: int,
) -> PairedDevice:
    """Persist a newly paired device and return its public record."""
    await database.execute(
        """
        INSERT INTO paired_devices (
            id, device_name, client_token, paired_at, last_seen_at
        )
        VALUES (?, ?, ?, ?, ?)
        """,
        (device_id, device_name, client_token_hash, paired_at, paired_at),
    )
    await database.commit()
    return PairedDevice(
        id=device_id,
        device_name=device_name,
        paired_at=paired_at,
        last_seen_at=paired_at,
    )


async def get_device_by_token_hash(
    database: aiosqlite.Connection,
    client_token_hash: str,
) -> PairedDevice | None:
    """Look up a paired device by a bearer-token digest."""
    async with database.execute(
        """
        SELECT id, device_name, paired_at, last_seen_at
        FROM paired_devices
        WHERE client_token = ?
        """,
        (client_token_hash,),
    ) as cursor:
        row = await cursor.fetchone()
    if row is None:
        return None
    return PairedDevice(
        id=row[0],
        device_name=row[1],
        paired_at=row[2],
        last_seen_at=row[3],
    )


async def list_paired_devices(database: aiosqlite.Connection) -> list[PairedDevice]:
    """List every paired device ordered by pairing time."""
    async with database.execute(
        """
        SELECT id, device_name, paired_at, last_seen_at
        FROM paired_devices
        ORDER BY paired_at ASC, id ASC
        """
    ) as cursor:
        rows = await cursor.fetchall()
    return [
        PairedDevice(
            id=row[0],
            device_name=row[1],
            paired_at=row[2],
            last_seen_at=row[3],
        )
        for row in rows
    ]


async def delete_paired_device(
    database: aiosqlite.Connection,
    device_id: str,
) -> bool:
    """Revoke a paired device and its device-scoped history."""
    async with database.execute(
        "SELECT 1 FROM paired_devices WHERE id = ?",
        (device_id,),
    ) as cursor:
        if await cursor.fetchone() is None:
            return False
    await database.execute(
        "DELETE FROM playback_history WHERE device_id = ?",
        (device_id,),
    )
    async with database.execute(
        "DELETE FROM paired_devices WHERE id = ?",
        (device_id,),
    ) as cursor:
        await database.commit()
        return cursor.rowcount > 0


async def touch_device_last_seen(
    database: aiosqlite.Connection,
    device_id: str,
    last_seen_at: int,
) -> None:
    """Record activity from an authenticated device."""
    await database.execute(
        "UPDATE paired_devices SET last_seen_at = ? WHERE id = ?",
        (last_seen_at, device_id),
    )
    await database.commit()


async def create_download_job(
    database: aiosqlite.Connection,
    job: DownloadJob,
) -> DownloadJob:
    """Persist a new conversion job."""
    await database.execute(
        f"""
        INSERT INTO download_jobs ({_DOWNLOAD_JOB_COLUMNS})
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            job.id,
            job.device_id,
            job.dedup_key,
            job.media_id,
            job.source_path,
            job.source_fingerprint,
            job.profile,
            job.extension,
            job.status,
            job.progress,
            job.error_code,
            job.error_message,
            job.output_path,
            job.size_bytes,
            job.created_at,
            job.updated_at,
            job.ready_at,
            job.acked_at,
            job.expires_at,
        ),
    )
    await database.commit()
    return job


async def get_download_job(
    database: aiosqlite.Connection,
    job_id: str,
) -> DownloadJob | None:
    """Return one conversion job by identifier."""
    async with database.execute(
        f"SELECT {_DOWNLOAD_JOB_COLUMNS} FROM download_jobs WHERE id = ?",
        (job_id,),
    ) as cursor:
        row = await cursor.fetchone()
    if row is None:
        return None
    return _download_job_from_row(row)


async def list_download_jobs(
    database: aiosqlite.Connection,
    device_id: str,
    *,
    limit: int | None = None,
    offset: int = 0,
) -> list[DownloadJob]:
    """List one device's conversion jobs, newest first."""
    query = f"""
        SELECT {_DOWNLOAD_JOB_COLUMNS}
        FROM download_jobs
        WHERE device_id = ?
        ORDER BY created_at DESC, id DESC
        """
    params: list[object] = [device_id]
    if limit is not None:
        query += " LIMIT ? OFFSET ?"
        params.extend([limit, offset])
    async with database.execute(query, tuple(params)) as cursor:
        rows = await cursor.fetchall()
    return [_download_job_from_row(row) for row in rows]


async def count_download_jobs(
    database: aiosqlite.Connection,
    device_id: str,
) -> int:
    """Count one device's conversion jobs."""
    async with database.execute(
        "SELECT COUNT(*) FROM download_jobs WHERE device_id = ?",
        (device_id,),
    ) as cursor:
        row = await cursor.fetchone()
    return int(row[0]) if row is not None else 0


async def find_active_download_job(
    database: aiosqlite.Connection,
    dedup_key: str,
) -> DownloadJob | None:
    """Find a queued, converting or ready job for a dedup key."""
    async with database.execute(
        f"""
        SELECT {_DOWNLOAD_JOB_COLUMNS}
        FROM download_jobs
        WHERE dedup_key = ?
          AND status IN ({_status_placeholders(DOWNLOAD_ACTIVE_STATUSES)})
        ORDER BY created_at DESC, id DESC
        LIMIT 1
        """,
        (dedup_key, *DOWNLOAD_ACTIVE_STATUSES),
    ) as cursor:
        row = await cursor.fetchone()
    if row is None:
        return None
    return _download_job_from_row(row)


async def count_pending_download_jobs(
    database: aiosqlite.Connection,
    device_id: str,
) -> int:
    """Count one device's queued or converting jobs."""
    async with database.execute(
        f"""
        SELECT COUNT(*)
        FROM download_jobs
        WHERE device_id = ?
          AND status IN ({_status_placeholders(DOWNLOAD_PENDING_STATUSES)})
        """,
        (device_id, *DOWNLOAD_PENDING_STATUSES),
    ) as cursor:
        row = await cursor.fetchone()
    return int(row[0]) if row is not None else 0


async def count_queued_download_jobs(database: aiosqlite.Connection) -> int:
    """Count jobs waiting for a conversion slot."""
    async with database.execute(
        "SELECT COUNT(*) FROM download_jobs WHERE status = 'queued'"
    ) as cursor:
        row = await cursor.fetchone()
    return int(row[0]) if row is not None else 0


async def mark_download_job_converting(
    database: aiosqlite.Connection,
    job_id: str,
    now: int,
) -> None:
    """Move a job from queued to converting."""
    await database.execute(
        """
        UPDATE download_jobs
        SET status = 'converting', progress = 0.0, updated_at = ?
        WHERE id = ?
        """,
        (now, job_id),
    )
    await database.commit()


async def update_download_job_progress(
    database: aiosqlite.Connection,
    job_id: str,
    progress: float,
    now: int,
) -> None:
    """Record conversion progress as a 0.0-1.0 fraction."""
    await database.execute(
        "UPDATE download_jobs SET progress = ?, updated_at = ? WHERE id = ?",
        (progress, now, job_id),
    )
    await database.commit()


async def mark_download_job_ready(
    database: aiosqlite.Connection,
    job_id: str,
    *,
    output_path: str,
    extension: str,
    size_bytes: int,
    ready_at: int,
    expires_at: int,
) -> None:
    """Mark a job ready with its finished artifact metadata."""
    await database.execute(
        """
        UPDATE download_jobs
        SET status = 'ready', progress = 1.0, output_path = ?, extension = ?,
            size_bytes = ?, ready_at = ?, expires_at = ?, updated_at = ?,
            error_code = NULL, error_message = NULL
        WHERE id = ?
        """,
        (output_path, extension, size_bytes, ready_at, expires_at, ready_at, job_id),
    )
    await database.commit()


async def mark_download_job_failed(
    database: aiosqlite.Connection,
    job_id: str,
    *,
    error_code: str,
    error_message: str,
    now: int,
) -> None:
    """Mark a job failed and drop any partial output reference."""
    await database.execute(
        """
        UPDATE download_jobs
        SET status = 'failed', progress = NULL, error_code = ?,
            error_message = ?, output_path = NULL, size_bytes = NULL, updated_at = ?
        WHERE id = ?
        """,
        (error_code, error_message, now, job_id),
    )
    await database.commit()


async def mark_download_job_canceled(
    database: aiosqlite.Connection,
    job_id: str,
    now: int,
) -> None:
    """Mark a job canceled and drop any partial output reference."""
    await database.execute(
        """
        UPDATE download_jobs
        SET status = 'canceled', progress = NULL, output_path = NULL,
            size_bytes = NULL, updated_at = ?
        WHERE id = ?
        """,
        (now, job_id),
    )
    await database.commit()


async def acknowledge_download_job(
    database: aiosqlite.Connection,
    job_id: str,
    *,
    acked_at: int,
    expires_at: int,
) -> bool:
    """Acknowledge a ready job, moving its expiry to the earlier bound."""
    async with database.execute(
        """
        UPDATE download_jobs
        SET acked_at = COALESCE(acked_at, ?),
            expires_at = MIN(COALESCE(expires_at, ?), ?),
            updated_at = ?
        WHERE id = ? AND status = 'ready'
        """,
        (acked_at, expires_at, expires_at, acked_at, job_id),
    ) as cursor:
        await database.commit()
        return cursor.rowcount > 0


async def delete_download_job(
    database: aiosqlite.Connection,
    job_id: str,
) -> bool:
    """Delete one conversion job record."""
    async with database.execute(
        "DELETE FROM download_jobs WHERE id = ?",
        (job_id,),
    ) as cursor:
        await database.commit()
        return cursor.rowcount > 0


async def expire_due_download_jobs(
    database: aiosqlite.Connection,
    now: int,
) -> list[DownloadJob]:
    """Mark ready jobs past their expiry and return their old metadata."""
    async with database.execute(
        f"""
        SELECT {_DOWNLOAD_JOB_COLUMNS}
        FROM download_jobs
        WHERE status = 'ready' AND expires_at IS NOT NULL AND expires_at <= ?
        """,
        (now,),
    ) as cursor:
        rows = await cursor.fetchall()
    jobs = [_download_job_from_row(row) for row in rows]
    if not jobs:
        return []
    placeholders = ", ".join("?" for _ in jobs)
    await database.execute(
        f"""
        UPDATE download_jobs
        SET status = 'expired', output_path = NULL, updated_at = ?
        WHERE id IN ({placeholders})
        """,
        (now, *(job.id for job in jobs)),
    )
    await database.commit()
    return jobs


async def recover_interrupted_download_jobs(
    database: aiosqlite.Connection,
    now: int,
) -> list[DownloadJob]:
    """Fail jobs that were queued or converting when the server stopped."""
    async with database.execute(
        f"""
        SELECT {_DOWNLOAD_JOB_COLUMNS}
        FROM download_jobs
        WHERE status IN ({_status_placeholders(DOWNLOAD_PENDING_STATUSES)})
        """,
        tuple(DOWNLOAD_PENDING_STATUSES),
    ) as cursor:
        rows = await cursor.fetchall()
    jobs = [_download_job_from_row(row) for row in rows]
    if not jobs:
        return []
    placeholders = ", ".join("?" for _ in jobs)
    await database.execute(
        f"""
        UPDATE download_jobs
        SET status = 'failed', progress = NULL, error_code = 'SERVER_RESTART',
            error_message = 'Server restarted during conversion',
            output_path = NULL, size_bytes = NULL, updated_at = ?
        WHERE id IN ({placeholders})
        """,
        (now, *(job.id for job in jobs)),
    )
    await database.commit()
    return jobs


async def list_download_output_paths(
    database: aiosqlite.Connection,
) -> list[str]:
    """List every artifact path still referenced by a job."""
    async with database.execute(
        "SELECT output_path FROM download_jobs WHERE output_path IS NOT NULL"
    ) as cursor:
        rows = await cursor.fetchall()
    return [str(row[0]) for row in rows]


async def list_ready_download_jobs(
    database: aiosqlite.Connection,
) -> list[DownloadJob]:
    """List ready jobs that still reference an artifact path."""
    async with database.execute(
        f"""
        SELECT {_DOWNLOAD_JOB_COLUMNS}
        FROM download_jobs
        WHERE status = 'ready' AND output_path IS NOT NULL
        """
    ) as cursor:
        rows = await cursor.fetchall()
    return [_download_job_from_row(row) for row in rows]


async def expire_download_jobs(
    database: aiosqlite.Connection,
    job_ids: Sequence[str],
    now: int,
) -> None:
    """Mark specific jobs expired and drop their artifact references."""
    if not job_ids:
        return
    placeholders = ", ".join("?" for _ in job_ids)
    await database.execute(
        f"""
        UPDATE download_jobs
        SET status = 'expired', output_path = NULL, updated_at = ?
        WHERE id IN ({placeholders})
        """,
        (now, *job_ids),
    )
    await database.commit()
