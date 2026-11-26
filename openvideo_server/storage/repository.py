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
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"openvideo:playback-history:{media_id}:{device_id or 'global'}",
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
    device_id: str | None = None,
    *,
    global_only: bool = False,
) -> list[PlaybackHistoryEntry]:
    """List playback progress records, most recently updated first.

    With no filters every device's records are returned. Passing device_id
    restricts the listing to that device; global_only restricts it to records
    written without an authenticated device.
    """
    query = """
        SELECT media_id, position_seconds, duration_seconds, completed, updated_at
        FROM playback_history
    """
    parameters: tuple[object, ...] = ()
    if global_only:
        query += " WHERE device_id IS NULL"
    elif device_id is not None:
        query += " WHERE device_id = ?"
        parameters = (device_id,)
    query += " ORDER BY updated_at DESC, media_id ASC"

    async with database.execute(query, parameters) as cursor:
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


async def get_playback_progress(
    database: aiosqlite.Connection,
    media_id: str,
    device_id: str | None = None,
) -> PlaybackHistoryEntry | None:
    """Return one device's most recent progress for a media identifier."""
    history_id = str(
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"openvideo:playback-history:{media_id}:{device_id or 'global'}",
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
            f"openvideo:playback-history:{media_id}:{device_id or 'global'}",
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
    device_id: str | None = None,
    *,
    global_only: bool = False,
) -> int:
    """Delete playback progress records in a device or global scope."""
    if global_only:
        query = "DELETE FROM playback_history WHERE device_id IS NULL"
        parameters: tuple[object, ...] = ()
    elif device_id is not None:
        query = "DELETE FROM playback_history WHERE device_id = ?"
        parameters = (device_id,)
    else:
        query = "DELETE FROM playback_history"
        parameters = ()
    async with database.execute(query, parameters) as cursor:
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
