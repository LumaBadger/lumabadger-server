"""Decide whether the running server can restart itself, and how.

The admin window can only offer a restart when the server knows how to come
back: either launchd runs it and can kickstart it again, or it was started in
the background and the CLI can stop it and start a fresh copy. A server that
was started in the foreground has neither, so the window must not pretend a
restart is possible.
"""

import asyncio
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from lumabadger_server import runtime
from lumabadger_server.macos.launch_agent import launch_agent_pid

LAUNCH_AGENT_MODE = "launch_agent"
BACKGROUND_MODE = "background"
UNAVAILABLE_MODE = "unavailable"

_SERVER_MARKER = "lumabadger"


@dataclass(frozen=True)
class RestartCapability:
    """Whether this process can restart the server, and how."""

    mode: str
    detail: str

    @property
    def available(self) -> bool:
        """Report whether a restart can be carried out from here."""
        return self.mode in {LAUNCH_AGENT_MODE, BACKGROUND_MODE}


async def detect_restart_capability(
    *,
    pid_path: Path | None = None,
    current_pid: int | None = None,
    agent_pid: int | None = None,
    command_lookup: Callable[[int], str | None] | None = None,
) -> RestartCapability:
    """Work out whether this server can restart itself.

    ``agent_pid`` is the PID launchd runs for the LumaBadger LaunchAgent; it is
    detected when omitted, and ``0`` states that no agent is loaded.
    """
    pid = os.getpid() if current_pid is None else current_pid
    if agent_pid is None:
        agent_pid = await asyncio.to_thread(launch_agent_pid)
    if agent_pid == pid:
        return RestartCapability(
            LAUNCH_AGENT_MODE,
            "The server runs under the LumaBadger LaunchAgent.",
        )
    recorded = _recorded_pid(
        pid_path if pid_path is not None else runtime.server_pid_path()
    )
    if recorded == pid:
        lookup = command_lookup if command_lookup is not None else _process_command
        command = await asyncio.to_thread(lookup, pid)
        if command is None or _SERVER_MARKER in command.lower():
            return RestartCapability(
                BACKGROUND_MODE,
                "The server runs in the background and can restart itself.",
            )
    return RestartCapability(
        UNAVAILABLE_MODE,
        "This server was not started by the LaunchAgent or in the background, "
        "so it cannot restart itself.",
    )


def background_restart_command(config_path: Path) -> list[str]:
    """Build the CLI command that restarts the background server."""
    return [
        sys.executable,
        "-m",
        "lumabadger_server.cli",
        "--config",
        str(Path(config_path).expanduser().resolve()),
        "server",
        "restart",
    ]


async def spawn_background_restart(config_path: Path) -> None:
    """Hand the restart to the CLI so a fresh background server takes over.

    The helper runs in its own session, so it survives this process exiting
    while it stops the current server and starts the replacement.
    """
    command = background_restart_command(config_path)
    log_directory = runtime.ensure_directory(runtime.log_directory())
    error_path = log_directory / "server.error.log"
    with error_path.open("ab") as error_file:
        await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=error_file,
            stderr=error_file,
            start_new_session=True,
        )


def _recorded_pid(pid_path: Path) -> int | None:
    try:
        raw_pid = pid_path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    try:
        pid = int(raw_pid)
    except ValueError:
        return None
    return pid if pid > 0 else None


def _process_command(pid: int) -> str | None:
    """Return a process command line, or None when it cannot be read.

    A None result means the lookup failed or the process is gone, so it is
    never proof that the process belongs to another program.
    """
    try:
        completed = subprocess.run(
            ["ps", "-p", str(pid), "-o", "command="],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    command = completed.stdout.strip()
    return command or None
