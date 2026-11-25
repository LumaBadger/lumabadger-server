"""Command-line entry point."""

import json
import logging
from pathlib import Path

import click
import uvicorn
import yaml

from openvideo_server import runtime
from openvideo_server.config import AppConfig, load_config
from openvideo_server.macos.launch_agent import (
    LaunchAgentError,
    install_launch_agent,
    restart_launch_agent,
    uninstall_launch_agent,
)
from openvideo_server.main import create_app
from openvideo_server.media.binaries import BinaryError, FFmpegManager


def _configure_logging() -> None:
    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("openvideo_server").setLevel(logging.INFO)


def _resolve_config_path(config_path: Path | None) -> Path:
    path = (config_path or runtime.default_config_path()).expanduser()
    if not path.is_file():
        raise click.ClickException(
            f"Configuration file not found: {path}. "
            "Run 'openvideo-server setup' to create one."
        )
    return path


@click.group(invoke_without_command=True)
@click.option(
    "--config",
    "config_path",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
    help="Path to the YAML configuration file",
)
@click.pass_context
def main(ctx: click.Context, config_path: Path | None) -> None:
    """Run and administer the OpenVideo server."""
    _configure_logging()
    ctx.ensure_object(dict)
    ctx.obj["config_path"] = config_path
    if ctx.invoked_subcommand is None:
        ctx.invoke(server)


@main.command()
@click.pass_context
def server(ctx: click.Context) -> None:
    """Start the API server (default command)."""
    config_path = _resolve_config_path(ctx.obj.get("config_path"))
    config = load_config(config_path)
    uvicorn.run(
        create_app(
            config,
            config_path=config_path,
            enable_local_discovery=config.network.local_discovery,
        ),
        host=config.server.bind_address,
        port=config.server.port,
    )


@main.command(hidden=True)
@click.pass_context
def serve(ctx: click.Context) -> None:
    """Deprecated alias for 'server', kept for installed LaunchAgents."""
    ctx.invoke(server)


@main.command()
@click.option("--force", is_flag=True, help="Reinstall the helper binaries")
def setup(force: bool) -> None:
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
    click.echo("Edit the configuration, then run 'openvideo-server server'.")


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


@ffmpeg.command("install")
@click.option("--force", is_flag=True, help="Reinstall even if binaries exist")
def ffmpeg_install(force: bool) -> None:
    """Download and verify the pinned binaries."""
    _install_binaries(force=force)


@ffmpeg.command("update")
def ffmpeg_update() -> None:
    """Replace installed binaries with the pinned builds."""
    _install_binaries(force=True)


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


@main.command("install-agent")
@click.option(
    "--executable",
    "executable",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
    help="Path to the openvideo-server executable launchd should run",
)
@click.pass_context
def install_agent(ctx: click.Context, executable: Path | None) -> None:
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


@main.command("uninstall-agent")
def uninstall_agent() -> None:
    """Stop and remove the LaunchAgent."""
    try:
        plist_path = uninstall_launch_agent()
    except LaunchAgentError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"Removed LaunchAgent at {plist_path}")


@main.command()
def restart() -> None:
    """Restart the running LaunchAgent."""
    try:
        restart_launch_agent()
    except LaunchAgentError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo("Restarted the OpenVideo LaunchAgent")


@main.command()
def admin() -> None:
    """Open the local administration window."""
    from openvideo_server.admin.ui import AdminUiUnavailable, run_admin_ui

    try:
        run_admin_ui()
    except AdminUiUnavailable as exc:
        raise click.ClickException(str(exc)) from exc


@main.command()
def menubar() -> None:
    """Run the optional menu-bar status helper."""
    from openvideo_server.macos.menubar import MenuBarUnavailable, run_menu_bar

    try:
        run_menu_bar()
    except MenuBarUnavailable as exc:
        raise click.ClickException(str(exc)) from exc


if __name__ == "__main__":
    main()
