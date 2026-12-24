"""Tests for the optional admin window."""

import re

import pytest
from pydantic import BaseModel

from lumabadger_server.admin import ui
from lumabadger_server.admin.bridge import AdminBridge
from lumabadger_server.admin.ui import ADMIN_HTML
from lumabadger_server.config import AppConfig


def test_every_html_call_exists_on_the_bridge() -> None:
    calls = set(re.findall(r'call\("([a-z_]+)"', ADMIN_HTML))

    assert "get_status" in calls
    assert "save_settings" in calls
    for name in calls:
        assert hasattr(AdminBridge, name), name


def test_settings_form_covers_every_config_field() -> None:
    paths = set(re.findall(r'path: "([a-z_.]+)"', ADMIN_HTML))
    leaves: set[str] = set()
    for name, model_field in AppConfig.model_fields.items():
        annotation = model_field.annotation
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            leaves.update(f"{name}.{nested}" for nested in annotation.model_fields)
        else:
            leaves.add(name)

    assert leaves - paths == {"sources"}
    for path in paths:
        section, _, key = path.partition(".")
        if not key:
            assert section in AppConfig.model_fields, path
            continue
        model = AppConfig.model_fields[section].annotation
        assert isinstance(model, type) and issubclass(model, BaseModel), path
        assert key in model.model_fields, path


def test_admin_ui_reports_missing_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(_name: str) -> object:
        raise ImportError("webview")

    monkeypatch.setattr(ui.importlib, "import_module", missing)

    with pytest.raises(ui.AdminUiUnavailable) as excinfo:
        ui.run_admin_ui()

    assert 'uv tool install "lumabadger-server[ui]"' in str(excinfo.value)


class _FakeWindow:
    def __init__(self, selection: object) -> None:
        self.selection = selection
        self.calls: list[tuple[object, bool]] = []

    def create_file_dialog(
        self, dialog_type: object, *, allow_multiple: bool = False
    ) -> object:
        self.calls.append((dialog_type, allow_multiple))
        return self.selection


class _FakeWebView:
    class FileDialog:
        FOLDER = 20


def _bridge_with(selection: object) -> tuple[AdminBridge, _FakeWindow]:
    window = _FakeWindow(selection)
    bridge = AdminBridge(webview=_FakeWebView)
    bridge.attach_window(window)
    return bridge, window


def test_bridge_choose_source_folder_describes_the_folder() -> None:
    bridge, window = _bridge_with(("/Volumes/Media/Family & iPhone Clips",))

    result = bridge.choose_source_folder()

    assert result == {
        "ok": True,
        "data": {
            "id": "family-iphone-clips",
            "name": "Family & iPhone Clips",
            "path": "/Volumes/Media/Family & iPhone Clips",
        },
    }
    assert window.calls == [(20, False)]


def test_bridge_choose_source_folder_accepts_a_single_path() -> None:
    bridge, _ = _bridge_with("/Users/jesse/Movies")

    result = bridge.choose_source_folder()

    assert result["ok"] is True
    assert result["data"]["id"] == "movies"
    assert result["data"]["name"] == "Movies"


def test_bridge_choose_source_folder_handles_cancel() -> None:
    bridge, _ = _bridge_with(None)

    assert bridge.choose_source_folder() == {"ok": True, "data": None}


def test_bridge_choose_source_folder_needs_the_window() -> None:
    result = AdminBridge(webview=_FakeWebView).choose_source_folder()

    assert result["ok"] is False
    assert "admin window" in result["error"]


def test_admin_html_uses_the_folder_picker_for_sources() -> None:
    assert 'id="add-source"' in ADMIN_HTML
    assert 'id="sources-body"' in ADMIN_HTML
    assert 'call("choose_source_folder"' in ADMIN_HTML


def test_settings_form_gives_every_field_a_tooltip() -> None:
    field_lines = [
        line
        for line in ADMIN_HTML.splitlines()
        if 'path: "' in line and "label:" in line
    ]

    leaves: set[str] = set()
    for name, model_field in AppConfig.model_fields.items():
        annotation = model_field.annotation
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            leaves.update(f"{name}.{nested}" for nested in annotation.model_fields)
        elif name != "sources":
            leaves.add(name)
    assert len(field_lines) == len(leaves)
    assert [line for line in field_lines if "hint:" not in line] == []
    assert "caption.title = field.hint" in ADMIN_HTML
    assert "input.title = field.hint" in ADMIN_HTML
    assert ".hint {" in ADMIN_HTML


def test_sources_table_keeps_fields_it_does_not_edit() -> None:
    assert "row._source = Object.assign({}, source)" in ADMIN_HTML
    assert "Object.assign({}, rows[index]._source || {})" in ADMIN_HTML


def test_restart_button_starts_hidden_and_follows_the_server() -> None:
    assert 'id="restart" class="danger hidden"' in ADMIN_HTML
    assert "function updateRestartButton(status)" in ADMIN_HTML
    assert 'available ? "danger" : "danger hidden"' in ADMIN_HTML
    assert "status.restart_available" in ADMIN_HTML


def test_refresh_clears_the_stale_restart_banner() -> None:
    assert "function updateRestartBanner(status)" in ADMIN_HTML
    assert "bannerIs(RESTART_BANNER) || bannerIs(MANUAL_RESTART_BANNER)" in ADMIN_HTML
    assert "clearBanner();" in ADMIN_HTML
    assert 'if (bannerKind === "error")' in ADMIN_HTML


def test_paired_devices_follows_server_before_settings() -> None:
    assert re.findall(r"<h2>(.*?)</h2>", ADMIN_HTML)[:3] == [
        "Server",
        "Paired devices",
        "Settings",
    ]


def test_refresh_reloads_the_whole_window() -> None:
    assert "Promise.all([loadStatus(), loadSettings(), loadDevices()])" in ADMIN_HTML
    assert 'el("refresh").addEventListener("click", function (event) {' in ADMIN_HTML
    assert "busy(event.target, refreshAll)" in ADMIN_HTML


def _advanced_paths() -> set[str]:
    match = re.search(r"const ADVANCED_PATHS = \[(.*?)\];", ADMIN_HTML, re.S)

    assert match is not None
    return set(re.findall(r'"([a-z_.]+)"', match.group(1)))


def test_advanced_section_warns_before_editing() -> None:
    assert "<h2>Advanced</h2>" in ADMIN_HTML
    assert "Do not edit these values unless you know what you are doing." in ADMIN_HTML
    assert 'id="advanced-form"' in ADMIN_HTML
    assert 'id="save-advanced"' in ADMIN_HTML
    assert 'id="advanced-message"' in ADMIN_HTML


def test_advanced_section_holds_the_tuning_settings() -> None:
    paths = _advanced_paths()

    assert {
        "pairing.pin_ttl_seconds",
        "pairing.pin_max_uses",
        "binaries.ffmpeg",
        "binaries.ffprobe",
    } <= paths
    assert paths <= set(re.findall(r'path: "([a-z_.]+)"', ADMIN_HTML))


def test_advanced_section_keeps_the_everyday_settings_visible() -> None:
    paths = _advanced_paths()

    assert {
        "server.name",
        "server.port",
        "server.bind_address",
        "network.local_discovery",
        "network.remote_access_enabled",
    }.isdisjoint(paths)


def test_settings_are_split_between_the_two_forms() -> None:
    assert "function isAdvanced(field)" in ADMIN_HTML
    assert 'const advancedForm = el("advanced-form");' in ADMIN_HTML
    assert "(isAdvanced(field) ? advancedForm : form).appendChild(label);" in ADMIN_HTML
    assert 'document.querySelectorAll("input[data-path]")' in ADMIN_HTML


def test_both_save_buttons_report_their_own_message() -> None:
    assert 'saveSettings(el("settings-message"))' in ADMIN_HTML
    assert 'saveSettings(el("advanced-message"))' in ADMIN_HTML
