"""Host the admin ASGI app on a private Unix domain socket."""

import asyncio
import contextlib
import os
from pathlib import Path

import uvicorn
from fastapi import FastAPI

from lumabadger_server import runtime

SOCKET_MODE = 0o600
STARTUP_POLL_SECONDS = 0.05
STARTUP_ATTEMPTS = 200


class _AdminUvicornServer(uvicorn.Server):
    """Keep signal handling with the outer server process."""

    def install_signal_handlers(self) -> None:
        return None


class AdminServer:
    """Run a second ASGI app alongside the public API on a Unix socket."""

    def __init__(
        self,
        app: FastAPI,
        socket_path: str | Path | None = None,
    ) -> None:
        self._socket_path = (
            Path(socket_path).expanduser()
            if socket_path is not None
            else runtime.admin_socket_path()
        )
        self._server = _AdminUvicornServer(
            uvicorn.Config(
                app,
                uds=str(self._socket_path),
                log_level="warning",
                access_log=False,
            )
        )
        self._task: asyncio.Task[None] | None = None

    @property
    def socket_path(self) -> Path:
        return self._socket_path

    async def start(self) -> None:
        runtime.ensure_directory(self._socket_path.parent)
        with contextlib.suppress(FileNotFoundError):
            self._socket_path.unlink()
        self._task = asyncio.create_task(self._server.serve())
        for _ in range(STARTUP_ATTEMPTS):
            if self._server.started:
                os.chmod(self._socket_path, SOCKET_MODE)
                return
            if self._task.done():
                self._task.result()
            await asyncio.sleep(STARTUP_POLL_SECONDS)
        raise RuntimeError("The admin server did not start")

    async def stop(self) -> None:
        self._server.should_exit = True
        if self._task is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        with contextlib.suppress(FileNotFoundError):
            self._socket_path.unlink()
