"""Tests for pairing, bearer authentication, and device management."""

import logging
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx2 as httpx
import pytest
from fastapi import FastAPI

from lumabadger_server.config import (
    AppConfig,
    NetworkConfig,
    PairingConfig,
    SourceConfig,
)
from lumabadger_server.core.security import hash_client_token
from lumabadger_server.discovery.bonjour import server_id_for
from lumabadger_server.main import create_app
from lumabadger_server.storage.db import connect_database

LOOPBACK_CLIENT = ("127.0.0.1", 40000)
REMOTE_CLIENT = ("203.0.113.5", 40000)


def _make_app(tmp_path: Path) -> tuple[FastAPI, Path]:
    source_path = tmp_path / "media"
    source_path.mkdir(exist_ok=True)
    (source_path / "clip.mp4").write_bytes(b"video")
    database_path = tmp_path / "database.db"
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=database_path,
    )
    return app, database_path


@asynccontextmanager
async def _client_for(
    app: FastAPI,
    *,
    client_address: tuple[str, int] = LOOPBACK_CLIENT,
) -> AsyncGenerator[httpx.AsyncClient, None]:
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=client_address),
            base_url="http://test",
        ) as client:
            yield client


async def _pair(
    client: httpx.AsyncClient,
    *,
    device_name: str = "Living Room iPad",
) -> dict[str, Any]:
    pin_response = await client.post("/api/v1/auth/pin")
    assert pin_response.status_code == 200
    pin = pin_response.json()["pin"]
    response = await client.post(
        "/api/v1/auth/pair",
        json={"device_name": device_name, "pin": pin},
    )
    assert response.status_code == 201
    return response.json()


@pytest.mark.asyncio
async def test_configured_pairing_ttl_and_uses_are_applied(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir(exist_ok=True)
    (source_path / "clip.mp4").write_bytes(b"video")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            pairing=PairingConfig(pin_ttl_seconds=3600, pin_max_uses=2),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )

    async with _client_for(app) as client:
        pin_response = await client.post("/api/v1/auth/pin")

        assert pin_response.status_code == 200
        body = pin_response.json()
        assert body["expires_in_seconds"] == 3600
        pin = body["pin"]
        first = await client.post(
            "/api/v1/auth/pair",
            json={"device_name": "First iPad", "pin": pin},
        )
        second = await client.post(
            "/api/v1/auth/pair",
            json={"device_name": "Second iPad", "pin": pin},
        )
        third = await client.post(
            "/api/v1/auth/pair",
            json={"device_name": "Third iPad", "pin": pin},
        )

    assert first.status_code == 201
    assert second.status_code == 201
    assert third.status_code == 401


@pytest.mark.asyncio
async def test_pin_endpoint_rejects_non_loopback_clients(tmp_path: Path) -> None:
    app, _ = _make_app(tmp_path)

    async with _client_for(app, client_address=REMOTE_CLIENT) as client:
        response = await client.post("/api/v1/auth/pin")
        info = await client.get("/api/v1/server/info")

    assert response.status_code == 403
    assert info.json()["pairing_available"] is False


@pytest.mark.asyncio
async def test_pin_endpoint_accepts_ipv6_loopback(tmp_path: Path) -> None:
    app, _ = _make_app(tmp_path)

    async with _client_for(app, client_address=("::1", 40000)) as client:
        response = await client.post("/api/v1/auth/pin")

    assert response.status_code == 200


@pytest.mark.asyncio
async def test_pairing_page_route_is_removed(tmp_path: Path) -> None:
    app, _ = _make_app(tmp_path)

    async with _client_for(app) as client:
        response = await client.get("/pair")

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_issue_pin_returns_six_digit_pin_and_reports_availability(
    tmp_path: Path,
) -> None:
    app, _ = _make_app(tmp_path)

    async with _client_for(app) as client:
        response = await client.post("/api/v1/auth/pin")
        info = await client.get("/api/v1/server/info")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "server_id",
        "pin",
        "expires_at",
        "expires_in_seconds",
    }
    assert body["server_id"] == info.json()["server_id"]
    assert body["server_id"] == server_id_for("LumaBadger Server")
    assert len(body["pin"]) == 6
    assert body["pin"].isdigit()
    assert 0 < body["expires_in_seconds"] <= 300
    assert info.json()["pairing_available"] is True


@pytest.mark.asyncio
async def test_issuing_pin_is_logged_without_the_pin(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app, _ = _make_app(tmp_path)

    with caplog.at_level(logging.INFO, logger="lumabadger_server.api.routes_auth"):
        async with _client_for(app) as client:
            response = await client.post("/api/v1/auth/pin")

    pin = response.json()["pin"]
    assert "Pairing PIN issued" in caplog.text
    assert pin not in caplog.text
    assert "valid for" in caplog.text


@pytest.mark.asyncio
async def test_failed_pairing_lockout_is_scoped_to_the_requesting_client(
    tmp_path: Path,
) -> None:
    app, _ = _make_app(tmp_path)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=LOOPBACK_CLIENT),
            base_url="http://test",
        ) as host_client:
            pin_response = await host_client.post("/api/v1/auth/pin")
            pin = pin_response.json()["pin"]

        wrong_pin = f"{(int(pin) + 1) % 1_000_000:06d}"
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("203.0.113.8", 40000)),
            base_url="http://test",
        ) as attacker_client:
            for _ in range(4):
                wrong = await attacker_client.post(
                    "/api/v1/auth/pair",
                    json={"device_name": "Attacker", "pin": wrong_pin},
                )
                assert wrong.status_code == 401
            locked = await attacker_client.post(
                "/api/v1/auth/pair",
                json={"device_name": "Attacker", "pin": wrong_pin},
            )
            assert locked.status_code == 429
            assert locked.headers["retry-after"]

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("203.0.113.9", 40000)),
            base_url="http://test",
        ) as other_client:
            paired = await other_client.post(
                "/api/v1/auth/pair",
                json={"device_name": "Other Client", "pin": pin},
            )

    assert paired.status_code == 201


@pytest.mark.asyncio
async def test_pairing_requires_correct_single_use_pin(tmp_path: Path) -> None:
    app, _ = _make_app(tmp_path)

    async with _client_for(app) as client:
        no_pin = await client.post(
            "/api/v1/auth/pair",
            json={"device_name": "Tablet", "pin": "123456"},
        )
        assert no_pin.status_code == 401

        pin_response = await client.post("/api/v1/auth/pin")
        pin = pin_response.json()["pin"]

        wrong_pin = f"{(int(pin) + 1) % 1_000_000:06d}"
        wrong = await client.post(
            "/api/v1/auth/pair",
            json={"device_name": "Tablet", "pin": wrong_pin},
        )
        assert wrong.status_code == 401
        assert wrong.json()["error"] == {
            "code": "unauthorized",
            "message": "Invalid or expired pairing PIN",
            "details": None,
        }

        paired = await client.post(
            "/api/v1/auth/pair",
            json={"device_name": "  Living Room iPad  ", "pin": pin},
        )
        info = await client.get("/api/v1/server/info")
        assert paired.status_code == 201
        assert set(paired.json()) == {
            "server_id",
            "id",
            "device_name",
            "client_token",
            "paired_at",
        }
        assert paired.json()["server_id"] == info.json()["server_id"]
        assert paired.json()["device_name"] == "Living Room iPad"
        assert paired.json()["client_token"]

        reuse = await client.post(
            "/api/v1/auth/pair",
            json={"device_name": "Tablet", "pin": pin},
        )
        assert reuse.status_code == 401

        info = await client.get("/api/v1/server/info")

    assert info.json()["pairing_available"] is False


@pytest.mark.asyncio
async def test_pair_request_validates_device_name_and_pin(tmp_path: Path) -> None:
    app, _ = _make_app(tmp_path)

    async with _client_for(app) as client:
        for payload in (
            {"device_name": "   ", "pin": "123456"},
            {"device_name": "iPad", "pin": "12345"},
            {"device_name": "iPad", "pin": "1234567"},
            {"device_name": "iPad", "pin": "123456", "extra": True},
        ):
            response = await client.post("/api/v1/auth/pair", json=payload)
            assert response.status_code == 422
            body = response.json()
            assert body["error"]["code"] == "validation_error"
            assert body["error"]["message"] == "Request validation failed"
            assert isinstance(body["error"]["details"], list)


@pytest.mark.asyncio
async def test_remote_access_denied_uses_error_envelope(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    app = create_app(
        AppConfig(
            network=NetworkConfig(
                remote_access_enabled=False,
            ),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )

    async with _client_for(app, client_address=REMOTE_CLIENT) as client:
        response = await client.get("/api/v1/server/info")

    assert response.status_code == 403
    assert response.json() == {
        "error": {
            "code": "forbidden",
            "message": "Remote access is disabled",
            "details": None,
        }
    }


@pytest.mark.asyncio
async def test_bearer_token_protects_media_routes(tmp_path: Path) -> None:
    app, _ = _make_app(tmp_path)

    async with _client_for(app) as client:
        missing = await client.get("/api/v1/sources")
        assert missing.status_code == 401
        assert missing.headers["www-authenticate"] == "Bearer"
        assert missing.json()["error"]["code"] == "unauthorized"

        basic = await client.get(
            "/api/v1/sources",
            headers={"Authorization": "Basic abc"},
        )
        assert basic.status_code == 401

        invalid = await client.get(
            "/api/v1/sources",
            headers={"Authorization": "Bearer not-a-real-token"},
        )
        assert invalid.status_code == 401

        paired = await _pair(client)
        token = paired["client_token"]
        headers = {"Authorization": f"Bearer {token}"}

        authorized = await client.get("/api/v1/sources", headers=headers)
        assert authorized.status_code == 200
        assert authorized.json() == [
            {"id": "films", "name": "Films", "read_only": True}
        ]

        lowercase = await client.get(
            "/api/v1/sources",
            headers={"Authorization": f"bearer {token}"},
        )
        assert lowercase.status_code == 200


@pytest.mark.asyncio
async def test_paired_token_digest_is_stored_instead_of_raw_token(
    tmp_path: Path,
) -> None:
    app, database_path = _make_app(tmp_path)

    async with _client_for(app) as client:
        paired = await _pair(client)
        token = paired["client_token"]

        async with connect_database(database_path) as database:
            cursor = await database.execute(
                "SELECT client_token FROM paired_devices WHERE id = ?",
                (paired["id"],),
            )
            row = await cursor.fetchone()

    assert row is not None
    assert row[0] == hash_client_token(token)
    assert row[0] != token


@pytest.mark.asyncio
async def test_devices_endpoint_lists_and_revokes_paired_devices(
    tmp_path: Path,
) -> None:
    app, database_path = _make_app(tmp_path)

    async with _client_for(app) as client:
        unauthorized = await client.get("/api/v1/auth/devices")
        assert unauthorized.status_code == 401

        paired = await _pair(client)
        headers = {"Authorization": f"Bearer {paired['client_token']}"}

        listing = await client.get("/api/v1/auth/devices", headers=headers)
        assert listing.status_code == 200
        devices = listing.json()
        assert len(devices) == 1
        device = devices[0]
        assert set(device) == {"id", "device_name", "paired_at", "last_seen_at"}
        assert device["id"] == paired["id"]
        assert device["device_name"] == "Living Room iPad"
        assert device["paired_at"] == paired["paired_at"]
        assert device["last_seen_at"] >= device["paired_at"]

        assert (await client.get("/api/v1/sources", headers=headers)).status_code == 200

        missing = await client.delete(
            f"/api/v1/auth/devices/{uuid.uuid4()}",
            headers=headers,
        )
        assert missing.status_code == 404

        async with connect_database(database_path) as database:
            await database.execute(
                "INSERT INTO playback_history "
                "(id, media_id, device_id, position_seconds, duration_seconds, "
                "completed, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    "history-1",
                    "media-1",
                    paired["id"],
                    5.0,
                    10.0,
                    0,
                    paired["paired_at"],
                ),
            )
            await database.commit()

        revoked = await client.delete(
            f"/api/v1/auth/devices/{paired['id']}",
            headers=headers,
        )
        assert revoked.status_code == 204
        assert revoked.content == b""

        async with connect_database(database_path) as database:
            cursor = await database.execute(
                "SELECT COUNT(*) FROM playback_history WHERE device_id = ?",
                (paired["id"],),
            )
            history_count = await cursor.fetchone()
        assert history_count is not None
        assert history_count[0] == 0

        assert (await client.get("/api/v1/sources", headers=headers)).status_code == 401
        assert (
            await client.get("/api/v1/auth/devices", headers=headers)
        ).status_code == 401


@pytest.mark.asyncio
async def test_progress_updates_record_the_authenticated_device(
    tmp_path: Path,
) -> None:
    app, database_path = _make_app(tmp_path)
    media_id = app.state.browser.browse_source("films").entries[0].id

    async with _client_for(app) as client:
        paired = await _pair(client)
        headers = {"Authorization": f"Bearer {paired['client_token']}"}

        response = await client.put(
            f"/api/v1/history/{media_id}",
            json={"position_seconds": 10, "duration_seconds": 100},
            headers=headers,
        )
        assert response.status_code == 200

        async with connect_database(database_path) as database:
            cursor = await database.execute(
                "SELECT device_id FROM playback_history WHERE media_id = ?",
                (media_id,),
            )
            row = await cursor.fetchone()

    assert row == (paired["id"],)
