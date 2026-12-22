"""Tests for the admin restart capability detection."""

import asyncio
from pathlib import Path

import pytest

from lumabadger_server.admin import restart
from lumabadger_server.admin.restart import (
    BACKGROUND_MODE,
    LAUNCH_AGENT_MODE,
    UNAVAILABLE_MODE,
    background_restart_command,
    detect_restart_capability,
)

SERVER_COMMAND = "python -m lumabadger_server.cli --config config.yaml server"


def test_launch_agent_is_detected_when_launchd_runs_this_process(
    tmp_path: Path,
) -> None:
    capability = asyncio.run(
        detect_restart_capability(
            pid_path=tmp_path / "server.pid",
            current_pid=4242,
            agent_pid=4242,
        )
    )

    assert capability.mode == LAUNCH_AGENT_MODE
    assert capability.available is True


def test_the_launch_agent_pid_is_detected_when_it_is_not_given(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(restart, "launch_agent_pid", lambda: 4242)

    capability = asyncio.run(
        detect_restart_capability(
            pid_path=tmp_path / "server.pid",
            current_pid=4242,
        )
    )

    assert capability.mode == LAUNCH_AGENT_MODE


def test_background_server_is_detected_from_the_pid_file(tmp_path: Path) -> None:
    pid_path = tmp_path / "server.pid"
    pid_path.write_text("4242\n", encoding="utf-8")

    capability = asyncio.run(
        detect_restart_capability(
            pid_path=pid_path,
            current_pid=4242,
            agent_pid=0,
            command_lookup=lambda pid: SERVER_COMMAND,
        )
    )

    assert capability.mode == BACKGROUND_MODE
    assert capability.available is True


def test_a_foreground_server_cannot_restart_itself(tmp_path: Path) -> None:
    capability = asyncio.run(
        detect_restart_capability(
            pid_path=tmp_path / "server.pid",
            current_pid=4242,
            agent_pid=0,
            command_lookup=lambda pid: SERVER_COMMAND,
        )
    )

    assert capability.mode == UNAVAILABLE_MODE
    assert capability.available is False
    assert "cannot restart itself" in capability.detail


def test_a_stale_pid_file_does_not_enable_the_restart(tmp_path: Path) -> None:
    pid_path = tmp_path / "server.pid"
    pid_path.write_text("999\n", encoding="utf-8")

    capability = asyncio.run(
        detect_restart_capability(
            pid_path=pid_path,
            current_pid=4242,
            agent_pid=0,
            command_lookup=lambda pid: SERVER_COMMAND,
        )
    )

    assert capability.mode == UNAVAILABLE_MODE


def test_the_pid_file_must_name_a_running_lumabadger_process(tmp_path: Path) -> None:
    pid_path = tmp_path / "server.pid"
    pid_path.write_text("4242\n", encoding="utf-8")

    capability = asyncio.run(
        detect_restart_capability(
            pid_path=pid_path,
            current_pid=4242,
            agent_pid=0,
            command_lookup=lambda pid: "/usr/bin/true",
        )
    )

    assert capability.mode == UNAVAILABLE_MODE


def test_an_unreadable_process_command_does_not_hide_the_restart(
    tmp_path: Path,
) -> None:
    pid_path = tmp_path / "server.pid"
    pid_path.write_text("4242\n", encoding="utf-8")

    capability = asyncio.run(
        detect_restart_capability(
            pid_path=pid_path,
            current_pid=4242,
            agent_pid=0,
            command_lookup=lambda pid: None,
        )
    )

    assert capability.mode == BACKGROUND_MODE
    assert capability.available is True


def test_an_unreadable_pid_file_does_not_enable_the_restart(
    tmp_path: Path,
) -> None:
    pid_path = tmp_path / "server.pid"
    pid_path.write_text("not-a-pid\n", encoding="utf-8")

    capability = asyncio.run(
        detect_restart_capability(
            pid_path=pid_path,
            current_pid=4242,
            agent_pid=0,
            command_lookup=lambda pid: SERVER_COMMAND,
        )
    )

    assert capability.mode == UNAVAILABLE_MODE


def test_the_background_restart_command_uses_the_cli(tmp_path: Path) -> None:
    config_path = tmp_path / "config.yaml"

    command = background_restart_command(config_path)

    assert command[1:3] == ["-m", "lumabadger_server.cli"]
    assert command[3] == "--config"
    assert command[4] == str(config_path.resolve())
    assert command[5:] == ["server", "restart"]
