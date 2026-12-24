"""Filesystem locations for LumaBadger's macOS runtime state."""

import os
from pathlib import Path

APPLICATION_DIRECTORY_NAME = "LumaBadger"
LAUNCH_AGENT_LABEL = "com.lumabadger.server"
HOME_ENVIRONMENT_VARIABLE = "LUMABADGER_HOME"


def application_support_directory() -> Path:
    """Return the directory that holds configuration, caches, and state."""
    override = os.environ.get(HOME_ENVIRONMENT_VARIABLE)
    if override:
        return Path(override).expanduser()
    return Path.home() / "Library" / "Application Support" / APPLICATION_DIRECTORY_NAME


def config_directory() -> Path:
    """Return the directory that holds the active configuration file."""
    return application_support_directory() / "config"


def default_config_path() -> Path:
    """Return the standard configuration file path."""
    return config_directory() / "config.yaml"


def binary_directory() -> Path:
    """Return the directory that holds managed helper binaries."""
    return application_support_directory() / "bin"


def database_directory() -> Path:
    """Return the directory that holds the SQLite database."""
    return application_support_directory() / "database"


def database_path() -> Path:
    """Return the standard SQLite database path."""
    return database_directory() / "lumabadger.db"


def cache_directory() -> Path:
    """Return the root of the on-disk media caches."""
    return application_support_directory() / "cache"


def thumbnail_cache_directory() -> Path:
    """Return the thumbnail cache directory."""
    return cache_directory() / "thumbnails"


def subtitle_cache_directory() -> Path:
    """Return the subtitle cache directory."""
    return cache_directory() / "subtitles"


def download_cache_directory() -> Path:
    """Return the offline download cache directory."""
    return cache_directory() / "downloads"


def transcode_directory() -> Path:
    """Return the root of the HLS transcode scratch directories."""
    return application_support_directory() / "transcode"


def log_directory() -> Path:
    """Return the directory that holds server logs."""
    return application_support_directory() / "logs"


def server_pid_path() -> Path:
    """Return the file that records the background server process ID."""
    return application_support_directory() / "server.pid"


def admin_socket_path() -> Path:
    """Return the Unix domain socket used by the local admin service."""
    return application_support_directory() / "admin.sock"


def launch_agents_directory() -> Path:
    """Return the per-user LaunchAgents directory."""
    return Path.home() / "Library" / "LaunchAgents"


def launch_agent_plist_path() -> Path:
    """Return the LaunchAgent plist path for the server."""
    return launch_agents_directory() / f"{LAUNCH_AGENT_LABEL}.plist"


def identifier_store_path(database: Path | None = None) -> Path:
    """Return the identifier sidecar next to the active SQLite database."""
    return (database or database_path()).with_name("media_identifiers.json")


def ensure_directory(path: str | Path) -> Path:
    """Create a directory (and parents) if needed and return it."""
    directory = Path(path).expanduser()
    directory.mkdir(parents=True, exist_ok=True)
    return directory
