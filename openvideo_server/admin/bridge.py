"""Methods exposed to the admin window's JavaScript context."""

from typing import Any

from openvideo_server.admin.client import AdminClient, AdminError


class AdminBridge:
    """Wrap client calls in an envelope that JavaScript can display safely."""

    def __init__(self, client: AdminClient | None = None) -> None:
        self._client = client or AdminClient()

    def get_status(self) -> dict[str, Any]:
        return self._call(self._client.status)

    def get_settings(self) -> dict[str, Any]:
        return self._call(self._client.settings)

    def save_settings(self, values: dict[str, Any]) -> dict[str, Any]:
        return self._call(self._client.save_settings, values)

    def list_devices(self) -> dict[str, Any]:
        return self._call(self._client.devices)

    def revoke_device(self, device_id: str) -> dict[str, Any]:
        return self._call(self._client.revoke_device, device_id)

    def create_pin(self) -> dict[str, Any]:
        return self._call(self._client.create_pin)

    def clear_cache(self) -> dict[str, Any]:
        return self._call(self._client.clear_cache)

    def optimize_database(self) -> dict[str, Any]:
        return self._call(self._client.optimize_database)

    def reset_database(self, confirm: str) -> dict[str, Any]:
        return self._call(self._client.reset_database, confirm)

    def restart(self) -> dict[str, Any]:
        return self._call(self._client.restart)

    def _call(self, operation: Any, *arguments: Any) -> dict[str, Any]:
        try:
            return {"ok": True, "data": operation(*arguments)}
        except AdminError as exc:
            return {"ok": False, "error": str(exc)}
