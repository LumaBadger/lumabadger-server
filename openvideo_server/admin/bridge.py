"""Methods exposed to the admin window's JavaScript context."""

import re
from pathlib import Path
from typing import Any

from openvideo_server.admin.client import AdminClient, AdminError


def _source_id(name: str) -> str:
    """Derive a stable source id from a folder name."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "source"


class AdminBridge:
    """Wrap client calls in an envelope that JavaScript can display safely."""

    def __init__(self, client: AdminClient | None = None, webview: Any = None) -> None:
        self._client = client or AdminClient()
        self._webview = webview
        self._window: Any = None

    def attach_window(self, window: Any) -> None:
        """Remember the window so the page can open native dialogs."""
        self._window = window

    def get_status(self) -> dict[str, Any]:
        return self._call(self._client.status)

    def get_settings(self) -> dict[str, Any]:
        return self._call(self._client.settings)

    def save_settings(self, values: dict[str, Any]) -> dict[str, Any]:
        return self._call(self._client.save_settings, values)

    def choose_source_folder(self) -> dict[str, Any]:
        """Open a native folder picker and describe the chosen directory."""
        if self._webview is None or self._window is None:
            return {
                "ok": False,
                "error": "Folder selection is only available in the admin window.",
            }
        try:
            selection = self._window.create_file_dialog(
                self._webview.FileDialog.FOLDER,
                allow_multiple=False,
            )
        except Exception as exc:
            return {"ok": False, "error": f"Could not open the folder picker: {exc}"}
        if not selection:
            return {"ok": True, "data": None}
        selected = selection if isinstance(selection, str) else str(selection[0])
        name = Path(selected).name or selected
        return {
            "ok": True,
            "data": {"id": _source_id(name), "name": name, "path": selected},
        }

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
