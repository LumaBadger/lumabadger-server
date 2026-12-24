"""Tests for the stdlib admin client and the JavaScript bridge."""

import http.client
import json
from typing import Any, cast

import pytest

from lumabadger_server.admin.bridge import AdminBridge
from lumabadger_server.admin.client import AdminClient, AdminError


class _FakeResponse:
    def __init__(self, status: int, payload: Any) -> None:
        self.status = status
        self._payload = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._payload


class _FakeConnection(http.client.HTTPConnection):
    def __init__(self, response: _FakeResponse, recorder: dict[str, Any]) -> None:
        super().__init__("localhost")
        self._response = response
        self._recorder = recorder

    def request(
        self,
        method: str,
        url: str,
        body: Any = None,
        headers: Any = None,
        *,
        encode_chunked: bool = False,
    ) -> None:
        self._recorder.update(
            method=method,
            url=url,
            body=body,
            headers=headers,
        )

    def getresponse(self) -> http.client.HTTPResponse:
        return cast(http.client.HTTPResponse, self._response)

    def close(self) -> None:
        self._recorder["closed"] = True


def _client(
    status: int = 200, payload: Any = None
) -> tuple[AdminClient, dict[str, Any]]:
    recorder: dict[str, Any] = {}
    response = _FakeResponse(status, payload)
    client = AdminClient(
        "/tmp/lumabadger-admin-test.sock",
        connection_factory=lambda: _FakeConnection(response, recorder),
    )
    return client, recorder


def test_status_returns_parsed_json() -> None:
    client, recorder = _client(200, {"name": "LumaBadger", "port": 8080})

    assert client.status() == {"name": "LumaBadger", "port": 8080}
    assert recorder["method"] == "GET"
    assert recorder["url"] == "/admin/api/status"
    assert recorder["body"] is None
    assert recorder["closed"] is True


def test_save_settings_sends_json_body() -> None:
    client, recorder = _client(
        200, {"valid": True, "values": {}, "restart_required": True}
    )

    client.save_settings({"server": {"port": 9090}})

    assert recorder["method"] == "PUT"
    assert recorder["url"] == "/admin/api/settings"
    assert json.loads(recorder["body"]) == {"server": {"port": 9090}}
    assert recorder["headers"]["Content-Type"] == "application/json"


def test_revoke_device_quotes_the_identifier() -> None:
    client, recorder = _client(200, {"message": "Device revoked"})

    client.revoke_device("device/one")

    assert recorder["method"] == "DELETE"
    assert recorder["url"] == "/admin/api/devices/device%2Fone"


def test_reset_database_sends_confirmation() -> None:
    client, recorder = _client(200, {"message": "Database reset"})

    client.reset_database("RESET")

    assert recorder["url"] == "/admin/api/maintenance/database/reset"
    assert json.loads(recorder["body"]) == {"confirm": "RESET"}


def test_error_response_surfaces_detail_and_status() -> None:
    client, _ = _client(404, {"detail": "Unknown device"})

    with pytest.raises(AdminError) as excinfo:
        client.revoke_device("missing")

    assert str(excinfo.value) == "Unknown device"
    assert excinfo.value.status == 404


def test_connection_failure_is_wrapped() -> None:
    def explode() -> http.client.HTTPConnection:
        raise OSError("socket missing")

    client = AdminClient(
        "/tmp/lumabadger-admin-test.sock",
        connection_factory=explode,
    )

    with pytest.raises(AdminError) as excinfo:
        client.status()

    assert "Could not reach the admin service" in str(excinfo.value)
    assert excinfo.value.status is None


def test_bridge_wraps_success() -> None:
    client, _ = _client(200, {"name": "LumaBadger", "port": 8080})
    bridge = AdminBridge(client)

    assert bridge.get_status() == {
        "ok": True,
        "data": {"name": "LumaBadger", "port": 8080},
    }


def test_bridge_wraps_errors() -> None:
    client, _ = _client(400, {"detail": "Type RESET to confirm the reset"})
    bridge = AdminBridge(client)

    assert bridge.reset_database("nope") == {
        "ok": False,
        "error": "Type RESET to confirm the reset",
    }


def test_invalid_json_becomes_admin_error(monkeypatch: pytest.MonkeyPatch) -> None:
    client, recorder = _client()
    monkeypatch.setattr(_FakeResponse, "read", lambda self: b"{")
    with pytest.raises(AdminError, match="invalid JSON"):
        client.create_pin()
    assert recorder["closed"]
