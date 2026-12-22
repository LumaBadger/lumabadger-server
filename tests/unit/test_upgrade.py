"""Tests for the one-command upgrade of an installed LumaBadger Server."""

import subprocess
import sys
from pathlib import Path

import pytest

from lumabadger_server import upgrade
from lumabadger_server.macos.launch_agent import LaunchAgentError

UV_PATH = "/usr/local/bin/uv"


def _completed(
    stdout: str = "",
    stderr: str = "",
    returncode: int = 0,
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=["uv"],
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
    )


class FakeRunner:
    """A stand-in for the commands the upgrade runs."""

    def __init__(
        self,
        *,
        bin_directory: Path,
        versions: list[str] | None = None,
        upgrade_result: subprocess.CompletedProcess[str] | None = None,
        refresh_result: subprocess.CompletedProcess[str] | None = None,
    ) -> None:
        self.bin_directory = bin_directory
        self.versions = versions or ["0.8.0"]
        self.upgrade_result = upgrade_result
        self.refresh_result = refresh_result
        self.commands: list[list[str]] = []
        self._list_calls = 0

    async def __call__(self, command: list[str]) -> subprocess.CompletedProcess[str]:
        self.commands.append(command)
        if command[1:3] == ["tool", "dir"]:
            return _completed(stdout=f"{self.bin_directory}\n")
        if command[1:3] == ["tool", "list"]:
            index = min(self._list_calls, len(self.versions) - 1)
            self._list_calls += 1
            return _completed(stdout=f"lumabadger-server v{self.versions[index]}\n")
        if command[1:3] == ["tool", "upgrade"]:
            return self.upgrade_result or _completed(stdout="Upgraded\n")
        return self.refresh_result or _completed(
            stdout="ffmpeg 9.1 matches the pinned 9.1\n"
        )


@pytest.fixture
def installed_tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Pretend LumaBadger is installed as a uv tool."""
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    shim = bin_directory / upgrade.TOOL_NAME
    shim.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [str(shim), "upgrade"])
    monkeypatch.setattr(upgrade.shutil, "which", lambda name: UV_PATH)
    monkeypatch.setattr(
        upgrade.runtime,
        "default_config_path",
        lambda: tmp_path / "missing" / "config.yaml",
    )
    return shim


async def test_upgrade_reports_the_new_version_and_restarts_the_agent(
    installed_tool: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plist_path = tmp_path / "com.lumabadger.server.plist"
    plist_path.write_text("<plist/>", encoding="utf-8")
    monkeypatch.setattr(upgrade.runtime, "launch_agent_plist_path", lambda: plist_path)
    restarts: list[bool] = []
    runner = FakeRunner(
        bin_directory=installed_tool.parent,
        versions=["0.8.0", "0.9.0"],
    )

    outcome = await upgrade.upgrade_installed_tool(
        runner=runner,
        agent_restarter=lambda: restarts.append(True),
    )

    assert outcome.previous_version == "0.8.0"
    assert outcome.new_version == "0.9.0"
    assert outcome.agent_restarted is True
    assert restarts == [True]
    assert [UV_PATH, "tool", "upgrade", "lumabadger-server"] in runner.commands
    assert [str(installed_tool), "ffmpeg", "ensure-current"] in runner.commands
    assert any(
        "Upgraded lumabadger-server 0.8.0 to 0.9.0" in message
        for message in outcome.messages
    )


async def test_upgrade_refreshes_the_binaries_with_the_configuration(
    installed_tool: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_path = tmp_path / "config.yaml"
    config_path.write_text("config_version: 2\n", encoding="utf-8")
    monkeypatch.setattr(upgrade.runtime, "default_config_path", lambda: config_path)
    monkeypatch.setattr(
        upgrade.runtime,
        "launch_agent_plist_path",
        lambda: tmp_path / "missing.plist",
    )
    runner = FakeRunner(bin_directory=installed_tool.parent)

    outcome = await upgrade.upgrade_installed_tool(runner=runner)

    assert outcome.agent_restarted is False
    assert [
        str(installed_tool),
        "ffmpeg",
        "ensure-current",
        "--config",
        str(config_path),
    ] in runner.commands
    assert any(
        "The LaunchAgent is not installed" in message for message in outcome.messages
    )


async def test_upgrade_refuses_when_the_tool_is_not_installed_as_a_uv_tool(
    installed_tool: Path,
    tmp_path: Path,
) -> None:
    runner = FakeRunner(bin_directory=tmp_path / "elsewhere")

    with pytest.raises(upgrade.UpgradeError) as failure:
        await upgrade.upgrade_installed_tool(runner=runner)

    assert "not installed as a uv tool" in str(failure.value)
    assert 'uv tool install "lumabadger-server[ui]"' in str(failure.value)
    assert not any(command[1:3] == ["tool", "upgrade"] for command in runner.commands)


async def test_upgrade_reports_a_failed_package_upgrade(
    installed_tool: Path,
) -> None:
    runner = FakeRunner(
        bin_directory=installed_tool.parent,
        upgrade_result=_completed(stderr="network error\n", returncode=1),
    )

    with pytest.raises(upgrade.UpgradeError) as failure:
        await upgrade.upgrade_installed_tool(runner=runner)

    assert "network error" in str(failure.value)


async def test_upgrade_reports_a_failed_agent_restart(
    installed_tool: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plist_path = tmp_path / "com.lumabadger.server.plist"
    plist_path.write_text("<plist/>", encoding="utf-8")
    monkeypatch.setattr(upgrade.runtime, "launch_agent_plist_path", lambda: plist_path)
    runner = FakeRunner(bin_directory=installed_tool.parent)

    def _fail() -> None:
        raise LaunchAgentError("launchctl is unavailable")

    with pytest.raises(upgrade.UpgradeError) as failure:
        await upgrade.upgrade_installed_tool(runner=runner, agent_restarter=_fail)

    assert "could not be restarted" in str(failure.value)
    assert "launchctl is unavailable" in str(failure.value)


async def test_installed_tool_version_reads_the_uv_listing(
    installed_tool: Path,
) -> None:
    runner = FakeRunner(bin_directory=installed_tool.parent, versions=["0.8.0"])

    assert await upgrade.installed_tool_version("uv", runner) == "0.8.0"


def test_uv_executable_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(upgrade.shutil, "which", lambda name: None)

    with pytest.raises(upgrade.UpgradeError) as failure:
        upgrade.uv_executable()

    assert "uv is required" in str(failure.value)
