"""Shared helpers for unit tests that act as a paired device."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx2 as httpx
from fastapi import FastAPI

from lumabadger_server.core.security import hash_client_token
from lumabadger_server.storage.db import connect_database
from lumabadger_server.storage.repository import (
    create_paired_device,
    get_device_by_token_hash,
)

TEST_DEVICE_ID = "test-device"
TEST_DEVICE_NAME = "Test Device"
TEST_CLIENT_TOKEN = "test-client-token"
TEST_AUTH_HEADERS = {"Authorization": f"Bearer {TEST_CLIENT_TOKEN}"}


async def ensure_test_device(database_path: str | Path) -> None:
    """Insert the shared test device if the database does not already have it."""
    token_hash = hash_client_token(TEST_CLIENT_TOKEN)
    async with connect_database(database_path) as database:
        if await get_device_by_token_hash(database, token_hash) is not None:
            return
        await create_paired_device(
            database,
            device_id=TEST_DEVICE_ID,
            device_name=TEST_DEVICE_NAME,
            client_token_hash=token_hash,
            paired_at=0,
        )


@asynccontextmanager
async def authed_client_for(
    app: FastAPI,
    *,
    client_address: tuple[str, int] = ("127.0.0.1", 40000),
) -> AsyncGenerator[httpx.AsyncClient, None]:
    """Run the app lifespan, pair a test device, and send its bearer token."""
    async with app.router.lifespan_context(app):
        await ensure_test_device(app.state.database_path)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=client_address),
            base_url="http://test",
            headers=TEST_AUTH_HEADERS,
        ) as client:
            yield client
