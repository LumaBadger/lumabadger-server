"""Presentation-facing admin API served over a private Unix socket.

The server process remains the only writer of configuration, the database, and
the caches. This module exposes narrow endpoints that the local admin UI can
call; it never opens the database for arbitrary queries and never listens on a
TCP port.
"""

import asyncio
import json
import logging
import os
import shutil
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel, ValidationError

from openvideo_server import __version__, runtime
from openvideo_server.admin.restart import (
    BACKGROUND_MODE,
    LAUNCH_AGENT_MODE,
    RestartCapability,
    detect_restart_capability,
    spawn_background_restart,
)
from openvideo_server.api.dependencies import DeviceAuthCache
from openvideo_server.config import AppConfig, ConfigError, load_config
from openvideo_server.core.security import PairingManager
from openvideo_server.macos.launch_agent import LaunchAgentError, restart_launch_agent
from openvideo_server.media.binaries import BinaryPaths, resolve_binary_paths
from openvideo_server.storage.db import connect_database
from openvideo_server.storage.migrations import INITIAL_SCHEMA
from openvideo_server.storage.repository import (
    delete_paired_device,
    expire_download_jobs,
    list_paired_devices,
    list_ready_download_jobs,
    purge_orphaned_playback_history,
)

logger = logging.getLogger(__name__)
RESET_CONFIRMATION = "RESET"


class DeviceResponse(BaseModel):
    """A paired device as shown to the administrator."""

    id: str
    name: str
    paired_at: int
    last_seen_at: int


class PinResponse(BaseModel):
    """A freshly issued pairing PIN."""

    pin: str
    expires_at: float


class MaintenanceResult(BaseModel):
    """Outcome of a maintenance operation."""

    message: str
    removed_files: int = 0
    removed_records: int = 0


class ResetRequest(BaseModel):
    """Confirmation payload for a destructive database reset."""

    confirm: str


class StatusResponse(BaseModel):
    """High-level state for the admin dashboard."""

    name: str
    version: str
    config_path: str
    database_path: str
    bind_address: str
    port: int
    require_pairing: bool
    restart_required: bool
    restart_available: bool
    restart_mode: str
    restart_detail: str
    paired_devices: int
    ffmpeg: str
    ffprobe: str


class SettingsResponse(BaseModel):
    """The configuration on disk, the values in use, and restart state."""

    config_path: str
    valid: bool
    values: dict[str, Any] | None
    raw: str | None
    error: str | None
    restart_required: bool


@dataclass
class _AdminState:
    running_config: AppConfig
    config_path: Path
    database_path: Path
    pairing_manager: PairingManager
    cache_directories: Sequence[Path]
    binaries: BinaryPaths
    restart_runner: Callable[[], None] | None
    restart_delay_seconds: float = 0.5
    auth_cache: DeviceAuthCache | None = None
    restart_capability: RestartCapability | None = None
    restart_spawner: Callable[[Path], Awaitable[None]] | None = None
    maintenance_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    write_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    restart_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def create_admin_app(
    *,
    config: AppConfig,
    config_path: str | Path,
    database_path: str | Path,
    pairing_manager: PairingManager,
    cache_directories: Sequence[Path] = (),
    binaries: BinaryPaths | None = None,
    restart_runner: Callable[[], None] | None = None,
    restart_delay_seconds: float = 0.5,
    auth_cache: DeviceAuthCache | None = None,
    restart_capability: RestartCapability | None = None,
    restart_spawner: Callable[[Path], Awaitable[None]] | None = None,
) -> FastAPI:
    """Build the ASGI app that the server hosts on its Unix socket."""
    capability = restart_capability
    if capability is None and restart_runner is not None:
        capability = RestartCapability(
            LAUNCH_AGENT_MODE,
            "The server can restart itself.",
        )
    state = _AdminState(
        running_config=config,
        config_path=Path(config_path).expanduser(),
        database_path=Path(database_path).expanduser(),
        pairing_manager=pairing_manager,
        cache_directories=list(cache_directories),
        binaries=binaries or resolve_binary_paths(),
        restart_runner=restart_runner,
        restart_delay_seconds=restart_delay_seconds,
        auth_cache=auth_cache,
        restart_capability=capability,
        restart_spawner=restart_spawner,
    )
    app = FastAPI(title="OpenVideo Admin", version=__version__)
    app.state.admin = state

    @app.get("/admin/api/status")
    async def status() -> StatusResponse:
        snapshot = _settings_snapshot(state)
        capability = await _restart_capability(state)
        return StatusResponse(
            name=state.running_config.server.name,
            version=__version__,
            config_path=str(state.config_path),
            database_path=str(state.database_path),
            bind_address=state.running_config.server.bind_address,
            port=state.running_config.server.port,
            require_pairing=True,
            restart_required=snapshot.restart_required,
            restart_available=capability.available,
            restart_mode=capability.mode,
            restart_detail=capability.detail,
            paired_devices=await _count_devices(state.database_path),
            ffmpeg=state.binaries.ffmpeg,
            ffprobe=state.binaries.ffprobe,
        )

    @app.get("/admin/api/settings")
    async def read_settings() -> SettingsResponse:
        return _settings_snapshot(state)

    @app.put("/admin/api/settings")
    async def write_settings(body: dict[str, Any]) -> SettingsResponse:
        try:
            candidate = AppConfig.model_validate(body)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        async with state.write_lock:
            try:
                await asyncio.to_thread(_write_config, state.config_path, candidate)
            except OSError as exc:
                raise HTTPException(
                    status_code=500,
                    detail=f"Could not write configuration: {exc}",
                ) from exc
        return _settings_snapshot(state)

    @app.get("/admin/api/devices")
    async def read_devices() -> list[DeviceResponse]:
        async with connect_database(state.database_path) as database:
            devices = await list_paired_devices(database)
        return [
            DeviceResponse(
                id=device.id,
                name=device.device_name,
                paired_at=device.paired_at,
                last_seen_at=device.last_seen_at,
            )
            for device in devices
        ]

    @app.delete("/admin/api/devices/{device_id}")
    async def revoke_device(device_id: str) -> MaintenanceResult:
        async with connect_database(state.database_path) as database:
            removed = await delete_paired_device(database, device_id)
        if not removed:
            raise HTTPException(status_code=404, detail="Unknown device")
        if state.auth_cache is not None:
            state.auth_cache.invalidate_device(device_id)
        return MaintenanceResult(message="Device revoked")

    @app.post("/admin/api/pairing/pin")
    async def issue_pin() -> PinResponse:
        active = await state.pairing_manager.issue_pin()
        return PinResponse(pin=active.pin, expires_at=active.expires_at)

    @app.post("/admin/api/maintenance/cache/clear")
    async def clear_cache() -> MaintenanceResult:
        async with state.maintenance_lock:
            removed = 0
            for directory in state.cache_directories:
                removed += await asyncio.to_thread(_clear_directory, directory)
            await _expire_missing_download_artifacts(state.database_path)
        return MaintenanceResult(message="Cache cleared", removed_files=removed)

    @app.post("/admin/api/maintenance/database/optimize")
    async def optimize_database() -> MaintenanceResult:
        async with state.maintenance_lock:
            removed = await _optimize_database(state.database_path)
        return MaintenanceResult(message="Database optimized", removed_records=removed)

    @app.post("/admin/api/maintenance/database/reset")
    async def reset_database(request: ResetRequest) -> MaintenanceResult:
        if request.confirm != RESET_CONFIRMATION:
            raise HTTPException(
                status_code=400,
                detail=f"Type {RESET_CONFIRMATION} to confirm the reset",
            )
        async with state.maintenance_lock:
            await _reset_database(state.database_path)
        if state.auth_cache is not None:
            state.auth_cache.clear()
        return MaintenanceResult(message="Database reset")

    @app.post("/admin/api/restart", status_code=202)
    async def restart(background: BackgroundTasks) -> MaintenanceResult:
        capability = await _restart_capability(state)
        if not capability.available:
            raise HTTPException(status_code=409, detail=capability.detail)
        background.add_task(
            _request_restart,
            state,
            state.restart_delay_seconds,
        )
        return MaintenanceResult(message="Restart requested")

    return app


def _settings_snapshot(state: _AdminState) -> SettingsResponse:
    raw: str | None
    try:
        raw = state.config_path.read_text(encoding="utf-8")
    except OSError:
        raw = None
    try:
        file_config = load_config(state.config_path)
    except (ConfigError, ValidationError, OSError) as exc:
        return SettingsResponse(
            config_path=str(state.config_path),
            valid=False,
            values=None,
            raw=raw,
            error=str(exc),
            restart_required=False,
        )
    return SettingsResponse(
        config_path=str(state.config_path),
        valid=True,
        values=_config_values(file_config),
        raw=raw,
        error=None,
        restart_required=file_config != state.running_config,
    )


def _config_values(config: AppConfig) -> dict[str, Any]:
    values: dict[str, Any] = json.loads(
        config.model_dump_json(exclude_none=True),
    )
    return values


def _write_config(config_path: Path, config: AppConfig) -> None:
    runtime.ensure_directory(config_path.parent)
    if config_path.is_file():
        shutil.copy2(config_path, config_path.with_name(f"{config_path.name}.bak"))
    payload = yaml.safe_dump(_config_values(config), sort_keys=False)
    temporary = config_path.with_name(f"{config_path.name}.tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, config_path)


async def _count_devices(database_path: Path) -> int:
    async with connect_database(database_path) as database:
        async with database.execute("SELECT COUNT(*) FROM paired_devices") as cursor:
            row = await cursor.fetchone()
    return 0 if row is None else int(row[0])


async def _expire_missing_download_artifacts(database_path: Path) -> None:
    async with connect_database(database_path) as database:
        jobs = await list_ready_download_jobs(database)
        missing = [
            job.id
            for job in jobs
            if job.output_path is None or not Path(job.output_path).is_file()
        ]
        await expire_download_jobs(database, missing, int(time.time()))


def _clear_directory(root: Path) -> int:
    directory = Path(root).expanduser()
    if not directory.is_dir():
        return 0
    removed = 0
    for child in list(directory.iterdir()):
        try:
            if child.is_dir() and not child.is_symlink():
                removed += sum(1 for item in child.rglob("*") if item.is_file())
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    return removed


async def _optimize_database(database_path: Path) -> int:
    async with connect_database(database_path) as database:
        removed = await purge_orphaned_playback_history(database)
        await database.execute("PRAGMA optimize")
        await database.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        await database.commit()
        await database.execute("VACUUM")
        await database.commit()
    return removed


async def _reset_database(database_path: Path) -> None:
    async with connect_database(database_path) as database:
        async with database.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ) as cursor:
            tables = [row[0] for row in await cursor.fetchall()]
        for table in tables:
            await database.execute(f'DROP TABLE IF EXISTS "{table}"')
        await database.commit()
        await database.executescript(INITIAL_SCHEMA)
        await database.commit()


async def _restart_capability(state: _AdminState) -> RestartCapability:
    capability = state.restart_capability
    if capability is not None:
        return capability
    async with state.restart_lock:
        capability = state.restart_capability
        if capability is None:
            capability = await detect_restart_capability()
            state.restart_capability = capability
    return capability


async def _request_restart(state: _AdminState, delay_seconds: float) -> None:
    if delay_seconds > 0:
        await asyncio.sleep(delay_seconds)
    capability = await _restart_capability(state)
    if capability.mode == BACKGROUND_MODE:
        spawner = state.restart_spawner or spawn_background_restart
        try:
            await spawner(state.config_path)
        except OSError:
            logger.warning(
                "Could not start the background restart helper",
                exc_info=True,
            )
        return
    runner = state.restart_runner or restart_launch_agent
    try:
        await asyncio.to_thread(runner)
    except LaunchAgentError:
        logger.warning("Could not restart the LaunchAgent", exc_info=True)
