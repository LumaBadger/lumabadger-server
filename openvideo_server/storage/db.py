"""SQLite database initialization."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite

from openvideo_server.storage.migrations import INITIAL_SCHEMA


def default_database_path() -> Path:
    """Return the standard macOS application-support database path."""
    return Path.home() / "Library/Application Support/OpenVideo/database/openvideo.db"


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

    async with aiosqlite.connect(path, uri=raw_path.startswith("file:")) as database:
        async with database.execute("PRAGMA journal_mode = WAL"):
            pass
        async with database.execute("PRAGMA foreign_keys = ON"):
            pass
        yield database


async def initialize_database(database_path: str | Path) -> None:
    """Create the database schema and enable SQLite's required pragmas."""
    async with connect_database(database_path) as database:
        await database.executescript(INITIAL_SCHEMA)
        await database.commit()
