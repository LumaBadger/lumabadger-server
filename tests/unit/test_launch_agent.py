"""LaunchAgent tests."""

import os
import plistlib
from pathlib import Path

import pytest

from lumabadger_server import runtime
from lumabadger_server.macos.launch_agent import (
    LaunchAgentError,
    build_launch_agent_plist,
    install_launch_agent,
    launch_agent_pid,
    resolve_server_executable,
    restart_launch_agent,
    uninstall_launch_agent,
)


def test_build_plist_sets_run_at_load_and_logs(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(runtime, "application_support_directory", lambda: tmp_path)
    monkeypatch.setattr(runtime, "log_directory", lambda: tmp_path / "logs")

    content = build_launch_agent_plist(
        executable="/usr/local/bin/lumabadger-server",
        config_path=tmp_path / "config.yaml",
    )
    payload = plistlib.loads(content.encode("utf-8"))

    assert payload["Label"] == "com.lumabadger.server"
    assert payload["ProgramArguments"] == [
        "/usr/local/bin/lumabadger-server",
        "--config",
        str(tmp_path / "config.yaml"),
        "server",
    ]
    assert payload["RunAtLoad"] is True
    assert payload["StandardOutPath"] == os.devnull
    assert payload["StandardErrorPath"] == str(tmp_path / "logs" / "server.error.log")


def test_install_writes_plist_and_bootstraps(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(runtime, "application_support_directory", lambda: tmp_path)
    monkeypatch.setattr(runtime, "log_directory", lambda: tmp_path / "logs")
    executable = tmp_path / "lumabadger-server"
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.chmod(0o755)
    plist_path = tmp_path / "LaunchAgents" / "com.lumabadger.server.plist"
    calls: list[list[str]] = []

    result = install_launch_agent(
        config_path=tmp_path / "config.yaml",
        executable=executable,
        plist_path=plist_path,
        runner=calls.append,
    )

    assert result == plist_path
    payload = plistlib.loads(plist_path.read_bytes())
    assert payload["ProgramArguments"][0] == str(executable.resolve())
    assert calls[0] == ["bootout", f"gui/{os.getuid()}/com.lumabadger.server"]
    assert calls[1] == ["bootstrap", f"gui/{os.getuid()}", str(plist_path)]
    assert calls[2] == ["enable", f"gui/{os.getuid()}/com.lumabadger.server"]


def test_uninstall_removes_plist(tmp_path: Path) -> None:
    plist_path = tmp_path / "com.lumabadger.server.plist"
    plist_path.write_text("x", encoding="utf-8")
    calls: list[list[str]] = []

    uninstall_launch_agent(plist_path=plist_path, runner=calls.append)

    assert not plist_path.exists()
    assert calls == [["bootout", f"gui/{os.getuid()}/com.lumabadger.server"]]


def test_restart_kickstarts_agent() -> None:
    calls: list[list[str]] = []

    restart_launch_agent(runner=calls.append)

    assert calls == [["kickstart", "-k", f"gui/{os.getuid()}/com.lumabadger.server"]]


def test_resolve_rejects_missing_executable(tmp_path: Path) -> None:
    with pytest.raises(LaunchAgentError, match="not runnable"):
        resolve_server_executable(tmp_path / "missing")


def test_launch_agent_pid_reads_the_running_pid() -> None:
    calls: list[list[str]] = []

    def runner(arguments: list[str]) -> tuple[int, str]:
        calls.append(arguments)
        return 0, "com.lumabadger.server = {\n\tactive count = 1\n\tpid = 4242\n}\n"

    pid = launch_agent_pid(runner=runner)

    assert pid == 4242
    assert calls == [["print", f"gui/{os.getuid()}/com.lumabadger.server"]]


def test_launch_agent_pid_is_none_when_the_agent_is_not_loaded() -> None:
    pid = launch_agent_pid(runner=lambda arguments: (113, "Could not find service"))

    assert pid is None


def test_launch_agent_pid_is_none_without_a_pid_line() -> None:
    pid = launch_agent_pid(
        runner=lambda arguments: (0, "com.lumabadger.server = {\n}\n")
    )

    assert pid is None
