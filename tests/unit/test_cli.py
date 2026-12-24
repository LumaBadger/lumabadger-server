"""Tests for the command-line entry point."""

import asyncio
import io
import json
import logging
import signal
import sys
import urllib.error
import urllib.request
from email.message import Message
from logging.handlers import RotatingFileHandler
from pathlib import Path

import click.testing
import pytest
import yaml
from fastapi import FastAPI

from lumabadger_server import __version__, cli, upgrade
from lumabadger_server.media import binaries
from lumabadger_server.storage.db import connect_database, initialize_database
from lumabadger_server.storage.repository import (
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


def _binary_status(tmp_path: Path, *, installed: bool = True) -> binaries.BinaryStatus:
    return binaries.BinaryStatus(
        version="9.1",
        architecture="arm64",
        directory=tmp_path,
        ffmpeg_path=tmp_path / "ffmpeg",
        ffprobe_path=tmp_path / "ffprobe",
        ffmpeg_installed=installed,
        ffprobe_installed=installed,
    )


def test_write_default_config_includes_config_version(tmp_path: Path) -> None:
    config_path = tmp_path / "config.yaml"

    cli._write_default_config(config_path)

    assert (
        yaml.safe_load(config_path.read_text(encoding="utf-8"))["config_version"] == 2
    )


def test_configure_logging_writes_a_rotating_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cli.sys, "stderr", io.StringIO())
    log_file = tmp_path / "logs" / "server.log"
    root = logging.getLogger()
    logger_names = ("lumabadger_server", "uvicorn", "uvicorn.error", "uvicorn.access")
    previous_levels = {name: logging.getLogger(name).level for name in logger_names}
    previous_root_level = root.level

    try:
        cli._configure_logging("DEBUG", log_file=log_file)

        handlers = [
            handler
            for handler in root.handlers
            if getattr(handler, cli._LOG_HANDLER_MARKER, False)
        ]
        assert len(handlers) == 1
        assert isinstance(handlers[0], RotatingFileHandler)
        assert handlers[0].maxBytes == 5 * 1024 * 1024
        assert handlers[0].backupCount == 5
        assert logging.getLogger("lumabadger_server").level == logging.DEBUG
        assert logging.getLogger("uvicorn.access").level == logging.DEBUG

        logging.getLogger("lumabadger_server").debug("diagnostic probe")
        handlers[0].flush()
        assert "diagnostic probe" in log_file.read_text(encoding="utf-8")
    finally:
        for handler in list(root.handlers):
            if getattr(handler, cli._LOG_HANDLER_MARKER, False):
                root.removeHandler(handler)
                handler.close()
        root.setLevel(previous_root_level)
        for name, level in previous_levels.items():
            logging.getLogger(name).setLevel(level)


def test_version_reports_package_config_and_ffmpeg(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text("", encoding="utf-8")
    status = _binary_status(tmp_path)

    class FakeManager:
        def status(self) -> binaries.BinaryStatus:
            return status

    monkeypatch.setattr(cli, "FFmpegManager", FakeManager)

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(config_file), "--version"],
    )

    assert result.exit_code == 0, result.output
    assert result.output.splitlines() == [
        f"lumabadger-server {__version__}",
        f"Configuration: {config_file} (present)",
        f"ffmpeg: 9.1 at {tmp_path / 'ffmpeg'}",
    ]


def test_version_reports_missing_ffmpeg(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    status = _binary_status(tmp_path, installed=False)

    class FakeManager:
        def status(self) -> binaries.BinaryStatus:
            return status

    monkeypatch.setattr(cli, "FFmpegManager", FakeManager)

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(tmp_path / "missing.yaml"), "--version"],
    )

    assert result.exit_code == 0, result.output
    assert "Configuration:" in result.output
    assert "(missing)" in result.output
    assert "ffmpeg: 9.1 not installed" in result.output


def test_version_reports_unsupported_architecture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeManager:
        def status(self) -> binaries.BinaryStatus:
            raise binaries.BinaryError("Intel Macs are not supported")

    monkeypatch.setattr(cli, "FFmpegManager", FakeManager)

    result = click.testing.CliRunner().invoke(cli.main, ["--version"])

    assert result.exit_code == 0, result.output
    assert "ffmpeg: unavailable (Intel Macs are not supported)" in result.output


def test_version_explains_a_platform_without_a_managed_build(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    status = _binary_status(tmp_path, installed=False)

    class FakeManager:
        def status(self) -> binaries.BinaryStatus:
            return status

    monkeypatch.setattr(cli, "FFmpegManager", FakeManager)
    monkeypatch.setattr(binaries.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(binaries.platform, "system", lambda: "Linux")

    result = click.testing.CliRunner().invoke(cli.main, ["--version"])

    assert result.exit_code == 0, result.output
    assert "ffmpeg: 9.1 not installed" in result.output
    assert "No managed ffmpeg build is available for x86_64 on linux" in result.output
    assert "Apple Silicon" not in result.output


def test_version_explains_an_intel_mac(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    status = _binary_status(tmp_path, installed=False)

    class FakeManager:
        def status(self) -> binaries.BinaryStatus:
            return status

    monkeypatch.setattr(cli, "FFmpegManager", FakeManager)
    monkeypatch.setattr(binaries.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(binaries.platform, "system", lambda: "Darwin")

    result = click.testing.CliRunner().invoke(cli.main, ["--version"])

    assert result.exit_code == 0, result.output
    assert "Intel Macs are not supported" in result.output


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

    def fake_run(
        app: FastAPI,
        *,
        host: str,
        port: int,
        log_config: object = "default",
    ) -> None:
        run_arguments.update(app=app, host=host, port=port, log_config=log_config)

    monkeypatch.setattr(cli.uvicorn, "run", fake_run)
    monkeypatch.setattr(cli.runtime, "log_directory", lambda: tmp_path / "logs")

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(config_file)],
    )

    assert result.exit_code == 0, result.output
    assert run_arguments["host"] == "127.0.0.1"
    assert run_arguments["port"] == 8123
    assert run_arguments["log_config"] is None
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


def test_setup_offers_the_basic_settings_wizard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    offered: list[Path] = []

    class _Status:
        version = "9.1"
        directory = tmp_path / "bin"

    class _Manager:
        def install(self, *, force: bool = False) -> _Status:
            return _Status()

    monkeypatch.setattr(cli, "FFmpegManager", _Manager)
    monkeypatch.setattr(
        cli.runtime,
        "application_support_directory",
        lambda: tmp_path / "support",
    )
    monkeypatch.setattr(cli.runtime, "config_directory", lambda: tmp_path / "config")
    monkeypatch.setattr(cli.runtime, "binary_directory", lambda: tmp_path / "bin")
    monkeypatch.setattr(cli.runtime, "database_directory", lambda: tmp_path / "db")
    monkeypatch.setattr(cli.runtime, "log_directory", lambda: tmp_path / "logs")
    monkeypatch.setattr(
        cli.runtime,
        "default_config_path",
        lambda: tmp_path / "config" / "config.yaml",
    )
    monkeypatch.setattr(
        cli.setup_wizard,
        "offer_basic_setup",
        lambda config_path: offered.append(Path(config_path)) or True,
    )

    result = click.testing.CliRunner().invoke(cli.main, ["setup"])

    assert result.exit_code == 0, result.output
    assert offered == [tmp_path / "config" / "config.yaml"]
    skipped = click.testing.CliRunner().invoke(cli.main, ["setup", "--non-interactive"])
    assert skipped.exit_code == 0
    assert len(offered) == 1


def test_server_command_is_named_server_with_a_hidden_alias() -> None:
    commands = cli.main.commands

    assert "server" in commands
    server = commands["server"]
    assert isinstance(server, click.Group)
    assert set(server.commands) == {"restart", "stop"}
    assert commands["serve"].hidden is True


def test_agent_group_exposes_launch_agent_commands() -> None:
    commands = cli.main.commands

    assert "agent" in commands
    agent = commands["agent"]
    assert isinstance(agent, click.Group)
    assert set(agent.commands) == {"install", "restart", "uninstall"}
    assert commands["install-agent"].hidden is True
    assert commands["uninstall-agent"].hidden is True
    assert commands["restart"].hidden is True


def test_install_agent_alias_still_installs_the_launch_agent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text("server:\n  port: 8123\n", encoding="utf-8")
    plist_path = tmp_path / "com.lumabadger.server.plist"
    calls: list[tuple[Path, Path | None]] = []

    def fake_install(
        *,
        config_path: Path,
        executable: Path | None,
    ) -> Path:
        calls.append((config_path, executable))
        return plist_path

    monkeypatch.setattr(cli, "install_launch_agent", fake_install)

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(config_file), "install-agent"],
    )

    assert result.exit_code == 0, result.output
    assert calls == [(config_file, None)]
    assert f"Installed LaunchAgent at {plist_path}" in result.output


def test_server_background_starts_a_detached_process(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "server:\n  port: 8123\n  bind_address: 127.0.0.1\n",
        encoding="utf-8",
    )
    log_directory = tmp_path / "logs"
    monkeypatch.setattr(cli.runtime, "log_directory", lambda: log_directory)
    pid_path = tmp_path / "server.pid"
    monkeypatch.setattr(cli.runtime, "server_pid_path", lambda: pid_path)
    monkeypatch.setattr(
        cli,
        "_probe_server",
        lambda url, *, timeout_seconds=2.0: cli.ServerProbe(
            reachable=False,
            error="Connection refused",
        ),
    )
    popen_calls: list[tuple[list[str], dict[str, object]]] = []

    class FakePopen:
        pid = 4321

    def fake_popen(command: list[str], **kwargs: object) -> FakePopen:
        popen_calls.append((command, kwargs))
        return FakePopen()

    monkeypatch.setattr(cli.subprocess, "Popen", fake_popen)

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(config_file), "server", "--background"],
    )

    assert result.exit_code == 0, result.output
    assert len(popen_calls) == 1
    command, kwargs = popen_calls[0]
    assert command == [
        sys.executable,
        "-m",
        "lumabadger_server.cli",
        "--config",
        str(config_file.resolve()),
        "server",
    ]
    assert kwargs["stdin"] == cli.subprocess.DEVNULL
    assert kwargs["stdout"] == cli.subprocess.DEVNULL
    assert kwargs["start_new_session"] is True
    assert kwargs["close_fds"] is True
    assert (log_directory / "server.error.log").exists()
    assert pid_path.read_text(encoding="utf-8") == "4321\n"
    assert "pid 4321" in result.output
    assert str(log_directory / "server.log") in result.output
    assert str(pid_path) in result.output


def test_server_background_refuses_to_start_when_already_running(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "server:\n  port: 8123\n  bind_address: 127.0.0.1\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        cli,
        "_probe_server",
        lambda url, *, timeout_seconds=2.0: cli.ServerProbe(reachable=True),
    )

    def fail_popen(*args: object, **kwargs: object) -> None:
        raise AssertionError("Popen must not be called")

    monkeypatch.setattr(cli.subprocess, "Popen", fail_popen)

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(config_file), "server", "--background"],
    )

    assert result.exit_code == 1
    assert "already running" in result.output


def test_server_stop_terminates_the_recorded_process(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pid_path = tmp_path / "server.pid"
    pid_path.write_text("4321\n", encoding="utf-8")
    monkeypatch.setattr(cli.runtime, "server_pid_path", lambda: pid_path)
    running = True
    signals: list[tuple[int, int]] = []

    def fake_command(pid: int) -> str | None:
        if running:
            return "python -m lumabadger_server.cli server"
        return None

    def fake_kill(pid: int, signal_number: int) -> None:
        nonlocal running
        signals.append((pid, signal_number))
        running = False

    monkeypatch.setattr(cli, "_server_process_command", fake_command)
    monkeypatch.setattr(cli.os, "kill", fake_kill)

    result = click.testing.CliRunner().invoke(cli.main, ["server", "stop"])

    assert result.exit_code == 0, result.output
    assert signals == [(4321, signal.SIGTERM)]
    assert not pid_path.exists()
    assert "Stopped the background LumaBadger server (pid 4321)." in result.output


def test_server_stop_removes_a_stale_pid_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pid_path = tmp_path / "server.pid"
    pid_path.write_text("4321\n", encoding="utf-8")
    monkeypatch.setattr(cli.runtime, "server_pid_path", lambda: pid_path)
    monkeypatch.setattr(cli, "_server_process_command", lambda pid: None)

    def fail_kill(pid: int, signal_number: int) -> None:
        raise AssertionError("kill must not be called")

    monkeypatch.setattr(cli.os, "kill", fail_kill)

    result = click.testing.CliRunner().invoke(cli.main, ["server", "stop"])

    assert result.exit_code == 0, result.output
    assert "removed a stale PID file" in result.output
    assert not pid_path.exists()


def test_server_stop_refuses_to_kill_an_unrelated_process(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pid_path = tmp_path / "server.pid"
    pid_path.write_text("4321\n", encoding="utf-8")
    monkeypatch.setattr(cli.runtime, "server_pid_path", lambda: pid_path)
    monkeypatch.setattr(
        cli,
        "_server_process_command",
        lambda pid: "/usr/bin/some-other-process",
    )

    def fail_kill(pid: int, signal_number: int) -> None:
        raise AssertionError("kill must not be called")

    monkeypatch.setattr(cli.os, "kill", fail_kill)

    result = click.testing.CliRunner().invoke(cli.main, ["server", "stop"])

    assert result.exit_code == 1
    assert "is not a LumaBadger server" in result.output


def test_server_stop_refuses_when_the_process_table_cannot_be_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pid_path = tmp_path / "server.pid"
    pid_path.write_text("4321\n", encoding="utf-8")
    monkeypatch.setattr(cli.runtime, "server_pid_path", lambda: pid_path)

    def unavailable(pid: int) -> str | None:
        raise cli._ProcessLookupUnavailable("ps could not be run")

    def fail_kill(pid: int, signal_number: int) -> None:
        raise AssertionError("kill must not be called")

    monkeypatch.setattr(cli, "_server_process_command", unavailable)
    monkeypatch.setattr(cli.os, "kill", fail_kill)

    result = click.testing.CliRunner().invoke(cli.main, ["server", "stop"])

    assert result.exit_code == 1
    assert "refusing to stop it" in result.output
    assert pid_path.exists()


def test_server_restart_does_not_start_a_second_server_when_the_stop_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pid_path = tmp_path / "server.pid"
    pid_path.write_text("4321\n", encoding="utf-8")
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "server:\n  port: 8123\n  bind_address: 127.0.0.1\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli.runtime, "server_pid_path", lambda: pid_path)

    def unavailable(pid: int) -> str | None:
        raise cli._ProcessLookupUnavailable("ps could not be run")

    def fail_start(config_path: Path, config: object, **kwargs: object) -> None:
        raise AssertionError("start must not be called")

    monkeypatch.setattr(cli, "_server_process_command", unavailable)
    monkeypatch.setattr(cli, "_start_background_server", fail_start)

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(config_file), "server", "restart"],
    )

    assert result.exit_code == 1
    assert "refusing to stop it" in result.output
    assert pid_path.exists()


def test_server_stop_reports_when_nothing_is_running(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        cli.runtime,
        "server_pid_path",
        lambda: tmp_path / "missing.pid",
    )

    result = click.testing.CliRunner().invoke(cli.main, ["server", "stop"])

    assert result.exit_code == 0, result.output
    assert "No background LumaBadger server is running." in result.output


def test_server_restart_stops_then_starts_the_background_server(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "server:\n  port: 8123\n  bind_address: 127.0.0.1\n",
        encoding="utf-8",
    )
    calls: list[str] = []
    started: list[Path] = []

    def fake_stop() -> bool:
        calls.append("stop")
        return True

    def fake_start(config_path: Path, config: object, **kwargs: object) -> None:
        calls.append("start")
        started.append(config_path)

    monkeypatch.setattr(cli, "_stop_background_server", fake_stop)
    monkeypatch.setattr(cli, "_start_background_server", fake_start)

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(config_file), "server", "restart"],
    )

    assert result.exit_code == 0, result.output
    assert calls == ["stop", "start"]
    assert started == [config_file]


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
    database_path = tmp_path / "lumabadger.db"
    asyncio.run(initialize_database(database_path))
    asyncio.run(_seed_database(database_path))
    monkeypatch.setattr(cli.runtime, "database_path", lambda: database_path)
    monkeypatch.setattr(
        cli.runtime,
        "launch_agent_plist_path",
        lambda: tmp_path / "missing.plist",
    )
    pid_path = tmp_path / "server.pid"
    pid_path.write_text("4321\n", encoding="utf-8")
    monkeypatch.setattr(cli.runtime, "server_pid_path", lambda: pid_path)
    monkeypatch.setattr(
        cli,
        "_server_process_command",
        lambda pid: "python -m lumabadger_server.cli server",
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
    assert f"Background server: running (pid 4321, {pid_path})" in result.output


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
        lambda: tmp_path / "lumabadger.db",
    )
    monkeypatch.setattr(
        cli.runtime,
        "launch_agent_plist_path",
        lambda: tmp_path / "missing.plist",
    )
    monkeypatch.setattr(
        cli.runtime,
        "server_pid_path",
        lambda: tmp_path / "server.pid",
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
    assert "Background server: not running (no PID file)" in result.output


def test_status_rejects_invalid_configuration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text("server:\n  port: nope\n", encoding="utf-8")
    monkeypatch.setattr(
        cli.runtime,
        "database_path",
        lambda: tmp_path / "lumabadger.db",
    )
    monkeypatch.setattr(
        cli.runtime,
        "launch_agent_plist_path",
        lambda: tmp_path / "missing.plist",
    )
    monkeypatch.setattr(
        cli.runtime,
        "server_pid_path",
        lambda: tmp_path / "server.pid",
    )

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(config_file), "status"],
    )

    assert result.exit_code == 1
    assert "(invalid)" in result.output
    assert "Server: unknown" in result.output
    assert "Background server: not running (no PID file)" in result.output


def test_status_doctor_prints_a_report_for_a_github_issue(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_file = tmp_path / "config.yaml"
    (tmp_path / "media_identifiers.json").write_text(
        '{"version":1,"identifiers":{"private-id":{"path":"private.mov"}}}'
    )
    config_file.write_text(
        "server:\n  name: CLI Test\n  port: 8123\n  bind_address: 127.0.0.1\n"
        "sources:\n  - id: films\n    name: Films\n    path: /tmp\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli.runtime, "database_path", lambda: tmp_path / "db.sqlite")
    monkeypatch.setattr(
        cli.runtime,
        "launch_agent_plist_path",
        lambda: tmp_path / "missing.plist",
    )
    monkeypatch.setattr(
        cli.runtime,
        "server_pid_path",
        lambda: tmp_path / "server.pid",
    )
    monkeypatch.setattr(
        cli,
        "_probe_server",
        lambda url, *, timeout_seconds=2.0: cli.ServerProbe(
            reachable=True,
            name="CLI Test",
            version="9.9.9",
            capability_version=6,
        ),
    )

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(config_file), "status", "--doctor"],
    )

    assert result.exit_code == 0, result.output
    assert "Paste this into a GitHub issue:" in result.output
    assert "```text" in result.output
    assert "== Configuration ==" in result.output
    assert "== Sources ==" in result.output
    assert "Capability version: 6" in result.output
    assert "Read: readable" in result.output
    report = result.output.split("```text", 1)[1]
    assert "== media_identifiers.json ==" in report
    assert "Format version: 1" in report
    assert "Entries: 1" in report
    assert "private-id" not in report and "private.mov" not in report
    assert "Source 1" in report
    assert "CLI Test" not in report
    assert "films" not in report.casefold()
    assert "/tmp" not in report
    assert str(config_file) not in report


def test_status_doctor_succeeds_with_an_invalid_configuration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text("server:\n  port: nope\n", encoding="utf-8")
    monkeypatch.setattr(cli.runtime, "database_path", lambda: tmp_path / "db.sqlite")
    monkeypatch.setattr(
        cli.runtime,
        "launch_agent_plist_path",
        lambda: tmp_path / "missing.plist",
    )
    monkeypatch.setattr(
        cli.runtime,
        "server_pid_path",
        lambda: tmp_path / "server.pid",
    )

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(config_file), "status", "--doctor"],
    )

    assert result.exit_code == 0, result.output
    assert "State: invalid" in result.output


def test_status_reports_a_stale_background_pid_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pid_path = tmp_path / "server.pid"
    pid_path.write_text("4321\n", encoding="utf-8")
    monkeypatch.setattr(cli.runtime, "database_path", lambda: tmp_path / "db.sqlite")
    monkeypatch.setattr(
        cli.runtime,
        "launch_agent_plist_path",
        lambda: tmp_path / "missing.plist",
    )
    monkeypatch.setattr(cli.runtime, "server_pid_path", lambda: pid_path)
    monkeypatch.setattr(cli, "_server_process_command", lambda pid: None)

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(tmp_path / "missing.yaml"), "status"],
    )

    assert result.exit_code == 0, result.output
    assert (
        f"Background server: not running (stale PID file at {pid_path}, pid 4321)"
        in result.output
    )


def test_status_reports_an_invalid_background_pid_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pid_path = tmp_path / "server.pid"
    pid_path.write_text("not-a-pid\n", encoding="utf-8")
    monkeypatch.setattr(cli.runtime, "database_path", lambda: tmp_path / "db.sqlite")
    monkeypatch.setattr(
        cli.runtime,
        "launch_agent_plist_path",
        lambda: tmp_path / "missing.plist",
    )
    monkeypatch.setattr(cli.runtime, "server_pid_path", lambda: pid_path)

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(tmp_path / "missing.yaml"), "status"],
    )

    assert result.exit_code == 0, result.output
    assert (
        f"Background server: unknown (invalid PID file at {pid_path})" in result.output
    )


def test_status_reports_a_pid_file_for_another_process(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pid_path = tmp_path / "server.pid"
    pid_path.write_text("4321\n", encoding="utf-8")
    monkeypatch.setattr(cli.runtime, "database_path", lambda: tmp_path / "db.sqlite")
    monkeypatch.setattr(
        cli.runtime,
        "launch_agent_plist_path",
        lambda: tmp_path / "missing.plist",
    )
    monkeypatch.setattr(cli.runtime, "server_pid_path", lambda: pid_path)
    monkeypatch.setattr(
        cli,
        "_server_process_command",
        lambda pid: "/usr/bin/some-other-process",
    )

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(tmp_path / "missing.yaml"), "status"],
    )

    assert result.exit_code == 0, result.output
    assert (
        f"Background server: unknown (PID file at {pid_path} points to "
        "another process, pid 4321)" in result.output
    )


class _FakeUrlResponse:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def __enter__(self) -> "_FakeUrlResponse":
        return self

    def __exit__(self, *args: object) -> bool:
        return False


@pytest.mark.parametrize("matches", [True, False])
def test_pair_bound_to_lan_address(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, matches: bool
) -> None:
    monkeypatch.setenv("LUMABADGER_HOME", str(tmp_path))
    cli.runtime.admin_socket_path().touch()
    config = tmp_path / "config.yaml"
    config.write_text("server:\n  bind_address: 192.0.2.1\n")
    active = config if matches else tmp_path / "other.yaml"
    monkeypatch.setattr(
        cli.AdminClient, "status", lambda self: {"config_path": str(active)}
    )
    monkeypatch.setattr(cli.time, "time", lambda: 1000)

    def create_pin(self: cli.AdminClient) -> dict[str, object]:
        assert matches
        return {"pin": "012345", "expires_at": 1300.5}

    def denied(request: urllib.request.Request, timeout: float) -> None:
        assert not matches
        body = io.BytesIO(b'{"error":{"message":"Loopback required"}}')
        raise urllib.error.HTTPError(
            request.full_url, 403, "Forbidden", Message(), body
        )

    monkeypatch.setattr(cli.AdminClient, "create_pin", create_pin)
    monkeypatch.setattr(cli.urllib.request, "urlopen", denied)
    result = click.testing.CliRunner().invoke(
        cli.main, ["--config", str(config), "pair"]
    )
    if matches:
        assert result.exit_code == 0, result.output
        assert "Pairing PIN: 012345" in result.output
        assert "Valid for 300 seconds." in result.output
    else:
        assert result.exit_code == 1
        assert "Loopback required" in result.output


def test_pair_requests_a_pin_from_the_running_server(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LUMABADGER_HOME", str(tmp_path))
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "server:\n  name: CLI Test\n  port: 8123\n  bind_address: 0.0.0.0\n",
        encoding="utf-8",
    )
    calls: list[tuple[str, str | None]] = []

    def fake_urlopen(
        request: urllib.request.Request,
        timeout: float,
    ) -> _FakeUrlResponse:
        assert timeout == 5.0
        calls.append((request.full_url, request.get_method()))
        return _FakeUrlResponse(
            json.dumps(
                {
                    "server_id": "server-1",
                    "pin": "123456",
                    "expires_at": 1_700_000_300,
                    "expires_in_seconds": 300,
                }
            ).encode("utf-8")
        )

    monkeypatch.setattr(cli.urllib.request, "urlopen", fake_urlopen)

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(config_file), "pair"],
    )

    assert result.exit_code == 0, result.output
    assert calls == [("http://127.0.0.1:8123/api/v1/auth/pin", "POST")]
    assert "Pairing PIN: 123456" in result.output
    assert "Valid for 300 seconds." in result.output


def test_pair_reports_an_unreachable_server(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LUMABADGER_HOME", str(tmp_path))
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "server:\n  port: 8123\n  bind_address: 127.0.0.1\n",
        encoding="utf-8",
    )

    def fake_urlopen(
        request: urllib.request.Request,
        timeout: float,
    ) -> _FakeUrlResponse:
        raise urllib.error.URLError("Connection refused")

    monkeypatch.setattr(cli.urllib.request, "urlopen", fake_urlopen)

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(config_file), "pair"],
    )

    assert result.exit_code == 1
    assert "Could not reach the LumaBadger server" in result.output
    assert "Connection refused" in result.output


def test_upgrade_prints_the_outcome(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcome = upgrade.UpgradeOutcome(
        previous_version="0.8.0",
        new_version="0.9.0",
        agent_restarted=True,
        messages=["Upgraded lumabadger-server 0.8.0 to 0.9.0"],
    )

    async def fake_upgrade(**kwargs: object) -> upgrade.UpgradeOutcome:
        return outcome

    monkeypatch.setattr(cli, "upgrade_installed_tool", fake_upgrade)

    result = click.testing.CliRunner().invoke(cli.main, ["upgrade"])

    assert result.exit_code == 0, result.output
    assert "Upgraded lumabadger-server 0.8.0 to 0.9.0" in result.output


def test_upgrade_reports_a_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fail(**kwargs: object) -> upgrade.UpgradeOutcome:
        raise upgrade.UpgradeError("LumaBadger Server is not installed as a uv tool")

    monkeypatch.setattr(cli, "upgrade_installed_tool", _fail)

    result = click.testing.CliRunner().invoke(cli.main, ["upgrade"])

    assert result.exit_code == 1
    assert "not installed as a uv tool" in result.output


def test_ffmpeg_ensure_current_reports_the_result(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_refresh(**kwargs: object) -> binaries.BinaryRefresh:
        return binaries.BinaryRefresh(
            updated=False,
            installed_version="9.1",
            pinned_version="9.1",
            detail="ffmpeg 9.1 matches the pinned 9.1",
        )

    monkeypatch.setattr(cli, "refresh_managed_binaries", fake_refresh)

    result = click.testing.CliRunner().invoke(cli.main, ["ffmpeg", "ensure-current"])

    assert result.exit_code == 0, result.output
    assert "ffmpeg 9.1 matches the pinned 9.1" in result.output


def test_ffmpeg_status_reports_a_platform_without_a_managed_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(binaries.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(binaries.platform, "system", lambda: "Linux")

    result = click.testing.CliRunner().invoke(cli.main, ["ffmpeg", "status"])

    assert result.exit_code == 0, result.output
    assert "Architecture: x86_64" in result.output
    assert "Managed binaries: unavailable" in result.output
    assert "Apple Silicon" not in result.output


def test_ffmpeg_install_explains_a_platform_without_a_managed_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(binaries.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(binaries.platform, "system", lambda: "Linux")

    result = click.testing.CliRunner().invoke(cli.main, ["ffmpeg", "install"])

    assert result.exit_code == 1
    assert "No managed ffmpeg build is available for x86_64 on linux" in result.output


@pytest.mark.parametrize(
    "failure", ["stale", "invalid-status", "lost", "malformed", "invalid-pin"]
)
def test_pair_retries_only_before_issuance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    monkeypatch.setenv("LUMABADGER_HOME", str(tmp_path))
    cli.runtime.admin_socket_path().touch()
    config = tmp_path / "alternate.yaml"
    config.write_text("server:\n  port: 8123\n")
    calls: list[str] = []

    def status(self: cli.AdminClient) -> object:
        if failure == "stale":
            raise cli.AdminError("Connection refused")
        return None if failure == "invalid-status" else {"config_path": str(config)}

    def issue(self: cli.AdminClient) -> object:
        calls.append("socket")
        if failure == "lost":
            raise cli.AdminError("Connection lost")
        if failure == "invalid-pin":
            return {"pin": "bad", "expires_at": 1000}
        return {}

    def post(request: urllib.request.Request, timeout: float) -> _FakeUrlResponse:
        calls.append("http")
        return _FakeUrlResponse(
            b'{"pin":"123456","expires_at":1200,"expires_in_seconds":200}'
        )

    monkeypatch.setattr(cli.AdminClient, "status", status)
    monkeypatch.setattr(cli.AdminClient, "create_pin", issue)
    monkeypatch.setattr(cli.urllib.request, "urlopen", post)
    result = click.testing.CliRunner().invoke(
        cli.main, ["--config", str(config), "pair"]
    )
    if failure in {"stale", "invalid-status"}:
        assert calls == ["http"]
        assert result.exit_code == 0
    else:
        assert calls == ["socket"]
        assert result.exit_code == 1
        assert "Error:" in result.output
        assert "Pairing PIN:" not in result.output
