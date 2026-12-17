"""Diagnostics collected for `openvideo-server status --doctor`.

The report is what a user pastes into a GitHub issue, so it is deliberately
explicit: every line says what was checked and what the answer was, and no
line contains a secret. The source read probe lives here so the admin window
can reuse it when it checks a source.
"""

import os
import platform
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

from openvideo_server import __version__, runtime
from openvideo_server.config import AppConfig
from openvideo_server.macos.launch_agent import launch_agent_pid
from openvideo_server.media.binaries import (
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
    if not folder.exists():
        return SOURCE_MISSING
    if not folder.is_dir():
        return SOURCE_NOT_A_DIRECTORY
    try:
        next(folder.iterdir(), None)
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
    config_error: str | None,
) -> list[str]:
    lines = [f"Path: {config_path}"]
    if config is None:
        state = "missing" if not config_path.is_file() else "invalid"
        lines.append(f"State: {state}")
        if config_error:
            lines.append(f"Error: {config_error}")
        return lines
    lines.append("State: valid")
    lines.append(f"Config version: {config.config_version}")
    lines.append(f"Server name: {config.server.name}")
    lines.append(f"Bind address: {config.server.bind_address}")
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
        f"Directory: {status.directory}",
        f"ffmpeg: {resolved.ffmpeg}",
        f"ffprobe: {resolved.ffprobe}",
        f"ffmpeg installed: {'yes' if status.ffmpeg_installed else 'no'}",
        f"ffprobe installed: {'yes' if status.ffprobe_installed else 'no'}",
        f"ffmpeg override: {overrides.ffmpeg if overrides else None}",
        f"ffprobe override: {overrides.ffprobe if overrides else None}",
    ]
    if managed_build_architecture() is None:
        lines.insert(
            3, f"Managed binaries: unavailable ({unsupported_platform_message()})"
        )
    return lines


def _database_lines() -> list[str]:
    database_path = runtime.database_path()
    lines = [f"Path: {database_path}"]
    if database_path.is_file():
        lines.append(f"Size: {human_size(database_path.stat().st_size)}")
    lines.append(f"Integrity: {database_integrity(database_path)}")
    return lines


def _storage_lines() -> list[str]:
    cache = runtime.cache_directory()
    transcode = runtime.transcode_directory()
    logs = runtime.log_directory()
    return [
        f"Cache directory: {cache}",
        f"Cache size: {human_size(directory_size(cache))}",
        f"Transcode directory: {transcode}",
        f"Transcode size: {human_size(directory_size(transcode))}",
        f"Log directory: {logs}",
    ]


def _admin_socket_lines() -> list[str]:
    socket_path = runtime.admin_socket_path()
    lines = [f"Path: {socket_path}"]
    if socket_path.exists():
        lines.append(f"Mode: {_file_mode(socket_path)}")
    else:
        lines.append("State: not present")
    return lines


def _launch_agent_lines() -> list[str]:
    plist_path = runtime.launch_agent_plist_path()
    lines = [f"Plist: {plist_path}"]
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
    for source in config.sources:
        lines.append(f"{source.name} ({source.id}): {source.path}")
        lines.append(f"  Enabled: {'yes' if source.enabled else 'no'}")
        lines.append(f"  Read: {probe_source(source.path)}")
    return lines


def build_report(
    *,
    config_path: Path,
    config: AppConfig | None,
    config_error: str | None = None,
    capability_version: int | None = None,
    server_summary: str | None = None,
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
                f"Application support: {runtime.application_support_directory()}",
                f"Server: {server_summary or 'not running'}",
            ),
        ),
        ReportSection(
            "Configuration",
            tuple(_configuration_lines(config_path, config, config_error)),
        ),
        ReportSection("Media binaries", tuple(_binary_lines(config))),
        ReportSection("Database", tuple(_database_lines())),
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
