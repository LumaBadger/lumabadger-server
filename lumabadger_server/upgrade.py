"""One-command upgrades for a LumaBadger Server installed as a uv tool."""

import asyncio
import shutil
import subprocess
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

from lumabadger_server import runtime
from lumabadger_server.macos.launch_agent import LaunchAgentError, restart_launch_agent

TOOL_NAME = "lumabadger-server"
UV_EXECUTABLE = "uv"


class UpgradeError(Exception):
    """Raised when the upgrade cannot be completed."""


CommandRunner = Callable[[list[str]], Awaitable[subprocess.CompletedProcess[str]]]
AgentRestarter = Callable[[], None]


@dataclass(frozen=True)
class UpgradeOutcome:
    """What an upgrade did."""

    previous_version: str | None
    new_version: str | None
    agent_restarted: bool
    messages: list[str] = field(default_factory=list)


async def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    """Run a command and capture its output."""
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        raise UpgradeError(f"Could not run {command[0]}: {exc}") from exc
    stdout, stderr = await process.communicate()
    return subprocess.CompletedProcess(
        args=command,
        returncode=process.returncode if process.returncode is not None else 0,
        stdout=stdout.decode("utf-8", "replace"),
        stderr=stderr.decode("utf-8", "replace"),
    )


def _detail(result: subprocess.CompletedProcess[str]) -> str:
    """Return the most useful message from a finished command."""
    return (
        result.stderr.strip()
        or result.stdout.strip()
        or f"exit code {result.returncode}"
    )


def uv_executable() -> str:
    """Return the path to the uv executable."""
    discovered = shutil.which(UV_EXECUTABLE)
    if discovered is None:
        raise UpgradeError(
            "uv is required to upgrade LumaBadger Server. Install it from "
            "https://docs.astral.sh/uv/ and try again."
        )
    return discovered


async def uv_tool_bin_directory(uv: str, runner: CommandRunner) -> Path:
    """Return the directory uv installs tool executables into."""
    result = await runner([uv, "tool", "dir", "--bin"])
    if result.returncode != 0:
        raise UpgradeError(f"'uv tool dir --bin' failed: {_detail(result)}")
    directory = result.stdout.strip()
    if not directory:
        raise UpgradeError("'uv tool dir --bin' did not report a directory.")
    return Path(directory)


async def installed_tool_version(uv: str, runner: CommandRunner) -> str | None:
    """Return the installed tool version reported by uv."""
    result = await runner([uv, "tool", "list"])
    if result.returncode != 0:
        return None
    for line in result.stdout.splitlines():
        name, _, version = line.strip().partition(" ")
        if name == TOOL_NAME and version.startswith("v"):
            return version[1:]
    return None


def running_executable() -> Path:
    """Return the path of the installed lumabadger-server executable."""
    candidate = Path(sys.argv[0]).expanduser()
    if candidate.name == TOOL_NAME and candidate.exists():
        return candidate.resolve()
    discovered = shutil.which(TOOL_NAME)
    if discovered:
        return Path(discovered).resolve()
    raise UpgradeError(
        f"Could not locate the {TOOL_NAME} executable. Run the upgrade from an "
        "installed LumaBadger Server."
    )


async def ensure_installed_as_uv_tool(uv: str, runner: CommandRunner) -> Path:
    """Return the shim path when LumaBadger is installed as a uv tool."""
    executable = running_executable()
    bin_directory = await uv_tool_bin_directory(uv, runner)
    try:
        installed = executable.parent.resolve() == bin_directory.resolve()
    except OSError:
        installed = executable.parent == bin_directory
    if not installed:
        raise UpgradeError(
            f"LumaBadger Server is not installed as a uv tool: the running "
            f"executable is {executable}, not in {bin_directory}. Install it "
            f"with 'uv tool install \"{TOOL_NAME}[ui]\"' and run "
            "'lumabadger-server upgrade' again."
        )
    return executable


async def upgrade_installed_tool(
    *,
    config_path: Path | None = None,
    runner: CommandRunner | None = None,
    agent_restarter: AgentRestarter | None = None,
) -> UpgradeOutcome:
    """Upgrade the installed tool, refresh the binaries, and restart the agent."""
    run = runner if runner is not None else _run

    uv = uv_executable()
    executable = await ensure_installed_as_uv_tool(uv, run)
    previous_version = await installed_tool_version(uv, run)

    result = await run([uv, "tool", "upgrade", TOOL_NAME])
    if result.returncode != 0:
        raise UpgradeError(f"'uv tool upgrade {TOOL_NAME}' failed: {_detail(result)}")

    new_version = await installed_tool_version(uv, run)
    messages: list[str] = []
    if previous_version and new_version and previous_version != new_version:
        messages.append(
            f"Upgraded lumabadger-server {previous_version} to {new_version}"
        )
    else:
        messages.append(
            f"lumabadger-server {new_version or previous_version or 'unknown'} "
            "is up to date"
        )

    messages.append(await _refresh_binaries(executable, config_path, run))

    agent_restarted = False
    if runtime.launch_agent_plist_path().is_file():
        try:
            (agent_restarter or restart_launch_agent)()
        except LaunchAgentError as exc:
            raise UpgradeError(
                "The package was upgraded, but the LaunchAgent could not be "
                f"restarted: {exc}"
            ) from exc
        agent_restarted = True
        messages.append("Restarted the LumaBadger LaunchAgent")
    else:
        messages.append("The LaunchAgent is not installed; nothing to restart")

    return UpgradeOutcome(
        previous_version=previous_version,
        new_version=new_version,
        agent_restarted=agent_restarted,
        messages=messages,
    )


async def _refresh_binaries(
    executable: Path,
    config_path: Path | None,
    runner: CommandRunner,
) -> str:
    """Refresh the managed binaries with the newly installed code."""
    command = [str(executable), "ffmpeg", "ensure-current"]
    config = (config_path or runtime.default_config_path()).expanduser()
    if config.is_file():
        command.extend(["--config", str(config)])
    result = await runner(command)
    if result.returncode != 0:
        raise UpgradeError(
            "The package was upgraded, but the media binaries could not be "
            f"refreshed: {_detail(result)}"
        )
    return result.stdout.strip() or "The managed media binaries are current"
