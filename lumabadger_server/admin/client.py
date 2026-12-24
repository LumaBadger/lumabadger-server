"""Stdlib JSON client for the admin Unix-socket API."""

import http.client
import json
import socket
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote

from lumabadger_server import runtime

DEFAULT_TIMEOUT_SECONDS = 10.0


class AdminError(Exception):
    """Raised when the admin service cannot be reached or rejects a request."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class UnixHTTPConnection(http.client.HTTPConnection):
    """An HTTP connection whose transport is a Unix domain socket."""

    def __init__(
        self, socket_path: str, timeout: float = DEFAULT_TIMEOUT_SECONDS
    ) -> None:
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self) -> None:
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connection.settimeout(self.timeout)
        try:
            connection.connect(self._socket_path)
        except OSError:
            connection.close()
            raise
        self.sock = connection


class AdminClient:
    """Call the admin endpoints exposed on the server's Unix socket."""

    def __init__(
        self,
        socket_path: str | Path | None = None,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        connection_factory: Callable[[], http.client.HTTPConnection] | None = None,
    ) -> None:
        self._socket_path = (
            Path(socket_path).expanduser()
            if socket_path is not None
            else runtime.admin_socket_path()
        )
        self._timeout = timeout
        self._connection_factory = connection_factory

    @property
    def socket_path(self) -> Path:
        return self._socket_path

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        connection = None
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {"Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            connection = self._connect()
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            data = response.read()
        except (OSError, http.client.HTTPException) as exc:
            raise AdminError(f"Could not reach the admin service: {exc}") from exc
        finally:
            if connection is not None:
                connection.close()
        if response.status >= 400:
            raise AdminError(_error_detail(data), status=response.status)
        if not data:
            return None
        try:
            return json.loads(data)
        except ValueError as exc:
            raise AdminError("The admin service returned invalid JSON.") from exc

    def _connect(self) -> http.client.HTTPConnection:
        if self._connection_factory is not None:
            return self._connection_factory()
        return UnixHTTPConnection(str(self._socket_path), timeout=self._timeout)

    def status(self) -> dict[str, Any]:
        return self.request("GET", "/admin/api/status")

    def settings(self) -> dict[str, Any]:
        return self.request("GET", "/admin/api/settings")

    def save_settings(self, values: dict[str, Any]) -> dict[str, Any]:
        return self.request("PUT", "/admin/api/settings", values)

    def devices(self) -> list[dict[str, Any]]:
        return self.request("GET", "/admin/api/devices")

    def revoke_device(self, device_id: str) -> dict[str, Any]:
        return self.request("DELETE", f"/admin/api/devices/{quote(device_id, safe='')}")

    def create_pin(self) -> dict[str, Any]:
        return self.request("POST", "/admin/api/pairing/pin")

    def clear_cache(self) -> dict[str, Any]:
        return self.request("POST", "/admin/api/maintenance/cache/clear")

    def optimize_database(self) -> dict[str, Any]:
        return self.request("POST", "/admin/api/maintenance/database/optimize")

    def reset_database(self, confirm: str) -> dict[str, Any]:
        return self.request(
            "POST",
            "/admin/api/maintenance/database/reset",
            {"confirm": confirm},
        )

    def restart(self) -> dict[str, Any]:
        return self.request("POST", "/admin/api/restart")


def _error_detail(payload: bytes) -> str:
    try:
        data = json.loads(payload)
    except (ValueError, UnicodeDecodeError):
        text = payload.decode("utf-8", "replace").strip()
        return text or "The admin request failed"
    if isinstance(data, dict) and "detail" in data:
        detail = data["detail"]
        return detail if isinstance(detail, str) else json.dumps(detail)
    return json.dumps(data)
