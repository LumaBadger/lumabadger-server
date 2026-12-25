"""Tests for the authenticated server endpoints route."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx2 as httpx
import pytest
from fastapi import FastAPI

from lumabadger_server.api import routes_server
from lumabadger_server.config import AppConfig, NetworkConfig, ServerConfig
from lumabadger_server.discovery.bonjour import BonjourAdvertiser, server_id_for
from lumabadger_server.main import create_app

LOOPBACK_CLIENT = ("127.0.0.1", 40000)


def _make_app(tmp_path: Path, *, config: AppConfig | None = None) -> FastAPI:
    return create_app(
        config or AppConfig(),
        database_path=tmp_path / "database.db",
    )


@asynccontextmanager
async def _client_for(app: FastAPI) -> AsyncGenerator[httpx.AsyncClient, None]:
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=LOOPBACK_CLIENT),
            base_url="http://test",
        ) as client:
            yield client


async def _paired_headers(client: httpx.AsyncClient) -> dict[str, str]:
    pin_response = await client.post("/api/v1/auth/pin")
    assert pin_response.status_code == 200
    pin = pin_response.json()["pin"]
    response = await client.post(
        "/api/v1/auth/pair",
        json={"device_name": "Test iPad", "pin": pin},
    )
    assert response.status_code == 201
    return {"Authorization": f"Bearer {response.json()['client_token']}"}


@pytest.mark.asyncio
async def test_endpoints_require_bearer_token(tmp_path: Path) -> None:
    app = _make_app(tmp_path)

    async with _client_for(app) as client:
        missing = await client.get("/api/v1/server/endpoints")
        invalid = await client.get(
            "/api/v1/server/endpoints",
            headers={"Authorization": "Bearer not-a-real-token"},
        )

    assert missing.status_code == 401
    assert missing.headers["www-authenticate"] == "Bearer"
    assert invalid.status_code == 401


@pytest.mark.asyncio
async def test_pairing_responses_match_server_identity(
    tmp_path: Path,
) -> None:
    server_name = "Living Room"
    app = _make_app(
        tmp_path,
        config=AppConfig(server=ServerConfig(name=server_name)),
    )

    async with _client_for(app) as client:
        info_response = await client.get("/api/v1/server/info")
        pin_response = await client.post("/api/v1/auth/pin")
        pair_response = await client.post(
            "/api/v1/auth/pair",
            json={"device_name": "Test iPad", "pin": pin_response.json()["pin"]},
        )
        endpoints_response = await client.get(
            "/api/v1/server/endpoints",
            headers={"Authorization": f"Bearer {pair_response.json()['client_token']}"},
        )

    expected_server_id = server_id_for(server_name)
    advertiser = BonjourAdvertiser(
        name=server_name,
        port=8080,
        requires_auth=True,
        version="test",
    )
    assert info_response.status_code == 200
    assert pin_response.status_code == 200
    assert pair_response.status_code == 201
    assert endpoints_response.status_code == 200
    assert {
        info_response.json()["server_id"],
        pin_response.json()["server_id"],
        pair_response.json()["server_id"],
        endpoints_response.json()["server_id"],
        advertiser.txt_records()["server_id"],
    } == {expected_server_id}


@pytest.mark.asyncio
async def test_endpoints_lists_external_bonjour_and_lan(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(routes_server, "local_hostname", lambda: "mac-mini.local.")
    monkeypatch.setattr(routes_server, "local_ipv4_addresses", lambda: ["192.168.1.20"])
    app = _make_app(
        tmp_path,
        config=AppConfig(
            server=ServerConfig(name="Living Room", port=8888),
            network=NetworkConfig(
                local_discovery=True,
                advertised_urls=[
                    "https://media.example.com:8443",
                    "https://media.ddns.net/lumabadger",
                ],
            ),
        ),
    )

    async with _client_for(app) as client:
        headers = await _paired_headers(client)
        response = await client.get("/api/v1/server/endpoints", headers=headers)

    assert response.status_code == 200
    assert response.json() == {
        "server_id": server_id_for("Living Room"),
        "endpoints": [
            {
                "url": "https://media.example.com:8443",
                "kind": "external",
                "label": "media.example.com",
            },
            {
                "url": "https://media.ddns.net/lumabadger",
                "kind": "external",
                "label": "media.ddns.net",
            },
            {
                "url": "http://mac-mini.local:8888",
                "kind": "bonjour",
                "label": "Bonjour",
            },
            {
                "url": "http://192.168.1.20:8888",
                "kind": "lan",
                "label": "Home LAN",
            },
        ],
    }


@pytest.mark.asyncio
async def test_endpoints_lists_every_physical_address(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(routes_server, "local_hostname", lambda: "mac-mini.local.")
    monkeypatch.setattr(
        routes_server,
        "local_ipv4_addresses",
        lambda: ["192.168.144.5", "192.168.144.62"],
    )
    app = _make_app(
        tmp_path,
        config=AppConfig(
            server=ServerConfig(name="Living Room", port=8888),
            network=NetworkConfig(local_discovery=True),
        ),
    )

    async with _client_for(app) as client:
        headers = await _paired_headers(client)
        response = await client.get("/api/v1/server/endpoints", headers=headers)

    assert response.status_code == 200
    assert response.json()["endpoints"] == [
        {
            "url": "http://mac-mini.local:8888",
            "kind": "bonjour",
            "label": "Bonjour",
        },
        {
            "url": "http://192.168.144.5:8888",
            "kind": "lan",
            "label": "Home LAN",
        },
        {
            "url": "http://192.168.144.62:8888",
            "kind": "lan",
            "label": "Home LAN",
        },
    ]


@pytest.mark.asyncio
async def test_endpoints_skip_local_addresses_when_bound_to_loopback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(routes_server, "local_hostname", lambda: "mac-mini.local.")
    monkeypatch.setattr(routes_server, "local_ipv4_addresses", lambda: ["192.168.1.20"])
    app = _make_app(
        tmp_path,
        config=AppConfig(
            server=ServerConfig(bind_address="127.0.0.1"),
            network=NetworkConfig(
                advertised_urls=["https://media.example.com"],
            ),
        ),
    )

    async with _client_for(app) as client:
        headers = await _paired_headers(client)
        response = await client.get("/api/v1/server/endpoints", headers=headers)

    assert response.status_code == 200
    assert response.json()["endpoints"] == [
        {
            "url": "https://media.example.com",
            "kind": "external",
            "label": "media.example.com",
        }
    ]


@pytest.mark.asyncio
async def test_endpoints_omit_bonjour_when_local_discovery_is_disabled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(routes_server, "local_hostname", lambda: "mac-mini.local.")
    monkeypatch.setattr(routes_server, "local_ipv4_addresses", lambda: ["192.168.1.20"])
    app = _make_app(
        tmp_path,
        config=AppConfig(
            network=NetworkConfig(local_discovery=False),
        ),
    )

    async with _client_for(app) as client:
        headers = await _paired_headers(client)
        response = await client.get("/api/v1/server/endpoints", headers=headers)

    assert response.status_code == 200
    assert response.json()["endpoints"] == [
        {
            "url": "http://192.168.1.20:8080",
            "kind": "lan",
            "label": "Home LAN",
        }
    ]


@pytest.mark.asyncio
async def test_endpoints_omit_lan_when_no_address_is_available(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(routes_server, "local_hostname", lambda: "mac-mini.local.")
    monkeypatch.setattr(routes_server, "local_ipv4_addresses", lambda: [])
    app = _make_app(tmp_path)

    async with _client_for(app) as client:
        headers = await _paired_headers(client)
        response = await client.get("/api/v1/server/endpoints", headers=headers)

    assert response.status_code == 200
    assert response.json()["endpoints"] == [
        {
            "url": "http://mac-mini.local:8080",
            "kind": "bonjour",
            "label": "Bonjour",
        }
    ]
