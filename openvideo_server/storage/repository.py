"""Parameterized playback-history and paired-device queries."""

import uuid
from dataclasses import dataclass

import aiosqlite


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
        uuid.uuid5(uuid.NAMESPACE_URL, f"openvideo:playback-history:{media_id}")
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
) -> list[PlaybackHistoryEntry]:
    """List all playback progress records, most recently updated first."""
    async with database.execute(
        """
        SELECT media_id, position_seconds, duration_seconds, completed, updated_at
        FROM playback_history
        ORDER BY updated_at DESC, media_id ASC
        """
    ) as cursor:
        rows = await cursor.fetchall()
    return [
        PlaybackHistoryEntry(
            media_id=row[0],
            position_seconds=row[1],
            duration_seconds=row[2],
            completed=bool(row[3]),
            updated_at=row[4],
        )
        for row in rows
    ]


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
    """Revoke a paired device, returning whether it existed."""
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
