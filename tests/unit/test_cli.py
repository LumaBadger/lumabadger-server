"""Tests for the command-line entry point."""

import asyncio
from pathlib import Path

import click.testing
import pytest
from fastapi import FastAPI

from openvideo_server import cli
from openvideo_server.storage.db import connect_database, initialize_database
from openvideo_server.storage.repository import (
    create_paired_device,
    upsert_playback_progress,
)


async def _seed_database(database_path: Path) -> None:
    async with connect_database(database_path) as database:
        await create_paired_device(
            database,
            device_id="device-a",
            device_name="Living Room",
            client_token_hash="hash-a",
            paired_at=1,
        )
        await upsert_playback_progress(
            database,
            "media-1",
            position_seconds=1.0,
            duration_seconds=10.0,
            completed=False,
            updated_at=1,
            device_id="device-a",
        )


def test_main_loads_config_and_starts_uvicorn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "server:\n  name: CLI Test\n  port: 8123\n  bind_address: 127.0.0.1\n",
        encoding="utf-8",
    )
    run_arguments: dict[str, object] = {}

    def fake_run(app: FastAPI, *, host: str, port: int) -> None:
        run_arguments.update(app=app, host=host, port=port)

    monkeypatch.setattr(cli.uvicorn, "run", fake_run)

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(config_file)],
    )

    assert result.exit_code == 0, result.output
    assert run_arguments["host"] == "127.0.0.1"
    assert run_arguments["port"] == 8123
    app = run_arguments["app"]
    assert isinstance(app, FastAPI)
    assert app.title == "CLI Test"


def test_main_reports_missing_default_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        cli.runtime,
        "default_config_path",
        lambda: tmp_path / "config.yaml",
    )

    result = click.testing.CliRunner().invoke(cli.main)

    assert result.exit_code == 1
    assert "setup" in result.output


def test_server_command_is_named_server_with_a_hidden_alias() -> None:
    commands = cli.main.commands

    assert "server" in commands
    assert commands["serve"].hidden is True


def test_probe_url_rewrites_wildcard_binds() -> None:
    assert cli._probe_url("0.0.0.0", 8080) == (
        "http://127.0.0.1:8080/api/v1/server/info"
    )
    assert cli._probe_url("::", 9000) == "http://[::1]:9000/api/v1/server/info"
    assert cli._probe_url("192.168.1.20", 80) == (
        "http://192.168.1.20:80/api/v1/server/info"
    )


def test_status_reports_running_server_and_database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "server:\n  name: CLI Test\n  port: 8123\n  bind_address: 0.0.0.0\n"
        "sources:\n  - id: films\n    name: Films\n    path: /tmp\n"
        "  - id: extras\n    name: Extras\n    path: /tmp\n    enabled: false\n",
        encoding="utf-8",
    )
    database_path = tmp_path / "openvideo.db"
    asyncio.run(initialize_database(database_path))
    asyncio.run(_seed_database(database_path))
    monkeypatch.setattr(cli.runtime, "database_path", lambda: database_path)
    monkeypatch.setattr(
        cli.runtime,
        "launch_agent_plist_path",
        lambda: tmp_path / "missing.plist",
    )
    probed: list[str] = []

    def fake_probe(url: str, *, timeout_seconds: float = 2.0) -> cli.ServerProbe:
        probed.append(url)
        return cli.ServerProbe(
            reachable=True,
            name="CLI Test",
            version="9.9.9",
            pairing_required=True,
            pairing_available=True,
        )

    monkeypatch.setattr(cli, "_probe_server", fake_probe)

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(config_file), "status"],
    )

    assert result.exit_code == 0, result.output
    assert probed == ["http://127.0.0.1:8123/api/v1/server/info"]
    assert "Configuration:" in result.output and "(valid)" in result.output
    assert "Server: running at http://127.0.0.1:8123" in result.output
    assert "CLI Test, 9.9.9" in result.output
    assert "Pairing: required, PIN waiting" in result.output
    assert "Sources: 2 (1 enabled)" in result.output
    assert "1 paired devices, 1 history records" in result.output
    assert "LaunchAgent: not installed" in result.output


def test_status_reports_stopped_server(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "server:\n  port: 8123\n  bind_address: 127.0.0.1\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        cli.runtime,
        "database_path",
        lambda: tmp_path / "openvideo.db",
    )
    monkeypatch.setattr(
        cli.runtime,
        "launch_agent_plist_path",
        lambda: tmp_path / "missing.plist",
    )
    monkeypatch.setattr(
        cli,
        "_probe_server",
        lambda url, *, timeout_seconds=2.0: cli.ServerProbe(
            reachable=False,
            error="Connection refused",
        ),
    )

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(config_file), "status"],
    )

    assert result.exit_code == 0, result.output
    assert "Server: not running at http://127.0.0.1:8123" in result.output
    assert "Connection refused" in result.output
    assert "Pairing: required" in result.output
    assert "Database:" in result.output and "(missing)" in result.output


def test_status_rejects_invalid_configuration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text("server:\n  port: nope\n", encoding="utf-8")
    monkeypatch.setattr(
        cli.runtime,
        "database_path",
        lambda: tmp_path / "openvideo.db",
    )
    monkeypatch.setattr(
        cli.runtime,
        "launch_agent_plist_path",
        lambda: tmp_path / "missing.plist",
    )

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(config_file), "status"],
    )

    assert result.exit_code == 1
    assert "(invalid)" in result.output
    assert "Server: unknown" in result.output
