"""Cancellation must not strand SQLite workers at event-loop shutdown."""

import asyncio
from unittest.mock import patch

import aiosqlite
import pytest

from lumabadger_server.storage.db import connect_database


@pytest.mark.parametrize("phase", ["open", "close"])
async def test_cancellation_drains_database_worker(phase: str) -> None:
    started = asyncio.Event()
    resume = asyncio.Event()
    closed = asyncio.Event()
    connection = aiosqlite.connect(":memory:")

    async def pause() -> None:
        started.set()
        await resume.wait()

    async def opening() -> aiosqlite.Connection:
        if phase == "open":
            await pause()
        return await connection

    close = connection.close

    async def closing() -> None:
        if phase == "close":
            await pause()
        await close()
        closed.set()

    async def use_database() -> None:
        async with connect_database(":memory:"):
            pass

    with (
        patch("aiosqlite.connect", return_value=opening()),
        patch.object(connection, "close", closing),
    ):
        task = asyncio.create_task(use_database())
        try:
            await asyncio.wait_for(started.wait(), timeout=2)
            task.cancel()
            resume.set()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert closed.is_set()
        finally:
            resume.set()
            await close()
