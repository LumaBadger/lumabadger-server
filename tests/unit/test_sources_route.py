"""Tests for the configured source listing endpoint."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from openvideo_server.config import AppConfig, NetworkConfig, SourceConfig
from openvideo_server.main import create_app


@pytest.mark.asyncio
async def test_list_sources_returns_only_enabled_ids_and_names(tmp_path: Path) -> None:
    enabled_source = tmp_path / "enabled"
    disabled_source = tmp_path / "disabled"
    enabled_source.mkdir()
    disabled_source.mkdir()
    app = create_app(
        AppConfig(
            network=NetworkConfig(require_pairing=False),
            sources=[
                SourceConfig(
                    id="films",
                    name="Films",
                    path=enabled_source,
                    enabled=True,
                ),
                SourceConfig(
                    id="archive",
                    name="Archive",
                    path=disabled_source,
                    enabled=False,
                ),
            ],
        ),
        database_path=tmp_path / "database.db",
    )

    async with _client_for(app) as client:
        response = await client.get("/api/v1/sources")

    assert response.status_code == 200
    assert response.json() == [{"id": "films", "name": "Films"}]
    assert str(enabled_source) not in response.text


@pytest.mark.asyncio
async def test_list_sources_requires_pairing_when_configured(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    app = create_app(
        AppConfig(
            network=NetworkConfig(require_pairing=True),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )

    async with _client_for(app) as client:
        response = await client.get("/api/v1/sources")

    assert response.status_code == 403


@asynccontextmanager
async def _client_for(app: FastAPI) -> AsyncGenerator[httpx.AsyncClient, None]:
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            yield client
