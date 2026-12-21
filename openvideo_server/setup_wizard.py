"""Interactive helper that configures the basics after `openvideo-server setup`.

The wizard asks for the handful of settings a new user needs to get media
serving: the server name, where the server listens, whether it advertises
itself on the local network, and one media source folder. Everything else
stays at the documented defaults and can be changed later in the admin
window.
"""

import ipaddress
import json
import socket
import sys
from dataclasses import dataclass
from pathlib import Path

import click

from openvideo_server.config import (
    AppConfig,
    ConfigError,
    load_config,
    normalize_server_name,
    source_id_from_name,
    write_config,
)

_SETUP_QUESTION = "Would you like me to help you configure some basic settings?"


@dataclass(frozen=True)
class BasicSettings:
    """The answers collected by the basic setup wizard."""

    server_name: str
    bind_address: str
    port: int
    local_discovery: bool
    media_folder: Path | None


def default_server_name() -> str:
    """Return the first label of the machine's hostname as a server name."""
    hostname = socket.gethostname().strip()
    if not hostname:
        return "OpenVideo Server"
    try:
        return normalize_server_name(hostname)
    except ValueError:
        return "OpenVideo Server"


def stdin_is_interactive() -> bool:
    """Report whether the wizard can prompt the user."""
    return sys.stdin.isatty()


def unescape_dragged_path(raw: str) -> str:
    """Clean up a folder path pasted by dragging it into the terminal."""
    candidate = raw.strip()
    if len(candidate) >= 2 and candidate[0] == candidate[-1] and candidate[0] in "\"'":
        candidate = candidate[1:-1]
    return candidate.replace("\\ ", " ")


def resolve_media_folder(raw: str) -> Path:
    """Validate a media folder path and return it as an absolute path."""
    candidate = unescape_dragged_path(raw)
    if not candidate:
        raise ValueError("media folder cannot be empty")
    path = Path(candidate).expanduser()
    if not path.is_absolute():
        raise ValueError("media folder must be an absolute path")
    if ".." in path.parts:
        raise ValueError("media folder cannot contain '..'")
    if not path.exists():
        raise ValueError(f"media folder does not exist: {path}")
    if not path.is_dir():
        raise ValueError(f"media folder is not a directory: {path}")
    return path


def _validate_server_name(value: str) -> str:
    try:
        return normalize_server_name(value)
    except ValueError as exc:
        raise click.BadParameter("enter a server name") from exc


def _validate_bind_address(value: str) -> str:
    candidate = value.strip()
    if candidate == "localhost":
        return candidate
    try:
        ipaddress.ip_address(candidate)
    except ValueError as exc:
        raise click.BadParameter(
            "enter an IP address such as 0.0.0.0 or 127.0.0.1"
        ) from exc
    return candidate


def _validate_port(value: str) -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise click.BadParameter("enter a number between 1 and 65535") from exc
    if not 1 <= port <= 65535:
        raise click.BadParameter("enter a number between 1 and 65535")
    return port


def _prompt_media_folder() -> Path | None:
    click.echo(
        "Drag a folder into this window to add it as a media source, "
        "or press Enter to skip."
    )
    while True:
        raw = click.prompt("Media folder", default="", show_default=False)
        if not raw.strip():
            return None
        try:
            return resolve_media_folder(raw)
        except ValueError as exc:
            click.echo(f"Error: {exc}", err=True)


def collect_basic_settings(config: AppConfig) -> BasicSettings:
    """Ask the user for the basic settings."""
    server_name = str(
        click.prompt(
            "Server name",
            default=default_server_name(),
            value_proc=_validate_server_name,
        )
    ).strip()
    bind_address = str(
        click.prompt(
            "Bind address",
            default=config.server.bind_address,
            value_proc=_validate_bind_address,
        )
    )
    port = int(
        click.prompt(
            "Port number",
            default=str(config.server.port),
            value_proc=_validate_port,
        )
    )
    local_discovery = bool(
        click.confirm(
            "Advertise on the local network?",
            default=config.network.local_discovery,
        )
    )
    return BasicSettings(
        server_name=server_name or default_server_name(),
        bind_address=bind_address,
        port=port,
        local_discovery=local_discovery,
        media_folder=_prompt_media_folder(),
    )


def _unique_source_id(base: str, taken: set[str]) -> str:
    if base not in taken:
        return base
    suffix = 2
    while f"{base}-{suffix}" in taken:
        suffix += 1
    return f"{base}-{suffix}"


def apply_basic_settings(config: AppConfig, settings: BasicSettings) -> AppConfig:
    """Return the configuration with the basic settings applied."""
    data = json.loads(config.model_dump_json(exclude_none=True))
    server = dict(data.get("server") or {})
    server["name"] = settings.server_name
    server["bind_address"] = settings.bind_address
    server["port"] = settings.port
    data["server"] = server

    network = dict(data.get("network") or {})
    network["local_discovery"] = settings.local_discovery
    data["network"] = network

    sources = list(data.get("sources") or [])
    if settings.media_folder is not None:
        name = settings.media_folder.name or str(settings.media_folder)
        sources.append(
            {
                "id": _unique_source_id(
                    source_id_from_name(name),
                    {str(source.get("id")) for source in sources},
                ),
                "name": name,
                "path": str(settings.media_folder),
                "enabled": True,
            }
        )
    data["sources"] = sources
    return AppConfig.model_validate(data)


def configure_basic_settings(config_path: Path) -> AppConfig:
    """Ask for the basic settings and write them to the configuration file."""
    try:
        config = load_config(config_path)
    except (ConfigError, OSError) as exc:
        raise click.ClickException(
            f"Could not read the configuration at {config_path}: {exc}"
        ) from exc
    settings = collect_basic_settings(config)
    updated = apply_basic_settings(config, settings)
    write_config(config_path, updated)
    return updated


def offer_basic_setup(config_path: Path) -> bool:
    """Offer to configure the basic settings; return True when it ran."""
    if not stdin_is_interactive():
        return False
    click.echo()
    if not click.confirm(_SETUP_QUESTION, default=False):
        return False
    configure_basic_settings(config_path)
    click.echo(f"Saved the basic settings to {config_path}")
    click.echo("Run 'openvideo-server server' to start the server.")
    return True
