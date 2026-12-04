"""Tests for the configured source listing endpoint."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from support import authed_client_for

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
            network=NetworkConfig(),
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
    assert response.json() == [{"id": "films", "name": "Films", "read_only": True}]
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

    async with _unauth_client_for(app) as client:
        response = await client.get("/api/v1/sources")

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_browse_source_returns_opaque_items_with_logical_paths(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"video")
    (source_path / "collection").mkdir()
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )

    async with _client_for(app) as client:
        response = await client.get("/api/v1/sources/films/browse")

    assert response.status_code == 200
    body = response.json()
    assert body["path"] == "/films"
    assert body["parent_path"] == "/"
    assert body["source_id"] == "films"
    assert len(body["directory_id"]) == 64
    assert [item["name"] for item in body["items"]] == ["clip.mp4", "collection"]
    assert [item["path"] for item in body["items"]] == [
        "/films/clip.mp4",
        "/films/collection",
    ]
    assert [item["kind"] for item in body["items"]] == ["video", "folder"]
    assert all(len(item["id"]) == 64 for item in body["items"])
    assert str(source_path) not in response.text


@pytest.mark.asyncio
async def test_browse_source_returns_not_found_for_unknown_source(
    tmp_path: Path,
) -> None:
    app = create_app(
        AppConfig(network=NetworkConfig()),
        database_path=tmp_path / "database.db",
    )

    async with _client_for(app) as client:
        response = await client.get("/api/v1/sources/missing/browse")

    assert response.status_code == 404
    assert str(tmp_path) not in response.text


@pytest.mark.asyncio
async def test_browse_directory_supports_nested_navigation(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    nested_path = source_path / "collection"
    nested_path.mkdir(parents=True)
    (nested_path / "clip.mp4").write_bytes(b"video")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )

    async with _client_for(app) as client:
        root_response = await client.get("/api/v1/sources/films/browse")
        directory_id = root_response.json()["items"][0]["id"]
        response = await client.get(f"/api/v1/browse/{directory_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["path"] == "/films/collection"
    assert body["parent_path"] == "/films"
    assert body["source_id"] == "films"
    assert body["directory_id"] == directory_id
    assert [item["name"] for item in body["items"]] == ["clip.mp4"]
    assert body["items"][0]["path"] == "/films/collection/clip.mp4"
    assert body["items"][0]["kind"] == "video"
    assert str(source_path) not in response.text


@pytest.mark.asyncio
async def test_browse_directory_rejects_unknown_identifier(tmp_path: Path) -> None:
    app = create_app(
        AppConfig(network=NetworkConfig()),
        database_path=tmp_path / "database.db",
    )

    async with _client_for(app) as client:
        response = await client.get("/api/v1/browse/not-an-id")

    assert response.status_code == 404
    assert str(tmp_path) not in response.text


@pytest.mark.asyncio
async def test_browse_path_lists_sources_at_root(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )

    async with _client_for(app) as client:
        source_root = await client.get("/api/v1/sources/films/browse")
        root_directory_id = source_root.json()["directory_id"]
        response = await client.get("/api/v1/browse", params={"path": "/"})
        root_browse = await client.get(f"/api/v1/browse/{root_directory_id}")

    assert source_root.status_code == 200
    assert root_browse.status_code == 200
    assert root_browse.json()["directory_id"] == root_directory_id
    assert response.status_code == 200
    assert response.json() == {
        "path": "/",
        "parent_path": None,
        "source_id": None,
        "directory_id": None,
        "items": [
            {
                "id": root_directory_id,
                "name": "Films",
                "path": "/films",
                "kind": "folder",
                "size_bytes": None,
                "modified_at": None,
            }
        ],
        "total": 1,
        "offset": 0,
        "limit": 200,
        "has_more": False,
    }
    assert str(source_path) not in response.text


@pytest.mark.asyncio
async def test_browse_path_lists_source_contents_and_supports_navigation(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "media"
    collection_path = source_path / "collection"
    collection_path.mkdir(parents=True)
    (source_path / "clip.mp4").write_bytes(b"video")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )

    async with _client_for(app) as client:
        source_response = await client.get(
            "/api/v1/browse",
            params={"path": "/films"},
        )
        nested_response = await client.get(
            "/api/v1/browse",
            params={"path": "/films/collection"},
        )

    assert source_response.status_code == 200
    source_body = source_response.json()
    assert source_body["limit"] == 200
    assert source_body["path"] == "/films"
    assert source_body["parent_path"] == "/"
    assert source_body["source_id"] == "films"
    assert len(source_body["directory_id"]) == 64
    assert [item["name"] for item in source_body["items"]] == ["clip.mp4", "collection"]
    assert source_body["items"][0]["kind"] == "video"
    assert source_body["items"][0]["path"] == "/films/clip.mp4"
    assert source_body["items"][1]["kind"] == "folder"
    assert source_body["items"][1]["path"] == "/films/collection"
    assert all(len(item["id"]) == 64 for item in source_body["items"])
    assert str(source_path) not in source_response.text

    assert nested_response.status_code == 200
    nested_body = nested_response.json()
    assert nested_body["limit"] == 200
    assert nested_body["path"] == "/films/collection"
    assert nested_body["parent_path"] == "/films"
    assert nested_body["source_id"] == "films"
    assert len(nested_body["directory_id"]) == 64
    assert nested_body["items"] == []


@pytest.mark.asyncio
async def test_browse_path_rejects_unknown_source_and_traversal(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )

    async with _client_for(app) as client:
        unknown_response = await client.get(
            "/api/v1/browse",
            params={"path": "/missing"},
        )
        traversal_response = await client.get(
            "/api/v1/browse",
            params={"path": "/films/../outside"},
        )

    assert unknown_response.status_code == 404
    assert traversal_response.status_code == 403
    assert str(tmp_path) not in unknown_response.text
    assert str(tmp_path) not in traversal_response.text


@pytest.mark.asyncio
async def test_browse_path_requires_pairing_when_configured(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    app = create_app(
        AppConfig(
            network=NetworkConfig(require_pairing=True),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )

    async with _unauth_client_for(app) as client:
        response = await client.get("/api/v1/browse", params={"path": "/"})

    assert response.status_code == 401


@asynccontextmanager
async def _client_for(app: FastAPI) -> AsyncGenerator[httpx.AsyncClient, None]:
    async with authed_client_for(app) as client:
        yield client


@asynccontextmanager
async def _unauth_client_for(
    app: FastAPI,
) -> AsyncGenerator[httpx.AsyncClient, None]:
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            yield client
