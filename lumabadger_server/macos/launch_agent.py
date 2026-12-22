"""LaunchAgent generation and launchctl management for macOS."""

import os
import plistlib
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

from lumabadger_server import runtime

_STANDARD_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

LaunchctlRunner = Callable[[list[str]], None]
LaunchctlQueryRunner = Callable[[list[str]], tuple[int, str]]

_PID_PATTERN = re.compile(r"^[ \t]*pid = (\d+)[ \t]*$", re.MULTILINE)


class LaunchAgentError(Exception):
    """Raised when the LaunchAgent cannot be installed or controlled."""


def _gui_domain() -> str:
    return f"gui/{os.getuid()}"


def _is_executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def resolve_server_executable(explicit: str | Path | None = None) -> Path:
    """Return the absolute path launchd should invoke."""
    if explicit is not None:
        path = Path(explicit).expanduser()
        if not _is_executable(path):
            raise LaunchAgentError(f"Server executable is not runnable: {path}")
        return path.resolve()

    discovered = shutil.which("lumabadger-server")
    if discovered:
        return Path(discovered).resolve()

    candidate = Path.home() / ".local" / "bin" / "lumabadger-server"
    if _is_executable(candidate):
        return candidate.resolve()

    raise LaunchAgentError(
        "Could not locate the lumabadger-server executable; pass --executable"
    )


def build_launch_agent_plist(
    *,
    executable: str | Path,
    config_path: str | Path,
    label: str = runtime.LAUNCH_AGENT_LABEL,
    working_directory: str | Path | None = None,
    stdout_path: str | Path | None = None,
    stderr_path: str | Path | None = None,
) -> str:
    """Render the LaunchAgent plist for the server."""
    logs = runtime.log_directory()
    payload: dict[str, object] = {
        "Label": label,
        "ProgramArguments": [
            str(executable),
            "--config",
            str(config_path),
            "server",
        ],
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ProcessType": "Background",
        "ThrottleInterval": 10,
        "WorkingDirectory": str(
            Path(working_directory)
            if working_directory is not None
            else runtime.application_support_directory()
        ),
        "StandardOutPath": str(stdout_path or os.devnull),
        "StandardErrorPath": str(stderr_path or logs / "server.error.log"),
        "EnvironmentVariables": {"PATH": _STANDARD_PATH},
    }
    return plistlib.dumps(payload, fmt=plistlib.FMT_XML, sort_keys=True).decode("utf-8")


def _run_launchctl(arguments: list[str]) -> None:
    try:
        completed = subprocess.run(
            ["launchctl", *arguments],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise LaunchAgentError(f"Could not run launchctl: {exc}") from exc
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise LaunchAgentError(
            f"launchctl {' '.join(arguments)} failed: {detail or completed.returncode}"
        )


def _query_launchctl(arguments: list[str]) -> tuple[int, str]:
    try:
        completed = subprocess.run(
            ["launchctl", *arguments],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise LaunchAgentError(f"Could not run launchctl: {exc}") from exc
    return completed.returncode, completed.stdout


def launch_agent_pid(
    *,
    label: str = runtime.LAUNCH_AGENT_LABEL,
    runner: LaunchctlQueryRunner | None = None,
) -> int | None:
    """Return the PID launchd runs for the agent, or None when it is not loaded."""
    query = runner or _query_launchctl
    try:
        returncode, output = query(["print", f"{_gui_domain()}/{label}"])
    except LaunchAgentError:
        return None
    if returncode != 0:
        return None
    match = _PID_PATTERN.search(output)
    if match is None:
        return None
    return int(match.group(1))


def install_launch_agent(
    *,
    config_path: str | Path,
    executable: str | Path | None = None,
    plist_path: str | Path | None = None,
    runner: LaunchctlRunner | None = None,
) -> Path:
    """Write the plist and load it into the current user's launchd domain."""
    resolved_executable = resolve_server_executable(executable)
    target = (
        Path(plist_path)
        if plist_path is not None
        else runtime.launch_agent_plist_path()
    )
    for directory in (
        runtime.application_support_directory(),
        runtime.log_directory(),
        target.parent,
    ):
        runtime.ensure_directory(directory)

    target.write_text(
        build_launch_agent_plist(
            executable=resolved_executable,
            config_path=Path(config_path).expanduser(),
        ),
        encoding="utf-8",
    )

    launch = runner or _run_launchctl
    try:
        launch(["bootout", f"{_gui_domain()}/{runtime.LAUNCH_AGENT_LABEL}"])
    except LaunchAgentError:
        pass
    launch(["bootstrap", _gui_domain(), str(target)])
    launch(["enable", f"{_gui_domain()}/{runtime.LAUNCH_AGENT_LABEL}"])
    return target


def uninstall_launch_agent(
    *,
    plist_path: str | Path | None = None,
    runner: LaunchctlRunner | None = None,
) -> Path:
    """Unload the agent and delete its plist."""
    target = (
        Path(plist_path)
        if plist_path is not None
        else runtime.launch_agent_plist_path()
    )
    launch = runner or _run_launchctl
    try:
        launch(["bootout", f"{_gui_domain()}/{runtime.LAUNCH_AGENT_LABEL}"])
    except LaunchAgentError:
        pass
    target.unlink(missing_ok=True)
    return target


def restart_launch_agent(
    *,
    label: str = runtime.LAUNCH_AGENT_LABEL,
    runner: LaunchctlRunner | None = None,
) -> None:
    """Restart the loaded agent in place."""
    launch = runner or _run_launchctl
    launch(["kickstart", "-k", f"{_gui_domain()}/{label}"])
