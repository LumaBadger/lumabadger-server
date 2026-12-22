"""Diagnostics collected for `lumabadger-server status --doctor`.

The report is what a user pastes into a GitHub issue, so it is deliberately
explicit: every line says what was checked and what the answer was, and no
line contains a secret. The source read probe lives here so the admin window
can reuse it when it checks a source.
"""

import json
import os
import platform
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

from lumabadger_server import __version__, runtime
from lumabadger_server.config import AppConfig
from lumabadger_server.macos.launch_agent import launch_agent_pid
from lumabadger_server.media.binaries import (
    FFmpegManager,
    managed_build_architecture,
    resolve_binary_paths,
    unsupported_platform_message,
)

SOURCE_READABLE = "readable"
SOURCE_PERMISSION_DENIED = "permission denied"
SOURCE_MISSING = "missing"
SOURCE_NOT_A_DIRECTORY = "not a directory"


@dataclass(frozen=True)
class ReportSection:
    """One titled group of report lines."""

    title: str
    lines: tuple[str, ...]


def human_size(size: int) -> str:
    """Format a byte count for humans."""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def directory_size(path: Path) -> int:
    """Return the total size of the files under a directory."""
    total = 0
    try:
        for root, _directories, files in os.walk(path):
            for name in files:
                try:
                    total += (Path(root) / name).stat().st_size
                except OSError:
                    continue
    except OSError:
        return total
    return total


def database_integrity(database_path: Path) -> str:
    """Run SQLite's integrity check and describe the result."""
    if not database_path.is_file():
        return "missing"
    try:
        connection = sqlite3.connect(f"file:{database_path}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        return f"unreadable ({exc})"
    try:
        row = connection.execute("PRAGMA integrity_check").fetchone()
    except sqlite3.Error as exc:
        return f"unreadable ({exc})"
    finally:
        connection.close()
    if row is None:
        return "unknown"
    result = str(row[0])
    return "ok" if result == "ok" else result


def probe_source(path: str | Path) -> str:
    """Describe whether a source folder can be read."""
    folder = Path(path).expanduser()
    try:
        next(folder.iterdir(), None)
    except FileNotFoundError:
        return SOURCE_MISSING
    except NotADirectoryError:
        return SOURCE_NOT_A_DIRECTORY
    except PermissionError:
        return SOURCE_PERMISSION_DENIED
    except OSError:
        return SOURCE_PERMISSION_DENIED
    return SOURCE_READABLE


def _file_mode(path: Path) -> str:
    try:
        return oct(path.stat().st_mode & 0o777)
    except OSError:
        return "unknown"


def _macos_version() -> str:
    if sys.platform != "darwin":
        return platform.platform()
    try:
        release = platform.mac_ver()[0]
    except OSError:
        release = ""
    return f"macOS {release or 'unknown'} ({platform.machine()})"


def _configuration_lines(
    config_path: Path,
    config: AppConfig | None,
) -> list[str]:
    lines: list[str] = []
    if config is None:
        state = "missing" if not config_path.is_file() else "invalid"
        lines.append(f"State: {state}")
        return lines
    lines.append("State: valid")
    lines.append(f"Config version: {config.config_version}")
    lines.append(f"Port: {config.server.port}")
    lines.append(f"Local discovery: {config.network.local_discovery}")
    lines.append(f"Remote access: {config.network.remote_access_enabled}")
    lines.append(f"Sources: {len(config.sources)}")
    return lines


def _binary_lines(config: AppConfig | None) -> list[str]:
    status = FFmpegManager().status()
    overrides = config.binaries if config is not None else None
    resolved = resolve_binary_paths(
        overrides.ffmpeg if overrides else None,
        overrides.ffprobe if overrides else None,
    )
    lines = [
        f"Managed version: {status.version}",
        f"Architecture: {status.architecture}",
        f"ffmpeg: {'resolved' if Path(resolved.ffmpeg).is_file() else 'unresolved'}",
        f"ffprobe: {'resolved' if Path(resolved.ffprobe).is_file() else 'unresolved'}",
        f"ffmpeg installed: {'yes' if status.ffmpeg_installed else 'no'}",
        f"ffprobe installed: {'yes' if status.ffprobe_installed else 'no'}",
        f"ffmpeg override: {'yes' if overrides and overrides.ffmpeg else 'no'}",
        f"ffprobe override: {'yes' if overrides and overrides.ffprobe else 'no'}",
    ]
    if managed_build_architecture() is None:
        lines.insert(
            3, f"Managed binaries: unavailable ({unsupported_platform_message()})"
        )
    return lines


def _database_lines() -> list[str]:
    database_path = runtime.database_path()
    lines: list[str] = []
    if database_path.is_file():
        lines.append(f"Size: {human_size(database_path.stat().st_size)}")
    integrity = database_integrity(database_path)
    safe = integrity if integrity in {"ok", "missing", "unknown"} else "check failed"
    lines.append(f"Integrity: {safe}")
    return lines


def _identifier_store_lines() -> list[str]:
    """Report aggregate metadata only, never stored paths or identifiers."""
    lines: list[str] = []
    try:
        with runtime.identifier_store_path().open(encoding="utf-8") as store:
            lines.append(f"Size: {human_size(os.fstat(store.fileno()).st_size)}")
            payload = json.load(store)
    except FileNotFoundError:
        return ["State: missing"]
    except OSError:
        return [*lines, "State: unreadable"]
    except (ValueError, RecursionError):
        return [*lines, "State: invalid JSON"]

    if not isinstance(payload, dict) or not isinstance(
        payload.get("identifiers"), dict
    ):
        return [*lines, "State: invalid format"]
    version = payload.get("version")
    return [
        *lines,
        "State: readable",
        f"Format version: {version if type(version) is int else 'unknown'}",
        f"Entries: {len(payload['identifiers'])}",
    ]


def _storage_lines() -> list[str]:
    cache = runtime.cache_directory()
    transcode = runtime.transcode_directory()
    return [
        f"Cache size: {human_size(directory_size(cache))}",
        f"Transcode size: {human_size(directory_size(transcode))}",
    ]


def _admin_socket_lines() -> list[str]:
    socket_path = runtime.admin_socket_path()
    lines: list[str] = []
    if socket_path.exists():
        lines.append(f"Mode: {_file_mode(socket_path)}")
    else:
        lines.append("State: not present")
    return lines


def _launch_agent_lines() -> list[str]:
    plist_path = runtime.launch_agent_plist_path()
    lines: list[str] = []
    lines.append(f"Installed: {'yes' if plist_path.is_file() else 'no'}")
    pid = launch_agent_pid()
    lines.append(f"Loaded: {'yes' if pid is not None else 'no'}")
    if pid is not None:
        lines.append(f"PID: {pid}")
    return lines


def _source_lines(config: AppConfig | None) -> list[str]:
    if config is None or not config.sources:
        return ["No sources configured."]
    lines: list[str] = []
    for index, source in enumerate(config.sources, start=1):
        lines.append(f"Source {index}")
        lines.append(f"  Enabled: {'yes' if source.enabled else 'no'}")
        lines.append(f"  Read: {probe_source(source.path)}")
    return lines


def build_report(
    *,
    config_path: Path,
    config: AppConfig | None,
    capability_version: int | None = None,
    reachable: bool = False,
) -> list[ReportSection]:
    """Collect the diagnostic sections for the report."""
    capability = "unknown" if capability_version is None else str(capability_version)
    return [
        ReportSection(
            "Server",
            (
                f"Package version: {__version__}",
                f"Capability version: {capability}",
                f"Python: {platform.python_version()}",
                f"Platform: {_macos_version()}",
                f"Server: {'running' if reachable else 'not running'}",
            ),
        ),
        ReportSection(
            "Configuration",
            tuple(_configuration_lines(config_path, config)),
        ),
        ReportSection("Media binaries", tuple(_binary_lines(config))),
        ReportSection("Database", tuple(_database_lines())),
        ReportSection("media_identifiers.json", tuple(_identifier_store_lines())),
        ReportSection("Storage", tuple(_storage_lines())),
        ReportSection("Admin socket", tuple(_admin_socket_lines())),
        ReportSection("LaunchAgent", tuple(_launch_agent_lines())),
        ReportSection("Sources", tuple(_source_lines(config))),
    ]


def format_report(sections: list[ReportSection]) -> str:
    """Render the report as a fenced block ready to paste into an issue."""
    lines = ["```text"]
    for section in sections:
        lines.append(f"== {section.title} ==")
        lines.extend(section.lines)
        lines.append("")
    lines.append("```")
    return "\n".join(lines)
