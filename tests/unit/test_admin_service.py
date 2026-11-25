"""Tests for the local admin service."""

import asyncio
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from openvideo_server.admin.service import create_admin_app
from openvideo_server.config import load_config
from openvideo_server.core.security import PairingManager
from openvideo_server.storage.db import connect_database, initialize_database
from openvideo_server.storage.repository import create_paired_device


def _make_app(
    tmp_path: Path,
    *,
    restart_runner=None,
    restart_delay_seconds: float = 0,
):
    config_path = tmp_path / "config.yaml"
    config_path.write_text("server:\n  name: Test Server\n", encoding="utf-8")
    config = load_config(config_path)
    database_path = tmp_path / "openvideo.db"
    asyncio.run(initialize_database(database_path))
    cache_directories = [
        tmp_path / "cache" / "thumbnails",
        tmp_path / "cache" / "subtitles",
    ]
    app = create_admin_app(
        config=config,
        config_path=config_path,
        database_path=database_path,
        pairing_manager=PairingManager(),
        cache_directories=cache_directories,
        restart_runner=restart_runner or (lambda: None),
        restart_delay_seconds=restart_delay_seconds,
    )
    return app, config_path, database_path, cache_directories


def _add_device(database_path: Path, device_id: str, name: str, paired_at: int) -> None:
    async def insert() -> None:
        async with connect_database(database_path) as database:
            await create_paired_device(
                database,
                device_id=device_id,
                device_name=name,
                client_token_hash=f"hash-{device_id}",
                paired_at=paired_at,
            )

    asyncio.run(insert())


def test_status_reports_running_configuration(tmp_path: Path) -> None:
    app, config_path, database_path, _ = _make_app(tmp_path)

    with TestClient(app) as client:
        response = client.get("/admin/api/status")

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Test Server"
    assert body["config_path"] == str(config_path)
    assert body["database_path"] == str(database_path)
    assert body["paired_devices"] == 0
    assert body["restart_required"] is False


def test_settings_read_returns_effective_values(tmp_path: Path) -> None:
    app, _, _, _ = _make_app(tmp_path)

    with TestClient(app) as client:
        response = client.get("/admin/api/settings")

    body = response.json()
    assert response.status_code == 200
    assert body["valid"] is True
    assert body["values"]["server"]["name"] == "Test Server"
    assert body["values"]["server"]["port"] == 8080
    assert body["restart_required"] is False


def test_settings_write_backs_up_and_marks_restart(tmp_path: Path) -> None:
    app, config_path, _, _ = _make_app(tmp_path)
    original = config_path.read_text(encoding="utf-8")
    values = load_config(config_path).model_dump(mode="json")
    values["server"]["name"] = "Renamed Server"

    with TestClient(app) as client:
        response = client.put("/admin/api/settings", json=values)

    body = response.json()
    assert response.status_code == 200
    assert body["restart_required"] is True
    assert load_config(config_path).server.name == "Renamed Server"
    assert (
        config_path.with_name("config.yaml.bak").read_text(encoding="utf-8") == original
    )
    assert yaml.safe_load(config_path.read_text(encoding="utf-8"))["server"][
        "name"
    ] == ("Renamed Server")


def test_settings_write_rejects_invalid_values(tmp_path: Path) -> None:
    app, config_path, _, _ = _make_app(tmp_path)
    before = config_path.read_text(encoding="utf-8")

    with TestClient(app) as client:
        response = client.put(
            "/admin/api/settings",
            json={"server": {"port": 0}},
        )

    assert response.status_code == 422
    assert config_path.read_text(encoding="utf-8") == before


def test_devices_can_be_listed_and_revoked(tmp_path: Path) -> None:
    app, _, database_path, _ = _make_app(tmp_path)
    _add_device(database_path, "device-a", "Living Room", 100)
    _add_device(database_path, "device-b", "Bedroom", 200)

    with TestClient(app) as client:
        listed = client.get("/admin/api/devices")
        revoked = client.delete("/admin/api/devices/device-a")
        missing = client.delete("/admin/api/devices/unknown")
        remaining = client.get("/admin/api/devices")

    assert [item["id"] for item in listed.json()] == ["device-a", "device-b"]
    assert revoked.status_code == 200
    assert missing.status_code == 404
    assert [item["id"] for item in remaining.json()] == ["device-b"]


def test_pairing_pin_is_issued(tmp_path: Path) -> None:
    app, _, _, _ = _make_app(tmp_path)

    with TestClient(app) as client:
        response = client.post("/admin/api/pairing/pin")

    body = response.json()
    assert response.status_code == 200
    assert len(body["pin"]) == 6
    assert body["pin"].isdigit()
    assert body["expires_at"] > 0


def test_cache_clear_removes_files(tmp_path: Path) -> None:
    app, _, _, cache_directories = _make_app(tmp_path)
    (cache_directories[0]).mkdir(parents=True)
    (cache_directories[0] / "thumb.jpg").write_bytes(b"x")
    nested = cache_directories[1] / "nested"
    nested.mkdir(parents=True)
    (nested / "subtitle.vtt").write_text("WEBVTT", encoding="utf-8")

    with TestClient(app) as client:
        response = client.post("/admin/api/maintenance/cache/clear")

    assert response.status_code == 200
    assert response.json()["removed_files"] == 2
    assert list(cache_directories[0].iterdir()) == []
    assert list(cache_directories[1].iterdir()) == []


def test_database_optimize_succeeds(tmp_path: Path) -> None:
    app, _, _, _ = _make_app(tmp_path)

    with TestClient(app) as client:
        response = client.post("/admin/api/maintenance/database/optimize")

    assert response.status_code == 200
    assert response.json()["message"] == "Database optimized"


def test_database_reset_requires_confirmation(tmp_path: Path) -> None:
    app, _, database_path, _ = _make_app(tmp_path)
    _add_device(database_path, "device-a", "Living Room", 100)

    with TestClient(app) as client:
        refused = client.post(
            "/admin/api/maintenance/database/reset",
            json={"confirm": "no"},
        )
        still_there = client.get("/admin/api/devices")
        accepted = client.post(
            "/admin/api/maintenance/database/reset",
            json={"confirm": "RESET"},
        )
        emptied = client.get("/admin/api/devices")

    assert refused.status_code == 400
    assert [item["id"] for item in still_there.json()] == ["device-a"]
    assert accepted.status_code == 200
    assert emptied.json() == []


def test_restart_invokes_launch_agent(tmp_path: Path) -> None:
    calls: list[str] = []
    app, _, _, _ = _make_app(tmp_path, restart_runner=lambda: calls.append("restart"))

    with TestClient(app) as client:
        response = client.post("/admin/api/restart")

    assert response.status_code == 202
    assert calls == ["restart"]
