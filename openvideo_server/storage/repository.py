"""Parameterized playback-history queries."""

import uuid

import aiosqlite


async def upsert_playback_progress(
    database: aiosqlite.Connection,
    media_id: str,
    position_seconds: float,
    duration_seconds: float,
    completed: bool,
    updated_at: int,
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
        VALUES (?, ?, NULL, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            position_seconds = excluded.position_seconds,
            duration_seconds = excluded.duration_seconds,
            completed = excluded.completed,
            updated_at = excluded.updated_at
        """,
        (
            history_id,
            media_id,
            position_seconds,
            duration_seconds,
            int(completed),
            updated_at,
        ),
    ):
        pass
    await database.commit()
