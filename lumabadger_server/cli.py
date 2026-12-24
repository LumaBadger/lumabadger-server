"""Command-line entry point."""

import asyncio
import json
import logging
import math
import os
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path

import click
import uvicorn
import yaml
from pydantic import ValidationError

from lumabadger_server import __version__, diagnostics, runtime, setup_wizard
from lumabadger_server.admin.client import AdminClient, AdminError
from lumabadger_server.admin.service import PinResponse
from lumabadger_server.config import AppConfig, ConfigError, load_config
from lumabadger_server.macos.launch_agent import (
    LaunchAgentError,
    install_launch_agent,
    restart_launch_agent,
    uninstall_launch_agent,
)
from lumabadger_server.main import create_app
from lumabadger_server.media.binaries import (
    BinaryError,
    FFmpegManager,
    managed_build_architecture,
    refresh_managed_binaries,
    unsupported_platform_message,
)
from lumabadger_server.upgrade import UpgradeError, upgrade_installed_tool

logger = logging.getLogger(__name__)


_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
_LOG_FILE_MAX_BYTES = 5 * 1024 * 1024
_LOG_FILE_BACKUP_COUNT = 5
_LOG_HANDLER_MARKER = "_lumabadger_handler"


def _configure_logging(
    level: str | None = None, *, log_file: Path | None = None
) -> None:
    """Configure application and Uvicorn logging.

    Server processes log to a rotating file so launchd does not need to manage
    growth. Interactive foreground runs also mirror records to the terminal.
    """
    configured = level or os.environ.get("LUMABADGER_LOG_LEVEL") or "INFO"
    numeric_level = getattr(logging, configured.strip().upper(), None)
    if not isinstance(numeric_level, int):
        numeric_level = logging.INFO

    formatter = logging.Formatter(_LOG_FORMAT)
    handlers: list[logging.Handler] = []
    if log_file is not None:
        try:
            runtime.ensure_directory(log_file.parent)
            file_handler = RotatingFileHandler(
                log_file,
                maxBytes=_LOG_FILE_MAX_BYTES,
                backupCount=_LOG_FILE_BACKUP_COUNT,
                encoding="utf-8",
            )
            file_handler.setFormatter(formatter)
            handlers.append(file_handler)
        except OSError as exc:
            print(
                f"Could not open the LumaBadger log file {log_file}: {exc}",
                file=sys.stderr,
            )
    if not handlers or sys.stderr.isatty():
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        handlers.append(stream_handler)

    root = logging.getLogger()
    for existing in list(root.handlers):
        if getattr(existing, _LOG_HANDLER_MARKER, False):
            root.removeHandler(existing)
            existing.close()
    for handler in handlers:
        setattr(handler, _LOG_HANDLER_MARKER, True)
        handler.setLevel(numeric_level)
        root.addHandler(handler)
    root.setLevel(logging.WARNING)
    for name in ("lumabadger_server", "uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).setLevel(numeric_level)


def _resolve_config_path(config_path: Path | None) -> Path:
    path = (config_path or runtime.default_config_path()).expanduser()
    if not path.is_file():
        raise click.ClickException(
            f"Configuration file not found: {path}. "
            "Run 'lumabadger-server setup' to create one."
        )
    return path


def _print_version(config_path: Path | None) -> None:
    """Print the package version and the first diagnostics a bug report needs."""
    click.echo(f"lumabadger-server {__version__}")
    path = (config_path or runtime.default_config_path()).expanduser()
    state = "present" if path.is_file() else "missing"
    click.echo(f"Configuration: {path} ({state})")
    try:
        status = FFmpegManager().status()
    except BinaryError as exc:
        click.echo(f"ffmpeg: unavailable ({exc})")
        return
    if status.ffmpeg_installed:
        click.echo(f"ffmpeg: {status.version} at {status.ffmpeg_path}")
    elif managed_build_architecture() is None:
        click.echo(
            f"ffmpeg: {status.version} not installed ({unsupported_platform_message()})"
        )
    else:
        click.echo(
            f"ffmpeg: {status.version} not installed (run 'lumabadger-server setup')"
        )


@click.group(invoke_without_command=True)
@click.option(
    "--config",
    "config_path",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
    help="Path to the YAML configuration file",
)
@click.option(
    "--version",
    "show_version",
    is_flag=True,
    help="Show version, configuration path, and ffmpeg status",
)
@click.option(
    "--log-level",
    "log_level",
    type=click.Choice(
        ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"], case_sensitive=False
    ),
    default=None,
    help="Log level (defaults to configuration, then INFO)",
)
@click.pass_context
def main(
    ctx: click.Context,
    config_path: Path | None,
    show_version: bool,
    log_level: str | None,
) -> None:
    """Run and administer the LumaBadger server."""
    _configure_logging(log_level)
    ctx.ensure_object(dict)
    ctx.obj["config_path"] = config_path
    ctx.obj["log_level"] = log_level
    if show_version:
        _print_version(config_path)
        return
    if ctx.invoked_subcommand is None:
        ctx.invoke(server, background=False)


@main.group(invoke_without_command=True)
@click.option(
    "--background",
    is_flag=True,
    help="Detach the server and log to the LumaBadger log directory",
)
@click.pass_context
def server(ctx: click.Context, background: bool) -> None:
    """Start or manage the API server (default command)."""
    if ctx.invoked_subcommand is not None:
        return
    config_path = _resolve_config_path(ctx.obj.get("config_path"))
    config = load_config(config_path)
    _configure_logging(
        ctx.obj.get("log_level") or config.logging.level,
        log_file=runtime.log_directory() / "server.log",
    )
    if background:
        _start_background_server(
            config_path, config, log_level=ctx.obj.get("log_level")
        )
        return
    logger.info(
        "Listening on http://%s:%d", config.server.bind_address, config.server.port
    )
    logger.debug("Configuration: %s", config_path)
    logger.debug(
        "Source ids: %s",
        ", ".join(source.id for source in config.sources) or "none",
    )
    uvicorn.run(
        create_app(
            config,
            config_path=config_path.absolute(),
            enable_local_discovery=config.network.local_discovery,
            refresh_binaries=True,
        ),
        host=config.server.bind_address,
        port=config.server.port,
        log_config=None,
    )


@server.command("stop")
def server_stop() -> None:
    """Stop the background server started with --background."""
    _stop_background_server()


@server.command("restart")
@click.pass_context
def server_restart(ctx: click.Context) -> None:
    """Restart the background server started with --background."""
    config_path = _resolve_config_path(ctx.obj.get("config_path"))
    config = load_config(config_path)
    _configure_logging(ctx.obj.get("log_level") or config.logging.level)
    _stop_background_server()
    _start_background_server(config_path, config, log_level=ctx.obj.get("log_level"))


@main.command(hidden=True)
@click.pass_context
def serve(ctx: click.Context) -> None:
    """Deprecated alias for 'server', kept for installed LaunchAgents."""
    ctx.invoke(server, background=False)


@dataclass(frozen=True)
class ServerProbe:
    """What a local request to the running server reported."""

    reachable: bool
    name: str | None = None
    version: str | None = None
    pairing_required: bool | None = None
    pairing_available: bool | None = None
    capability_version: int | None = None
    error: str | None = None


@dataclass(frozen=True)
class PairingPin:
    """A pairing PIN issued by the running server."""

    pin: str
    expires_at: int
    expires_in_seconds: int


def _loopback_base_url(bind_address: str, port: int) -> str:
    """Build a connectable loopback URL from a possibly wildcard bind address."""
    host = bind_address.strip() or "0.0.0.0"
    if host in {"0.0.0.0", "*"}:
        host = "127.0.0.1"
    elif host == "::":
        host = "::1"
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"http://{host}:{port}"


def _probe_url(bind_address: str, port: int) -> str:
    """Build a connectable info URL from a possibly wildcard bind address."""
    return f"{_loopback_base_url(bind_address, port)}/api/v1/server/info"


def _pin_url(bind_address: str, port: int) -> str:
    """Build the local pairing PIN URL for the running server."""
    return f"{_loopback_base_url(bind_address, port)}/api/v1/auth/pin"


def _reason_text(reason: object) -> str:
    """Describe a failed connection without urllib's wrapper noise."""
    message = getattr(reason, "strerror", None)
    return str(message or reason)


def _probe_server(url: str, *, timeout_seconds: float = 2.0) -> ServerProbe:
    """Ask the running server for its information endpoint."""
    try:
        with urllib.request.urlopen(url, timeout=timeout_seconds) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        return ServerProbe(reachable=False, error=_reason_text(exc.reason))
    except (OSError, ValueError) as exc:
        return ServerProbe(reachable=False, error=_reason_text(exc))
    if not isinstance(payload, dict):
        return ServerProbe(reachable=False, error="unexpected response")
    return ServerProbe(
        reachable=True,
        name=payload.get("name"),
        version=payload.get("version"),
        pairing_required=payload.get("pairing_required"),
        pairing_available=payload.get("pairing_available"),
        capability_version=payload.get("capability_version"),
    )


_STOP_TIMEOUT_SECONDS = 10.0
_SERVER_COMMAND_MARKER = "lumabadger_server.cli"


class _ProcessLookupUnavailable(RuntimeError):
    """Raised when the process table cannot be read."""


def _server_process_command(pid: int) -> str | None:
    """Return a process command line, or None when the process is not running.

    A lookup that cannot read the process table raises _ProcessLookupUnavailable
    so callers do not mistake it for a process that has already exited.
    """
    try:
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "command="],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise _ProcessLookupUnavailable(f"ps could not be run ({exc})") from exc
    command = result.stdout.strip()
    if not command and result.stderr.strip():
        raise _ProcessLookupUnavailable(result.stderr.strip())
    return command or None


def _report_background_server() -> None:
    """Report the background server recorded in the PID file, if any."""
    pid_path = runtime.server_pid_path()
    try:
        raw_pid = pid_path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        click.echo("Background server: not running (no PID file)")
        return
    except OSError as exc:
        click.echo(f"Background server: unknown (could not read {pid_path}: {exc})")
        return
    try:
        pid = int(raw_pid)
    except ValueError:
        pid = 0
    if pid <= 0:
        click.echo(f"Background server: unknown (invalid PID file at {pid_path})")
        return
    try:
        command = _server_process_command(pid)
    except _ProcessLookupUnavailable as exc:
        click.echo(
            f"Background server: unknown (could not read the process table: {exc})"
        )
        return
    if command is None:
        click.echo(
            f"Background server: not running (stale PID file at {pid_path}, pid {pid})"
        )
    elif _SERVER_COMMAND_MARKER not in command:
        click.echo(
            f"Background server: unknown (PID file at {pid_path} points to "
            f"another process, pid {pid})"
        )
    else:
        click.echo(f"Background server: running (pid {pid}, {pid_path})")


def _start_background_server(
    config_path: Path,
    config: AppConfig,
    *,
    log_level: str | None = None,
) -> None:
    """Start a detached server process that logs beside the LaunchAgent logs."""
    url = _probe_url(config.server.bind_address, config.server.port)
    probe = _probe_server(url)
    if probe.reachable:
        raise click.ClickException(f"An LumaBadger server is already running at {url}.")
    log_directory = runtime.ensure_directory(runtime.log_directory())
    log_file_path = log_directory / "server.log"
    stderr_path = log_directory / "server.error.log"
    command = [
        sys.executable,
        "-m",
        "lumabadger_server.cli",
        "--config",
        str(config_path.expanduser().resolve()),
    ]
    if log_level:
        command.extend(["--log-level", log_level])
    command.append("server")
    try:
        with stderr_path.open("ab") as stderr_file:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=stderr_file,
                start_new_session=True,
                close_fds=True,
            )
    except OSError as exc:
        raise click.ClickException(
            f"Could not start the LumaBadger server in the background: {exc}"
        ) from exc
    pid_path = runtime.server_pid_path()
    try:
        runtime.ensure_directory(pid_path.parent)
        pid_path.write_text(f"{process.pid}\n", encoding="utf-8")
    except OSError as exc:
        process.terminate()
        raise click.ClickException(
            f"Could not record the LumaBadger server PID at {pid_path}: {exc}"
        ) from exc
    click.echo(f"Started the LumaBadger server in the background (pid {process.pid}).")
    click.echo(f"Logs: {log_file_path}")
    click.echo(f"Startup errors: {stderr_path}")
    click.echo(f"PID file: {pid_path}")


def _stop_background_server() -> bool:
    """Stop the process recorded in the background server PID file."""
    pid_path = runtime.server_pid_path()
    try:
        raw_pid = pid_path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        click.echo("No background LumaBadger server is running.")
        return False
    except OSError as exc:
        raise click.ClickException(f"Could not read {pid_path}: {exc}") from exc
    try:
        pid = int(raw_pid)
    except ValueError:
        pid = 0
    if pid <= 0:
        pid_path.unlink(missing_ok=True)
        click.echo(f"Removed an invalid LumaBadger PID file at {pid_path}.")
        return False
    try:
        command = _server_process_command(pid)
    except _ProcessLookupUnavailable as exc:
        raise click.ClickException(
            f"Could not check whether PID {pid} is a LumaBadger server ({exc}); "
            "refusing to stop it."
        ) from exc
    if command is not None and _SERVER_COMMAND_MARKER not in command:
        raise click.ClickException(
            f"PID {pid} is not a LumaBadger server; refusing to stop it. "
            f"Remove {pid_path} if it is stale."
        )
    if command is None:
        pid_path.unlink(missing_ok=True)
        click.echo(
            "No background LumaBadger server is running; removed a stale PID file."
        )
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pid_path.unlink(missing_ok=True)
        click.echo(
            "No background LumaBadger server is running; removed a stale PID file."
        )
        return False
    except OSError as exc:
        raise click.ClickException(
            f"Could not stop the LumaBadger server (pid {pid}): {exc}"
        ) from exc
    deadline = time.monotonic() + _STOP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        try:
            running = _server_process_command(pid) is not None
        except _ProcessLookupUnavailable as exc:
            raise click.ClickException(
                f"Could not confirm that PID {pid} stopped ({exc})."
            ) from exc
        if not running:
            break
        time.sleep(0.1)
    else:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError as exc:
            raise click.ClickException(
                f"Could not stop the LumaBadger server (pid {pid}): {exc}"
            ) from exc
    pid_path.unlink(missing_ok=True)
    click.echo(f"Stopped the background LumaBadger server (pid {pid}).")
    return True


def _admin_pairing_pin(config_path: Path) -> PairingPin | None:
    """Use the local socket only when it belongs to the selected server."""
    client = AdminClient()
    if not client.socket_path.exists():
        return None
    try:
        status = client.status()
        active_path = status.get("config_path") if isinstance(status, dict) else None
    except AdminError:
        return None
    if (
        not isinstance(active_path, str)
        or not Path(active_path).is_absolute()
        or Path(active_path).resolve() != config_path.resolve()
    ):
        return None

    # Never retry issuance after a lost response. A second PIN invalidates the first.
    try:
        response = PinResponse.model_validate(client.create_pin(), strict=True)
        if not (
            response.pin.isascii()
            and response.pin.isdigit()
            and len(response.pin) == 6
            and math.isfinite(response.expires_at)
        ):
            raise ValueError("Invalid PIN response")
    except AdminError as exc:
        raise click.ClickException(str(exc)) from exc
    except ValueError as exc:
        raise click.ClickException(
            "The admin service returned an unexpected pairing response."
        ) from exc
    return PairingPin(
        pin=response.pin,
        expires_at=int(response.expires_at),
        expires_in_seconds=max(0, int(response.expires_at) - int(time.time())),
    )


def _request_pairing_pin(url: str, *, timeout_seconds: float = 5.0) -> PairingPin:
    """Request a pairing PIN from the running server."""
    request = urllib.request.Request(url, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise click.ClickException(
            _http_error_detail(exc, "Could not issue a pairing PIN")
        ) from exc
    except urllib.error.URLError as exc:
        raise click.ClickException(
            f"Could not reach the LumaBadger server at {url}: "
            f"{_reason_text(exc.reason)}. Start it with 'lumabadger-server server'."
        ) from exc
    except (OSError, ValueError) as exc:
        raise click.ClickException(
            f"Could not request a pairing PIN: {_reason_text(exc)}"
        ) from exc
    if not isinstance(payload, dict):
        raise click.ClickException(
            "The server returned an unexpected pairing response."
        )
    pin = payload.get("pin")
    expires_at = payload.get("expires_at")
    expires_in = payload.get("expires_in_seconds")
    if (
        not isinstance(pin, str)
        or not isinstance(expires_at, int)
        or not isinstance(expires_in, int)
    ):
        raise click.ClickException(
            "The server returned an unexpected pairing response."
        )
    return PairingPin(
        pin=pin,
        expires_at=expires_at,
        expires_in_seconds=expires_in,
    )


def _http_error_detail(exc: urllib.error.HTTPError, fallback: str) -> str:
    """Return the server's JSON detail for an HTTP error, if present."""
    try:
        payload = json.loads(exc.read().decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return fallback
    if isinstance(payload, dict) and isinstance(error := payload.get("error"), dict):
        if isinstance(message := error.get("message"), str):
            return message
    if isinstance(payload, dict) and isinstance(payload.get("detail"), str):
        return payload["detail"]
    return fallback


def _database_counts(database_path: Path) -> tuple[int, int] | None:
    """Return paired-device and history counts, or None when unreadable."""
    if not database_path.is_file():
        return None
    try:
        connection = sqlite3.connect(f"{database_path.as_uri()}?mode=ro", uri=True)
        try:
            devices = connection.execute(
                "SELECT COUNT(*) FROM paired_devices"
            ).fetchone()
            history = connection.execute(
                "SELECT COUNT(*) FROM playback_history"
            ).fetchone()
        finally:
            connection.close()
    except sqlite3.Error:
        return None
    if devices is None or history is None:
        return None
    return int(devices[0]), int(history[0])


@main.command()
@click.option(
    "--doctor",
    is_flag=True,
    help="Also print a diagnostics report to paste into a GitHub issue",
)
@click.pass_context
def status(ctx: click.Context, doctor: bool) -> None:
    """Report configuration, server, and database state.

    Exit status is zero whenever the report could be produced, even if the
    server is stopped; an invalid configuration file exits with one. With
    `--doctor`, the extra diagnostics report is printed as well and the
    command always exits with zero.
    """
    config_path = ctx.obj.get("config_path") or runtime.default_config_path()
    config_path = Path(config_path).expanduser()
    config: AppConfig | None = None
    invalid_config = False
    if not config_path.is_file():
        click.echo(f"Configuration: {config_path} (missing, run 'setup')")
    else:
        try:
            config = load_config(config_path)
        except (ConfigError, ValidationError, OSError) as exc:
            invalid_config = True
            click.echo(f"Configuration: {config_path} (invalid)")
            click.echo(f"  {exc}")
        else:
            click.echo(f"Configuration: {config_path} (valid)")

    capability_version: int | None = None
    if config is None:
        click.echo("Server: unknown (no usable configuration)")
    else:
        url = _probe_url(config.server.bind_address, config.server.port)
        probe = _probe_server(url)
        if probe.reachable:
            version = probe.version or "unknown version"
            name = probe.name or config.server.name
            click.echo(f"Server: running at {url} ({name}, {version})")
            capability_version = probe.capability_version
        else:
            click.echo(f"Server: not running at {url} ({probe.error})")
        if (
            probe.reachable
            and probe.pairing_required is not None
            and probe.pairing_available is not None
        ):
            pin = "PIN waiting" if probe.pairing_available else "no active pairing PIN"
            requirement = "required" if probe.pairing_required else "optional"
            click.echo(f"Pairing: {requirement}, {pin}")
        else:
            click.echo("Pairing: required")
        enabled = sum(1 for source in config.sources if source.enabled)
        click.echo(f"Sources: {len(config.sources)} ({enabled} enabled)")

    database_path = runtime.database_path()
    if not database_path.is_file():
        click.echo(f"Database: {database_path} (missing)")
    else:
        counts = _database_counts(database_path)
        size = diagnostics.human_size(database_path.stat().st_size)
        if counts is None:
            click.echo(f"Database: {database_path} (unreadable, {size})")
        else:
            devices, history = counts
            click.echo(
                f"Database: {database_path} "
                f"({devices} paired devices, {history} history records, {size})"
            )

    plist_path = runtime.launch_agent_plist_path()
    if plist_path.is_file():
        click.echo(f"LaunchAgent: installed at {plist_path}")
    else:
        click.echo("LaunchAgent: not installed")

    _report_background_server()

    if doctor:
        click.echo()
        click.echo("Paste this into a GitHub issue:")
        click.echo()
        click.echo(
            diagnostics.format_report(
                diagnostics.build_report(
                    config_path=config_path,
                    config=config,
                    capability_version=capability_version,
                    reachable=config is not None and probe.reachable,
                )
            )
        )
        return

    if invalid_config:
        ctx.exit(1)


@main.command()
@click.pass_context
def pair(ctx: click.Context) -> None:
    """Generate a pairing PIN from the running server."""
    config_path = _resolve_config_path(ctx.obj.get("config_path"))
    config = load_config(config_path)
    result = _admin_pairing_pin(config_path) or _request_pairing_pin(
        _pin_url(config.server.bind_address, config.server.port)
    )
    click.echo(f"Pairing PIN: {result.pin}")
    click.echo(f"Valid for {result.expires_in_seconds} seconds.")


@main.command()
@click.option("--force", is_flag=True, help="Reinstall the helper binaries")
@click.option("--non-interactive", is_flag=True, help="Skip the basic settings wizard.")
def setup(force: bool, non_interactive: bool) -> None:
    """Create runtime directories, install ffmpeg, and write a default config."""
    for directory in (
        runtime.application_support_directory(),
        runtime.config_directory(),
        runtime.binary_directory(),
        runtime.database_directory(),
        runtime.log_directory(),
    ):
        runtime.ensure_directory(directory)

    try:
        status = FFmpegManager().install(force=force)
    except BinaryError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"ffmpeg {status.version} is installed in {status.directory}")

    config_path = runtime.default_config_path()
    if config_path.exists():
        click.echo(f"Configuration already exists at {config_path}")
    else:
        _write_default_config(config_path)
        click.echo(f"Wrote default configuration to {config_path}")
    if not non_interactive:
        setup_wizard.offer_basic_setup(config_path)
    click.echo("Edit the configuration, then run 'lumabadger-server server'.")


@main.command()
@click.pass_context
def upgrade(ctx: click.Context) -> None:
    """Upgrade the installed LumaBadger Server and restart the LaunchAgent."""
    try:
        outcome = asyncio.run(
            upgrade_installed_tool(config_path=ctx.obj.get("config_path"))
        )
    except UpgradeError as exc:
        raise click.ClickException(str(exc)) from exc
    for message in outcome.messages:
        click.echo(message)


@main.group()
def ffmpeg() -> None:
    """Manage the ffmpeg and ffprobe helper binaries."""


@ffmpeg.command("status")
def ffmpeg_status() -> None:
    """Report whether the managed binaries are installed."""
    status = FFmpegManager().status()
    click.echo(f"Version: {status.version}")
    click.echo(f"Architecture: {status.architecture}")
    click.echo(f"Directory: {status.directory}")
    click.echo(f"ffmpeg: {'installed' if status.ffmpeg_installed else 'missing'}")
    click.echo(f"ffprobe: {'installed' if status.ffprobe_installed else 'missing'}")
    if managed_build_architecture() is None:
        click.echo(f"Managed binaries: unavailable ({unsupported_platform_message()})")


@ffmpeg.command("install")
@click.option("--force", is_flag=True, help="Reinstall even if binaries exist")
def ffmpeg_install(force: bool) -> None:
    """Download and verify the pinned binaries."""
    _install_binaries(force=force)


@ffmpeg.command("update")
def ffmpeg_update() -> None:
    """Replace installed binaries with the pinned builds."""
    _install_binaries(force=True)


@ffmpeg.command("ensure-current", hidden=True)
@click.option(
    "--config",
    "config_path",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
    help="Path to the YAML configuration file",
)
def ffmpeg_ensure_current(config_path: Path | None) -> None:
    """Update the managed binaries when the installed build predates the pin."""
    ffmpeg_override, ffprobe_override = _binary_overrides(config_path)
    try:
        result = asyncio.run(
            refresh_managed_binaries(
                ffmpeg_override=ffmpeg_override,
                ffprobe_override=ffprobe_override,
            )
        )
    except BinaryError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(result.detail)


def _binary_overrides(config_path: Path | None) -> tuple[str | None, str | None]:
    """Return the configured binary overrides from a readable configuration."""
    path = (config_path or runtime.default_config_path()).expanduser()
    if not path.is_file():
        return (None, None)
    try:
        config = load_config(path)
    except (ConfigError, ValidationError, OSError):
        return (None, None)
    return (config.binaries.ffmpeg, config.binaries.ffprobe)


def _install_binaries(*, force: bool) -> None:
    try:
        status = FFmpegManager().install(force=force)
    except BinaryError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"ffmpeg {status.version} is installed in {status.directory}")


def _write_default_config(config_path: Path) -> None:
    data = json.loads(AppConfig().model_dump_json(exclude_none=True))
    runtime.ensure_directory(config_path.parent)
    with config_path.open("w", encoding="utf-8") as config_file:
        yaml.safe_dump(data, config_file, sort_keys=False)


@main.group()
def agent() -> None:
    """Manage the macOS LaunchAgent."""


@agent.command("install")
@click.option(
    "--executable",
    "executable",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
    help="Path to the lumabadger-server executable launchd should run",
)
@click.pass_context
def agent_install(ctx: click.Context, executable: Path | None) -> None:
    """Install a LaunchAgent that starts the server at login."""
    config_path = _resolve_config_path(ctx.obj.get("config_path"))
    try:
        plist_path = install_launch_agent(
            config_path=config_path,
            executable=executable,
        )
    except LaunchAgentError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"Installed LaunchAgent at {plist_path}")


@agent.command("uninstall")
def agent_uninstall() -> None:
    """Stop and remove the LaunchAgent."""
    try:
        plist_path = uninstall_launch_agent()
    except LaunchAgentError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"Removed LaunchAgent at {plist_path}")


@agent.command("restart")
def agent_restart() -> None:
    """Restart the running LaunchAgent."""
    try:
        restart_launch_agent()
    except LaunchAgentError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo("Restarted the LumaBadger LaunchAgent")


@main.command("install-agent", hidden=True)
@click.option(
    "--executable",
    "executable",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
    help="Path to the lumabadger-server executable launchd should run",
)
@click.pass_context
def install_agent(ctx: click.Context, executable: Path | None) -> None:
    """Deprecated alias for 'agent install'."""
    ctx.invoke(agent_install, executable=executable)


@main.command("uninstall-agent", hidden=True)
@click.pass_context
def uninstall_agent(ctx: click.Context) -> None:
    """Deprecated alias for 'agent uninstall'."""
    ctx.invoke(agent_uninstall)


@main.command(hidden=True)
@click.pass_context
def restart(ctx: click.Context) -> None:
    """Deprecated alias for 'agent restart'."""
    ctx.invoke(agent_restart)


@main.command()
def admin() -> None:
    """Open the local administration window."""
    from lumabadger_server.admin.ui import AdminUiUnavailable, run_admin_ui

    try:
        run_admin_ui()
    except AdminUiUnavailable as exc:
        raise click.ClickException(str(exc)) from exc


if __name__ == "__main__":
    main()
