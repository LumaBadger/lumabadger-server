"""Tests for the local admin service."""

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from lumabadger_server.admin.restart import (
    BACKGROUND_MODE,
    LAUNCH_AGENT_MODE,
    UNAVAILABLE_MODE,
    RestartCapability,
)
from lumabadger_server.admin.service import create_admin_app
from lumabadger_server.config import load_config
from lumabadger_server.core.security import PairingManager
from lumabadger_server.storage.db import connect_database, initialize_database
from lumabadger_server.storage.repository import (
    DownloadJob,
    create_download_job,
    create_paired_device,
    get_download_job,
    upsert_playback_progress,
)


def _make_app(
    tmp_path: Path,
    *,
    restart_runner=None,
    restart_delay_seconds: float = 0,
    restart_capability: RestartCapability | None = None,
    restart_spawner: Callable[[Path], Awaitable[None]] | None = None,
):
    config_path = tmp_path / "config.yaml"
    config_path.write_text("server:\n  name: Test Server\n", encoding="utf-8")
    config = load_config(config_path)
    database_path = tmp_path / "lumabadger.db"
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
        restart_capability=restart_capability,
        restart_spawner=restart_spawner,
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


def _add_history(
    database_path: Path,
    media_id: str,
    device_id: str | None,
) -> None:
    async def insert() -> None:
        async with connect_database(database_path) as database:
            await upsert_playback_progress(
                database,
                media_id,
                position_seconds=10,
                duration_seconds=100,
                completed=False,
                updated_at=1000,
                device_id=device_id,
            )

    asyncio.run(insert())


def _history_device_ids(database_path: Path) -> set[str | None]:
    async def fetch() -> set[str | None]:
        async with connect_database(database_path) as database:
            async with database.execute(
                "SELECT device_id FROM playback_history"
            ) as cursor:
                return {row[0] for row in await cursor.fetchall()}

    return asyncio.run(fetch())


def _use_legacy_history_schema(database_path: Path) -> None:
    """Recreate ``playback_history`` as it was before the cascading FK.

    Databases created by older releases keep the original table (``CREATE TABLE
    IF NOT EXISTS`` never rewrites it), so they can still hold history rows for
    devices that were revoked before the foreign key existed.
    """
    legacy_schema = """
    DROP TABLE playback_history;
    CREATE TABLE playback_history (
        id TEXT PRIMARY KEY,
        media_id TEXT NOT NULL,
        device_id TEXT,
        position_seconds REAL DEFAULT 0.0,
        duration_seconds REAL NOT NULL,
        completed INTEGER DEFAULT 0,
        updated_at INTEGER NOT NULL
    );
    CREATE INDEX idx_playback_media ON playback_history(media_id);
    CREATE INDEX idx_playback_device ON playback_history(device_id);
    """

    async def rewrite() -> None:
        async with connect_database(database_path) as database:
            await database.executescript(legacy_schema)
            await database.commit()

    asyncio.run(rewrite())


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
    assert body["restart_available"] is True
    assert body["restart_mode"] == LAUNCH_AGENT_MODE
    assert body["restart_detail"]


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


def test_settings_write_persists_advertised_urls(tmp_path: Path) -> None:
    app, config_path, _, _ = _make_app(tmp_path)
    values = load_config(config_path).model_dump(mode="json")
    values["network"]["advertised_urls"] = [
        "https://media.example.com:8443/",
        "http://vpn.example.net/lumabadger/",
    ]

    with TestClient(app) as client:
        response = client.put("/admin/api/settings", json=values)

    assert response.status_code == 200
    expected = [
        "https://media.example.com:8443",
        "http://vpn.example.net/lumabadger",
    ]
    assert response.json()["values"]["network"]["advertised_urls"] == expected
    assert load_config(config_path).network.advertised_urls == expected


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


def test_cache_clear_expires_download_jobs_with_missing_artifacts(
    tmp_path: Path,
) -> None:
    app, _, database_path, _ = _make_app(tmp_path)
    _add_device(database_path, "device-1", "Laptop", paired_at=100)
    artifact = tmp_path / "artifact.mp4"
    artifact.write_bytes(b"converted")

    def add_job(job_id: str, output_path: Path) -> None:
        async def insert() -> None:
            async with connect_database(database_path) as database:
                await create_download_job(
                    database,
                    DownloadJob(
                        id=job_id,
                        device_id="device-1",
                        dedup_key=f"key-{job_id}",
                        media_id="media-1",
                        source_path=str(tmp_path / "source.mkv"),
                        source_fingerprint="fingerprint",
                        profile="mp4-h264",
                        extension="mp4",
                        status="ready",
                        progress=1.0,
                        error_code=None,
                        error_message=None,
                        output_path=str(output_path),
                        size_bytes=9,
                        created_at=100,
                        updated_at=100,
                        ready_at=100,
                        acked_at=None,
                        expires_at=10_000,
                    ),
                )

        asyncio.run(insert())

    add_job("kept", artifact)
    add_job("missing", tmp_path / "gone.mp4")

    with TestClient(app) as client:
        response = client.post("/admin/api/maintenance/cache/clear")

    assert response.status_code == 200

    async def statuses() -> tuple[str, str, str | None, str | None]:
        async with connect_database(database_path) as database:
            kept = await get_download_job(database, "kept")
            missing = await get_download_job(database, "missing")
        assert kept is not None and missing is not None
        return kept.status, missing.status, missing.output_path, kept.output_path

    kept_status, missing_status, missing_output, kept_output = asyncio.run(statuses())
    assert kept_status == "ready"
    assert missing_status == "expired"
    assert missing_output is None
    assert kept_output == str(artifact)


def test_database_optimize_succeeds(tmp_path: Path) -> None:
    app, _, _, _ = _make_app(tmp_path)

    with TestClient(app) as client:
        response = client.post("/admin/api/maintenance/database/optimize")

    assert response.status_code == 200
    assert response.json()["message"] == "Database optimized"
    assert response.json()["removed_records"] == 0


def test_revoking_device_removes_its_playback_history(tmp_path: Path) -> None:
    app, _, database_path, _ = _make_app(tmp_path)
    _add_device(database_path, "device-a", "Living Room", 100)
    _add_device(database_path, "device-b", "Bedroom", 200)
    _add_history(database_path, "media-1", "device-a")
    _add_history(database_path, "media-1", "device-b")

    with TestClient(app) as client:
        revoked = client.delete("/admin/api/devices/device-a")

    assert revoked.status_code == 200
    assert _history_device_ids(database_path) == {"device-b"}


def test_revoking_device_removes_history_on_legacy_schema(tmp_path: Path) -> None:
    app, _, database_path, _ = _make_app(tmp_path)
    _use_legacy_history_schema(database_path)
    _add_device(database_path, "device-a", "Living Room", 100)
    _add_history(database_path, "media-1", "device-a")

    with TestClient(app) as client:
        revoked = client.delete("/admin/api/devices/device-a")

    assert revoked.status_code == 200
    assert _history_device_ids(database_path) == set()


def test_revoking_unknown_device_leaves_orphaned_history(tmp_path: Path) -> None:
    app, _, database_path, _ = _make_app(tmp_path)
    _use_legacy_history_schema(database_path)
    _add_history(database_path, "media-1", "device-gone")

    with TestClient(app) as client:
        missing = client.delete("/admin/api/devices/device-gone")

    assert missing.status_code == 404
    assert _history_device_ids(database_path) == {"device-gone"}


def test_database_optimize_purges_history_for_unpaired_devices(
    tmp_path: Path,
) -> None:
    app, _, database_path, _ = _make_app(tmp_path)
    _use_legacy_history_schema(database_path)
    _add_device(database_path, "device-b", "Bedroom", 200)
    _add_history(database_path, "media-1", "device-b")
    _add_history(database_path, "media-1", "device-gone")
    _add_history(database_path, "media-1", None)

    with TestClient(app) as client:
        response = client.post("/admin/api/maintenance/database/optimize")

    assert response.status_code == 200
    assert response.json()["removed_records"] == 1
    assert _history_device_ids(database_path) == {None, "device-b"}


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


def test_restart_is_refused_when_the_server_cannot_restart_itself(
    tmp_path: Path,
) -> None:
    app, _, _, _ = _make_app(
        tmp_path,
        restart_capability=RestartCapability(
            UNAVAILABLE_MODE,
            "This server was not started by the LaunchAgent or in the background.",
        ),
    )

    with TestClient(app) as client:
        status = client.get("/admin/api/status")
        response = client.post("/admin/api/restart")

    assert status.json()["restart_available"] is False
    assert status.json()["restart_mode"] == UNAVAILABLE_MODE
    assert response.status_code == 409
    assert "not started by the LaunchAgent" in response.json()["detail"]


def test_restart_hands_a_background_server_to_the_cli_helper(tmp_path: Path) -> None:
    spawned: list[Path] = []

    async def spawner(config_path: Path) -> None:
        spawned.append(config_path)

    app, config_path, _, _ = _make_app(
        tmp_path,
        restart_capability=RestartCapability(
            BACKGROUND_MODE,
            "The server runs in the background and can restart itself.",
        ),
        restart_spawner=spawner,
    )

    with TestClient(app) as client:
        status = client.get("/admin/api/status")
        response = client.post("/admin/api/restart")

    assert status.json()["restart_available"] is True
    assert status.json()["restart_mode"] == BACKGROUND_MODE
    assert response.status_code == 202
    assert spawned == [config_path]


def test_settings_save_warns_without_rejecting_unavailable_sources(
    tmp_path: Path,
) -> None:
    app, config_path, _, _ = _make_app(tmp_path)
    original = config_path.read_bytes()
    values = load_config(config_path).model_dump(mode="json")
    values["sources"] = [
        {"id": "ok", "name": "Local", "path": str(tmp_path)},
        {"id": "usb", "name": "External", "path": str(tmp_path / "offline")},
        {"id": "file", "name": "Single", "path": str(config_path)},
    ]
    with TestClient(app) as client:
        response = client.put("/admin/api/settings", json=values)
    assert response.status_code == 200
    assert response.json()["restart_required"]
    assert response.json()["source_warnings"] == [
        "External (usb): missing",
        "Single (file): not a directory",
    ]
    assert len(load_config(config_path).sources) == 3
    assert config_path.with_suffix(".yaml.bak").read_bytes() == original
