"""FastAPI application factory."""

import asyncio
import logging
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import asynccontextmanager
from http import HTTPStatus
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Receive, Scope, Send

from lumabadger_server import __version__, runtime
from lumabadger_server.admin.server import AdminServer
from lumabadger_server.admin.service import create_admin_app
from lumabadger_server.api.dependencies import DeviceAuthCache, create_auth_dependency
from lumabadger_server.api.openapi import install_openapi
from lumabadger_server.api.routes_auth import create_auth_router, is_loopback_request
from lumabadger_server.api.routes_downloads import create_downloads_router
from lumabadger_server.api.routes_history import create_history_router
from lumabadger_server.api.routes_media import create_media_router
from lumabadger_server.api.routes_playback import create_playback_router
from lumabadger_server.api.routes_server import create_server_router
from lumabadger_server.api.routes_sources import create_sources_router
from lumabadger_server.api.routes_subtitles import create_subtitle_router
from lumabadger_server.config import AppConfig
from lumabadger_server.core.browser import Browser
from lumabadger_server.core.conversion_readiness import (
    ConversionReadiness,
    probe_conversion_readiness,
)
from lumabadger_server.core.download_manager import DownloadManager
from lumabadger_server.core.security import PairingManager
from lumabadger_server.core.session_manager import (
    HlsSessionManager,
    default_transcode_root,
)
from lumabadger_server.discovery.bonjour import BonjourAdvertiser, server_id_for
from lumabadger_server.media.binaries import (
    BinaryPaths,
    refresh_managed_binaries,
    resolve_binary_paths,
)
from lumabadger_server.media.cache import purge_old_cache_files
from lumabadger_server.media.downloads import default_download_cache_path
from lumabadger_server.media.subtitles import default_subtitle_cache_path
from lumabadger_server.media.thumbnails import default_thumbnail_cache_path
from lumabadger_server.storage.db import default_database_path, initialize_database

LOGGER = logging.getLogger(__name__)

_STATUS_ERROR_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    406: "not_acceptable",
    408: "request_timeout",
    409: "conflict",
    410: "gone",
    412: "precondition_failed",
    413: "payload_too_large",
    415: "unsupported_media_type",
    416: "range_not_satisfiable",
    422: "unprocessable_entity",
    423: "locked",
    424: "failed_dependency",
    428: "precondition_required",
    429: "too_many_requests",
    431: "request_header_fields_too_large",
    500: "internal_error",
    501: "not_implemented",
    502: "bad_gateway",
    503: "service_unavailable",
    504: "gateway_timeout",
}


def _status_error_code(status_code: int) -> str:
    return _STATUS_ERROR_CODES.get(status_code, f"http_{status_code}")


def _status_message(status_code: int) -> str:
    try:
        return HTTPStatus(status_code).phrase
    except ValueError:
        return "HTTP error"


def _error_response(
    status_code: int,
    code: str,
    message: str,
    *,
    details: object | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        {
            "error": {
                "code": code,
                "message": message,
                "details": details,
            }
        },
        status_code=status_code,
        headers=headers,
    )


async def _http_exception_handler(
    _request: Request,
    exc: Exception,
) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):
        return await _unhandled_exception_handler(_request, exc)
    code = _status_error_code(exc.status_code)
    message = _status_message(exc.status_code)
    details: object | None = None
    if isinstance(exc.detail, dict):
        detail_code = exc.detail.get("code")
        if isinstance(detail_code, str) and detail_code:
            code = detail_code
        detail_message = exc.detail.get("message")
        if isinstance(detail_message, str):
            message = detail_message
        if "details" in exc.detail:
            details = exc.detail["details"]
    elif isinstance(exc.detail, str):
        message = exc.detail
    elif exc.detail is not None:
        details = exc.detail
    return _error_response(
        exc.status_code,
        code,
        message,
        details=details,
        headers=exc.headers,
    )


async def _validation_exception_handler(
    _request: Request,
    exc: Exception,
) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):
        return await _unhandled_exception_handler(_request, exc)
    return _error_response(
        422,
        "validation_error",
        "Request validation failed",
        details=jsonable_encoder(exc.errors()),
    )


async def _unhandled_exception_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    LOGGER.error(
        "Unhandled exception while handling %s %s",
        request.method,
        request.url.path,
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    return _error_response(500, "internal_error", "Internal server error")


def create_app(
    config: AppConfig,
    database_path: str | Path | None = None,
    config_path: str | Path | None = None,
    transcode_root: str | Path | None = None,
    subtitle_cache_directory: str | Path | None = None,
    thumbnail_cache_directory: str | Path | None = None,
    download_cache_directory: str | Path | None = None,
    binaries: BinaryPaths | None = None,
    enable_local_discovery: bool = False,
    enable_admin: bool = True,
    refresh_binaries: bool = False,
    conversion_readiness: Callable[[], ConversionReadiness] | None = None,
) -> FastAPI:
    """Create the API application and initialize storage at startup."""
    resolved_database_path = (
        default_database_path() if database_path is None else database_path
    )
    resolved_binaries = binaries or resolve_binary_paths(
        ffmpeg_override=config.binaries.ffmpeg,
        ffprobe_override=config.binaries.ffprobe,
    )
    cache_roots = [
        Path(subtitle_cache_directory or default_subtitle_cache_path()).expanduser(),
        Path(thumbnail_cache_directory or default_thumbnail_cache_path()).expanduser(),
        Path(download_cache_directory or default_download_cache_path()).expanduser(),
        Path(transcode_root or default_transcode_root()).expanduser(),
    ]
    browser = Browser(
        config.sources,
        identifier_store_path=_identifier_store_path(resolved_database_path),
    )
    session_manager = HlsSessionManager(
        config.playback,
        transcode_root,
        ffmpeg_executable=resolved_binaries.ffmpeg,
    )
    pairing_manager = PairingManager(
        pin_ttl_seconds=config.pairing.pin_ttl_seconds,
        pin_max_uses=config.pairing.pin_max_uses,
    )
    download_cache_directory_path = cache_roots[2]
    download_manager = DownloadManager(
        config.download,
        database_path=resolved_database_path,
        cache_directory=download_cache_directory_path,
        ffmpeg_executable=resolved_binaries.ffmpeg,
    )

    def default_conversion_readiness() -> ConversionReadiness:
        return probe_conversion_readiness(
            ffmpeg_executable=resolved_binaries.ffmpeg,
            ffprobe_executable=resolved_binaries.ffprobe,
            cache_directory=download_cache_directory_path,
            disk_buffer_percent=config.download.disk_buffer_percent,
        )

    conversion_readiness_provider = conversion_readiness or default_conversion_readiness
    auth_cache = DeviceAuthCache()
    auth_dependency = create_auth_dependency(
        resolved_database_path,
        cache=auth_cache,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
        LOGGER.info(
            "Starting %s %s with %d source(s) (discovery=%s, admin=%s)",
            config.server.name,
            __version__,
            len(config.sources),
            enable_local_discovery,
            enable_admin and config_path is not None,
        )
        LOGGER.debug("Database: %s", resolved_database_path)
        LOGGER.debug("Cache roots: %s", ", ".join(str(root) for root in cache_roots))
        LOGGER.debug(
            "Binaries: ffmpeg=%s ffprobe=%s",
            resolved_binaries.ffmpeg,
            resolved_binaries.ffprobe,
        )
        refresh_task: asyncio.Task[None] | None = None
        if refresh_binaries:
            refresh_task = asyncio.create_task(
                _refresh_managed_binaries(config, resolved_binaries)
            )
        readiness = conversion_readiness_provider()
        LOGGER.info(
            "Conversion readiness: ffmpeg=%s ffprobe=%s disk=%s",
            readiness.ffmpeg_available,
            readiness.ffprobe_available,
            readiness.disk_available,
        )
        await initialize_database(resolved_database_path)
        await _purge_caches(config, cache_roots)
        advertiser: BonjourAdvertiser | None = None
        if enable_local_discovery:
            advertiser = BonjourAdvertiser(
                name=config.server.name,
                port=config.server.port,
                requires_auth=True,
                version=__version__,
                state_path=_discovery_state_path(resolved_database_path),
            )
            try:
                await advertiser.start()
            except Exception:
                LOGGER.warning("Could not start Bonjour advertisement", exc_info=True)
        admin_server: AdminServer | None = None
        if enable_admin and config_path is not None:
            admin_server = AdminServer(
                create_admin_app(
                    config=config,
                    config_path=config_path,
                    database_path=resolved_database_path,
                    pairing_manager=pairing_manager,
                    cache_directories=cache_roots,
                    binaries=resolved_binaries,
                    auth_cache=auth_cache,
                )
            )
            try:
                await admin_server.start()
            except Exception:
                LOGGER.warning("Could not start the local admin service", exc_info=True)
                admin_server = None
            else:
                LOGGER.info("Local admin service started")
        await download_manager.start()
        LOGGER.info(
            "Download service ready with %d conversion slot(s)",
            config.download.conversion_sessions,
        )
        try:
            yield
        finally:
            LOGGER.info("Shutting down %s", config.server.name)
            if refresh_task is not None and not refresh_task.done():
                refresh_task.cancel()
            if advertiser is not None:
                await advertiser.stop()
            if admin_server is not None:
                await admin_server.stop()
            await download_manager.close()
            await session_manager.close_all()
            LOGGER.info("Server stopped")

    app = FastAPI(
        title=config.server.name,
        version=__version__,
        lifespan=lifespan,
    )
    install_openapi(app)
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_exception_handler)
    app.add_exception_handler(Exception, _unhandled_exception_handler)
    app.state.browser = browser
    app.state.session_manager = session_manager
    app.state.download_manager = download_manager
    app.state.pairing_manager = pairing_manager
    app.state.config = config
    app.state.config_path = (
        None if config_path is None else Path(config_path).expanduser()
    )
    app.state.database_path = resolved_database_path
    app.state.binaries = resolved_binaries
    if not config.network.remote_access_enabled:
        app.add_middleware(_LoopbackOnlyMiddleware)
    app.include_router(
        create_server_router(
            config,
            pairing_manager,
            auth_dependency,
            conversion_readiness_provider,
        )
    )
    app.include_router(
        create_auth_router(
            server_id=server_id_for(config.server.name),
            database_path=resolved_database_path,
            pairing_manager=pairing_manager,
            trusted_proxies=config.network.trusted_proxies,
            auth_cache=auth_cache,
        )
    )
    app.include_router(
        create_history_router(
            browser,
            resolved_database_path,
            auth_dependency=auth_dependency,
        )
    )
    app.include_router(
        create_sources_router(
            browser,
            auth_dependency=auth_dependency,
        )
    )
    app.include_router(
        create_media_router(
            browser,
            auth_dependency=auth_dependency,
            thumbnail_cache_directory=thumbnail_cache_directory,
            thumbnail_max_dimension=config.cache.thumbnail_max_dimension,
            ffmpeg_executable=resolved_binaries.ffmpeg,
            ffprobe_executable=resolved_binaries.ffprobe,
        )
    )
    app.include_router(
        create_downloads_router(
            browser,
            download_manager,
            auth_dependency=auth_dependency,
            ffprobe_executable=resolved_binaries.ffprobe,
        )
    )
    app.include_router(
        create_playback_router(
            browser,
            session_manager,
            auth_dependency=auth_dependency,
            database_path=resolved_database_path,
            ffprobe_executable=resolved_binaries.ffprobe,
        )
    )
    app.include_router(
        create_subtitle_router(
            browser,
            auth_dependency=auth_dependency,
            cache_directory=subtitle_cache_directory,
            ffmpeg_executable=resolved_binaries.ffmpeg,
            ffprobe_executable=resolved_binaries.ffprobe,
        )
    )
    return app


async def _refresh_managed_binaries(config: AppConfig, resolved: BinaryPaths) -> None:
    """Update the managed media binaries when they predate the pinned build."""
    try:
        result = await refresh_managed_binaries(
            ffmpeg_override=config.binaries.ffmpeg,
            ffprobe_override=config.binaries.ffprobe,
            resolved_ffmpeg=resolved.ffmpeg,
        )
    except Exception:
        LOGGER.warning(
            "Could not refresh the managed media binaries",
            exc_info=True,
        )
        return
    if result.updated:
        LOGGER.info("Managed media binaries: %s", result.detail)
    else:
        LOGGER.debug("Managed media binaries: %s", result.detail)


def _discovery_state_path(database_path: str | Path) -> Path | None:
    raw_path = str(database_path)
    if raw_path == ":memory:" or raw_path.startswith("file:"):
        return None
    return Path(raw_path).expanduser().parent / "bonjour_service_name"


def _identifier_store_path(database_path: str | Path) -> Path | None:
    raw_path = str(database_path)
    if raw_path == ":memory:" or raw_path.startswith("file:"):
        return None
    return runtime.identifier_store_path(Path(raw_path).expanduser())


async def _purge_caches(config: AppConfig, roots: list[Path]) -> None:
    retention_days = config.cache.cache_retention_days
    if retention_days <= 0:
        return
    for root in roots:
        await asyncio.to_thread(purge_old_cache_files, root, retention_days)


class _LoopbackOnlyMiddleware:
    """Allow only host-local requests when remote access is disabled."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope, receive=receive)
        if not is_loopback_request(request):
            response = _error_response(
                403,
                "forbidden",
                "Remote access is disabled",
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
