"""Tests for paired-device authentication caching."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from openvideo_server.api import dependencies


@pytest.mark.asyncio
async def test_auth_dependency_caches_device_lookups(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = SimpleNamespace(
        id="device-1",
        device_name="Living Room",
        last_seen_at=1_000,
    )
    lookup = AsyncMock(return_value=device)
    touch = AsyncMock(return_value=None)
    monkeypatch.setattr(dependencies, "get_device_by_token_hash", lookup)
    monkeypatch.setattr(dependencies, "touch_device_last_seen", touch)
    monkeypatch.setattr(dependencies, "connect_database", _fake_connect)

    now = [1_000.0]
    dependency = dependencies.create_auth_dependency(
        "unused.db",
        require_pairing=True,
        clock=lambda: now[0],
    )

    first = await dependency(authorization="Bearer token")
    second = await dependency(authorization="Bearer token")

    assert first == second
    assert lookup.await_count == 1
    assert touch.await_count == 0

    now[0] += 61
    await dependency(authorization="Bearer token")

    assert lookup.await_count == 2
    assert touch.await_count == 1


@pytest.mark.asyncio
async def test_auth_dependency_rejects_unknown_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        dependencies,
        "get_device_by_token_hash",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(dependencies, "connect_database", _fake_connect)
    dependency = dependencies.create_auth_dependency(
        "unused.db",
        require_pairing=True,
    )

    with pytest.raises(HTTPException):
        await dependency(authorization="Bearer unknown")


@asynccontextmanager
async def _fake_connect(_database_path: Any):
    yield object()
