"""Optional macOS menu-bar helper that launches the admin window."""

import importlib
import subprocess
import sys
from typing import Any

from openvideo_server.admin.client import AdminClient, AdminError


class MenuBarUnavailable(Exception):
    """Raised when the optional menu-bar dependency is not installed."""


class _MenuBar:
    def __init__(self, rumps: Any, client: AdminClient) -> None:
        self._rumps = rumps
        self._client = client
        self._app = rumps.App("OpenVideo", title="OV", quit_button="Quit OpenVideo")
        self._status = rumps.MenuItem("Checking the server...")
        self._app.menu = [
            self._status,
            None,
            rumps.MenuItem("Open Admin...", callback=self._open_admin),
            rumps.MenuItem("Restart Server", callback=self._restart),
        ]
        self._timer = rumps.Timer(self._refresh, 5)

    def run(self) -> None:
        self._refresh(None)
        self._timer.start()
        self._app.run()

    def _refresh(self, _sender: Any) -> None:
        try:
            status = self._client.status()
        except AdminError:
            self._status.title = "Server not running"
            self._app.title = "OV (stopped)"
            return
        self._status.title = f"{status['name']} on port {status['port']}"
        self._app.title = "OV"

    def _open_admin(self, _sender: Any) -> None:
        subprocess.Popen(
            [sys.executable, "-m", "openvideo_server.cli", "admin"],
            start_new_session=True,
        )

    def _restart(self, _sender: Any) -> None:
        try:
            self._client.restart()
        except AdminError as exc:
            self._rumps.alert("Restart failed", str(exc))


def run_menu_bar(client: AdminClient | None = None) -> None:
    """Run the menu-bar helper and block until the user quits it."""
    try:
        rumps: Any = importlib.import_module("rumps")
    except ImportError as exc:
        raise MenuBarUnavailable(
            "The menu-bar helper needs the optional ui dependencies. "
            'Install them with: uv tool install --from ".[ui]" openvideo-server',
        ) from exc
    _MenuBar(rumps, client or AdminClient()).run()
