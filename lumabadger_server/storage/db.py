"""SQLite database initialization."""

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite

from lumabadger_server import runtime
from lumabadger_server.storage.migrations import INITIAL_SCHEMA

logger = logging.getLogger(__name__)


def default_database_path() -> Path:
    """Return the standard macOS application-support database path."""
    return runtime.database_path()


@asynccontextmanager
async def connect_database(
    database_path: str | Path,
) -> AsyncGenerator[aiosqlite.Connection, None]:
    """Open a configured SQLite connection."""
    raw_path = str(database_path)
    if raw_path == ":memory:" or raw_path.startswith("file:"):
        path = raw_path
    else:
        resolved_path = Path(raw_path).expanduser()
        resolved_path.parent.mkdir(parents=True, exist_ok=True)
        path = str(resolved_path)

    # aiosqlite starts a thread before its first await. Let open and close
    # finish even if a conversion is canceled midway through either operation.
    opening = asyncio.ensure_future(
        aiosqlite.connect(path, uri=raw_path.startswith("file:"))
    )
    try:
        database = await asyncio.shield(opening)
    except asyncio.CancelledError:
        database = await opening
        await database.close()
        raise
    try:
        async with database.execute("PRAGMA foreign_keys = ON"):
            pass
        yield database
    finally:
        closing = asyncio.create_task(database.close())
        try:
            await asyncio.shield(closing)
        except asyncio.CancelledError:
            await closing
            raise


async def _migrate_download_jobs_size_bytes(
    database: aiosqlite.Connection,
) -> None:
    """Rename the legacy download_jobs.bytes column in place."""
    async with database.execute("PRAGMA table_info(download_jobs)") as cursor:
        columns = {str(row[1]) for row in await cursor.fetchall()}
    if "bytes" in columns and "size_bytes" not in columns:
        await database.execute(
            "ALTER TABLE download_jobs RENAME COLUMN bytes TO size_bytes"
        )
        logger.info("Renamed download_jobs.bytes to download_jobs.size_bytes")


async def initialize_database(database_path: str | Path) -> None:
    """Create the database schema and enable SQLite's persistent WAL mode."""
    async with connect_database(database_path) as database:
        async with database.execute("PRAGMA journal_mode = WAL"):
            pass
        await database.executescript(INITIAL_SCHEMA)
        await _migrate_download_jobs_size_bytes(database)
        await database.commit()
    logger.info("Database schema ready at %s", database_path)
