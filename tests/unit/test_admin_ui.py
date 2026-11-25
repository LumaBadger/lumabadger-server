"""Tests for the optional admin window and menu-bar helpers."""

import re

import pytest

from openvideo_server.admin import ui
from openvideo_server.admin.bridge import AdminBridge
from openvideo_server.admin.ui import ADMIN_HTML
from openvideo_server.macos import menubar


def test_every_html_call_exists_on_the_bridge() -> None:
    calls = set(re.findall(r'call\("([a-z_]+)"', ADMIN_HTML))

    assert "get_status" in calls
    assert "save_settings" in calls
    for name in calls:
        assert hasattr(AdminBridge, name), name


def test_admin_ui_reports_missing_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(_name: str) -> object:
        raise ImportError("webview")

    monkeypatch.setattr(ui.importlib, "import_module", missing)

    with pytest.raises(ui.AdminUiUnavailable) as excinfo:
        ui.run_admin_ui()

    assert "openvideo-server[ui]" in str(excinfo.value)


def test_menu_bar_reports_missing_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(_name: str) -> object:
        raise ImportError("rumps")

    monkeypatch.setattr(menubar.importlib, "import_module", missing)

    with pytest.raises(menubar.MenuBarUnavailable) as excinfo:
        menubar.run_menu_bar()

    assert "openvideo-server[ui]" in str(excinfo.value)
