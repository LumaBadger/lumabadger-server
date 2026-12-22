"""Tests for Bonjour service advertisement helpers."""

import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest

from lumabadger_server.discovery import bonjour as bonjour_module
from lumabadger_server.discovery.bonjour import (
    SERVICE_TYPE,
    BonjourAdvertiser,
    build_txt_records,
    normalize_service_name,
    server_id_for,
)


class FakeServiceInfo:
    service_type: str
    name: str
    kwargs: dict[str, object]

    def __init__(self, service_type: str, name: str, **kwargs: object) -> None:
        self.service_type = service_type
        self.name = name
        self.kwargs = kwargs


class FakeZeroconf:
    instances: list["FakeZeroconf"] = []

    def __init__(self) -> None:
        self.registered: list[FakeServiceInfo] = []
        self.unregistered: list[FakeServiceInfo] = []
        self.registered_completed: list[FakeServiceInfo] = []
        self.withdrawn: list[FakeServiceInfo] = []
        self.allow_name_change = False
        self.closed = False
        FakeZeroconf.instances.append(self)

    async def async_register_service(
        self,
        service_info: FakeServiceInfo,
        *,
        allow_name_change: bool = False,
    ) -> object:
        self.allow_name_change = allow_name_change
        self.registered.append(service_info)

        async def announce() -> None:
            self.registered_completed.append(service_info)

        return announce()

    async def async_unregister_service(self, service_info: FakeServiceInfo) -> object:
        self.unregistered.append(service_info)

        async def withdraw() -> None:
            self.withdrawn.append(service_info)

        return withdraw()

    async def async_close(self) -> None:
        self.closed = True


def test_server_id_is_stable_and_sensitive_to_name_and_host() -> None:
    first = server_id_for("Living Room Mac", hostname="studio.local")

    assert first == server_id_for("Living Room Mac", hostname="studio.local")
    assert first != server_id_for("Office Mac", hostname="studio.local")
    assert first != server_id_for("Living Room Mac", hostname="other.local")
    assert SERVICE_TYPE == "_lumabadger._tcp.local."
    assert UUID(first) == uuid5(
        NAMESPACE_URL, "lumabadger:Living Room Mac:studio.local"
    )


def test_build_txt_records_marks_pairing_requirement() -> None:
    assert build_txt_records(
        server_id="server-1",
        version="0.1.0",
        requires_auth=True,
    ) == {
        "server_id": "server-1",
        "version": "0.1.0",
        "requires_auth": "true",
    }
    assert build_txt_records(
        server_id="server-1",
        version="0.1.0",
        requires_auth=False,
    ) == {
        "server_id": "server-1",
        "version": "0.1.0",
        "requires_auth": "false",
    }


def test_normalize_service_name_replaces_whitespace_and_dots_with_hyphens() -> None:
    assert normalize_service_name("Living Room Mac") == "Living-Room-Mac"
    assert normalize_service_name("  Living   Room  ") == "Living-Room"
    assert normalize_service_name("LumaBadger") == "LumaBadger"
    assert normalize_service_name("Jesses-Mac-mini.local") == "Jesses-Mac-mini-local"
    assert normalize_service_name("My..Server") == "My-Server"
    assert normalize_service_name("   ") == "LumaBadger-Server"


def test_advertiser_uses_dotted_server_name_without_dots_in_service_label() -> None:
    advertiser = BonjourAdvertiser(
        name="Jesses-Mac-mini.local",
        port=8080,
        requires_auth=True,
        version="0.9.3",
        server_id="server-1",
    )

    assert advertiser.service_name() == f"Jesses-Mac-mini-local.{SERVICE_TYPE}"


def test_advertiser_exposes_service_name_and_txt_records() -> None:
    advertiser = BonjourAdvertiser(
        name="Living Room",
        port=8080,
        requires_auth=False,
        version="9.9.9",
        server_id="server-1",
    )

    assert advertiser.server_id == "server-1"
    assert advertiser.service_name() == f"Living-Room.{SERVICE_TYPE}"
    assert advertiser.txt_records() == {
        "server_id": "server-1",
        "version": "9.9.9",
        "requires_auth": "false",
    }


@pytest.mark.asyncio
async def test_start_removes_previous_advertisement_after_rename(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "bonjour_service_name"
    state_path.write_text("Old Name", encoding="utf-8")
    FakeZeroconf.instances.clear()
    fake_module = SimpleNamespace(
        AsyncZeroconf=FakeZeroconf,
        AsyncServiceInfo=FakeServiceInfo,
    )
    advertiser = BonjourAdvertiser(
        name="New Name",
        port=8080,
        requires_auth=True,
        version="0.1.0",
        server_id="server-1",
        state_path=state_path,
    )

    with patch("importlib.import_module", return_value=fake_module):
        await advertiser.start()

    responder = FakeZeroconf.instances[0]
    assert [info.name for info in responder.unregistered] == [
        f"Old Name.{SERVICE_TYPE}"
    ]
    previous_info = responder.unregistered[0]
    assert previous_info.kwargs["port"] == 8080
    assert str(previous_info.kwargs["server"]).endswith(".local.")
    assert [info.name for info in responder.withdrawn] == [f"Old Name.{SERVICE_TYPE}"]
    assert [info.name for info in responder.registered] == [f"New-Name.{SERVICE_TYPE}"]
    assert [info.name for info in responder.registered_completed] == [
        f"New-Name.{SERVICE_TYPE}"
    ]
    assert state_path.read_text(encoding="utf-8") == "New-Name"

    await advertiser.stop()


@pytest.mark.asyncio
async def test_start_does_not_remove_current_advertisement_when_unchanged(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "bonjour_service_name"
    state_path.write_text("Living-Room", encoding="utf-8")
    FakeZeroconf.instances.clear()
    fake_module = SimpleNamespace(
        AsyncZeroconf=FakeZeroconf,
        AsyncServiceInfo=FakeServiceInfo,
    )
    advertiser = BonjourAdvertiser(
        name="Living Room",
        port=8080,
        requires_auth=True,
        version="0.1.0",
        server_id="server-1",
        state_path=state_path,
    )

    with patch("importlib.import_module", return_value=fake_module):
        await advertiser.start()

    responder = FakeZeroconf.instances[0]
    assert responder.unregistered == []
    assert [info.name for info in responder.registered] == [
        f"Living-Room.{SERVICE_TYPE}"
    ]

    await advertiser.stop()


@pytest.mark.asyncio
async def test_start_replaces_legacy_spaced_advertisement(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "bonjour_service_name"
    state_path.write_text("Living Room", encoding="utf-8")
    FakeZeroconf.instances.clear()
    fake_module = SimpleNamespace(
        AsyncZeroconf=FakeZeroconf,
        AsyncServiceInfo=FakeServiceInfo,
    )
    advertiser = BonjourAdvertiser(
        name="Living Room",
        port=8080,
        requires_auth=True,
        version="0.1.0",
        server_id="server-1",
        state_path=state_path,
    )

    with patch("importlib.import_module", return_value=fake_module):
        await advertiser.start()

    responder = FakeZeroconf.instances[0]
    assert [info.name for info in responder.unregistered] == [
        f"Living Room.{SERVICE_TYPE}"
    ]
    assert [info.name for info in responder.registered] == [
        f"Living-Room.{SERVICE_TYPE}"
    ]
    assert state_path.read_text(encoding="utf-8") == "Living-Room"

    await advertiser.stop()


@pytest.mark.asyncio
async def test_start_replaces_legacy_dotted_advertisement(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "bonjour_service_name"
    state_path.write_text("Jesses-Mac-mini.local", encoding="utf-8")
    FakeZeroconf.instances.clear()
    fake_module = SimpleNamespace(
        AsyncZeroconf=FakeZeroconf,
        AsyncServiceInfo=FakeServiceInfo,
    )
    advertiser = BonjourAdvertiser(
        name="Jesses-Mac-mini.local",
        port=8080,
        requires_auth=True,
        version="0.9.3",
        server_id="server-1",
        state_path=state_path,
    )

    with patch("importlib.import_module", return_value=fake_module):
        await advertiser.start()

    responder = FakeZeroconf.instances[0]
    assert [info.name for info in responder.unregistered] == [
        f"Jesses-Mac-mini.local.{SERVICE_TYPE}"
    ]
    assert [info.name for info in responder.registered] == [
        f"Jesses-Mac-mini-local.{SERVICE_TYPE}"
    ]
    assert state_path.read_text(encoding="utf-8") == "Jesses-Mac-mini-local"

    await advertiser.stop()


@pytest.mark.asyncio
async def test_start_is_a_noop_when_zeroconf_is_unavailable() -> None:
    advertiser = BonjourAdvertiser(
        name="LumaBadger",
        port=8080,
        requires_auth=True,
    )

    with patch("importlib.import_module", side_effect=ImportError("missing")):
        await advertiser.start()

    await advertiser.stop()


@pytest.mark.asyncio
async def test_start_registers_and_stop_unregisters_service() -> None:
    FakeZeroconf.instances.clear()
    fake_module = SimpleNamespace(
        AsyncZeroconf=FakeZeroconf,
        AsyncServiceInfo=FakeServiceInfo,
    )
    advertiser = BonjourAdvertiser(
        name="Living Room",
        port=8080,
        requires_auth=True,
        version="0.1.0",
        server_id="server-1",
    )

    with (
        patch(
            "lumabadger_server.discovery.bonjour.local_hostname",
            return_value="test-host.local.",
        ),
        patch(
            "lumabadger_server.discovery.bonjour.local_ipv4_addresses",
            return_value=["192.0.2.10"],
        ),
        patch("importlib.import_module", return_value=fake_module) as importer,
    ):
        await advertiser.start()

    importer.assert_called_once_with("zeroconf.asyncio")
    responder = FakeZeroconf.instances[0]
    assert responder.allow_name_change is True
    assert len(responder.registered) == 1
    service_info = responder.registered[0]
    assert service_info.service_type == SERVICE_TYPE
    assert service_info.name == f"Living-Room.{SERVICE_TYPE}"
    assert service_info.kwargs["port"] == 8080
    assert service_info.kwargs["server"] == "test-host.local."
    assert service_info.kwargs["addresses"] == ["192.0.2.10"]
    assert service_info.kwargs["properties"] == {
        "server_id": "server-1",
        "version": "0.1.0",
        "requires_auth": "true",
    }
    assert responder.registered_completed == [service_info]

    await advertiser.stop()

    assert responder.unregistered == [service_info]
    assert responder.withdrawn == [service_info]
    assert responder.closed is True

    await advertiser.stop()


def test_is_physical_interface_accepts_physical_and_rejects_virtual_adapters() -> None:
    for name in ("en0", "en5", "eth0", "wlan0", "wl0", "bond0"):
        assert bonjour_module._is_physical_interface(name) is True
    for name in (
        "vmnet1",
        "vmnet8",
        "utun3",
        "bridge100",
        "awdl0",
        "llw0",
        "ap1",
        "lo0",
        "docker0",
        "veth12",
        "tailscale0",
        "wg0",
        "zt0",
    ):
        assert bonjour_module._is_physical_interface(name) is False


def test_local_ipv4_addresses_skips_virtual_and_link_local(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        bonjour_module.socket,
        "if_nameindex",
        lambda: [
            (1, "lo0"),
            (2, "en0"),
            (3, "vmnet8"),
            (4, "utun2"),
            (5, "en1"),
            (6, "bridge100"),
            (7, "eth0"),
            (8, "tailscale0"),
            (9, "docker0"),
        ],
    )
    addresses = {
        "en0": "192.168.144.5",
        "vmnet8": "172.16.1.1",
        "utun2": "100.64.0.4",
        "en1": "192.168.144.62",
        "bridge100": "192.168.64.1",
        "eth0": "10.0.0.5",
        "tailscale0": "100.100.0.1",
        "docker0": "172.17.0.1",
    }
    monkeypatch.setattr(
        bonjour_module,
        "_interface_ipv4",
        lambda name: addresses.get(name),
    )

    assert bonjour_module.local_ipv4_addresses() == [
        "192.168.144.5",
        "192.168.144.62",
        "10.0.0.5",
    ]


def test_local_ipv4_addresses_drops_unusable_addresses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        bonjour_module.socket,
        "if_nameindex",
        lambda: [(1, "en0"), (2, "en1"), (3, "en2"), (4, "en3")],
    )
    addresses = {
        "en0": "0.0.0.0",
        "en1": "127.0.0.1",
        "en2": "169.254.10.20",
        "en3": None,
    }
    monkeypatch.setattr(
        bonjour_module,
        "_interface_ipv4",
        lambda name: addresses.get(name),
    )

    assert bonjour_module.local_ipv4_addresses() == []


@pytest.mark.asyncio
async def test_start_surfaces_announcement_failure(tmp_path: Path) -> None:
    class FailingZeroconf(FakeZeroconf):
        async def async_register_service(
            self,
            service_info: FakeServiceInfo,
            *,
            allow_name_change: bool = False,
        ) -> object:
            self.allow_name_change = allow_name_change
            self.registered.append(service_info)

            async def announce() -> None:
                raise RuntimeError("announcement failed")

            return announce()

    state_path = tmp_path / "bonjour_service_name"
    FakeZeroconf.instances.clear()
    fake_module = SimpleNamespace(
        AsyncZeroconf=FailingZeroconf,
        AsyncServiceInfo=FakeServiceInfo,
    )
    advertiser = BonjourAdvertiser(
        name="Living Room",
        port=8080,
        requires_auth=True,
        version="0.1.0",
        server_id="server-1",
        state_path=state_path,
    )

    with (
        patch(
            "lumabadger_server.discovery.bonjour.local_hostname",
            return_value="test-host.local.",
        ),
        patch(
            "lumabadger_server.discovery.bonjour.local_ipv4_addresses",
            return_value=["192.0.2.10"],
        ),
        patch("importlib.import_module", return_value=fake_module),
        pytest.raises(RuntimeError, match="announcement failed"),
    ):
        await advertiser.start()

    assert not state_path.exists()
    responder = FailingZeroconf.instances[0]
    assert responder.closed is True

    await advertiser.stop()

    assert responder.unregistered == []
    assert responder.closed is True


@pytest.mark.asyncio
async def test_start_persists_actual_name_after_collision_rename(
    tmp_path: Path,
) -> None:
    class RenamingZeroconf(FakeZeroconf):
        async def async_register_service(
            self,
            service_info: FakeServiceInfo,
            *,
            allow_name_change: bool = False,
        ) -> object:
            self.allow_name_change = allow_name_change
            self.registered.append(service_info)
            if allow_name_change:
                service_info.name = f"Living-Room-2.{SERVICE_TYPE}"

            async def announce() -> None:
                self.registered_completed.append(service_info)

            return announce()

    state_path = tmp_path / "bonjour_service_name"
    FakeZeroconf.instances.clear()
    fake_module = SimpleNamespace(
        AsyncZeroconf=RenamingZeroconf,
        AsyncServiceInfo=FakeServiceInfo,
    )
    advertiser = BonjourAdvertiser(
        name="Living Room",
        port=8080,
        requires_auth=True,
        version="0.1.0",
        server_id="server-1",
        state_path=state_path,
    )

    with (
        patch(
            "lumabadger_server.discovery.bonjour.local_hostname",
            return_value="test-host.local.",
        ),
        patch(
            "lumabadger_server.discovery.bonjour.local_ipv4_addresses",
            return_value=["192.0.2.10"],
        ),
        patch("importlib.import_module", return_value=fake_module),
    ):
        await advertiser.start()

    responder = RenamingZeroconf.instances[0]
    assert responder.allow_name_change is True
    assert advertiser.service_name() == f"Living-Room-2.{SERVICE_TYPE}"
    assert state_path.read_text(encoding="utf-8") == "Living-Room-2"
    assert [info.name for info in responder.registered_completed] == [
        f"Living-Room-2.{SERVICE_TYPE}"
    ]

    await advertiser.stop()

    assert [info.name for info in responder.unregistered] == [
        f"Living-Room-2.{SERVICE_TYPE}"
    ]
    assert [info.name for info in responder.withdrawn] == [
        f"Living-Room-2.{SERVICE_TYPE}"
    ]


@pytest.mark.asyncio
async def test_start_warns_when_no_physical_address_is_available(
    caplog: pytest.LogCaptureFixture,
) -> None:
    FakeZeroconf.instances.clear()
    fake_module = SimpleNamespace(
        AsyncZeroconf=FakeZeroconf,
        AsyncServiceInfo=FakeServiceInfo,
    )
    advertiser = BonjourAdvertiser(
        name="Living Room",
        port=8080,
        requires_auth=True,
        version="0.1.0",
        server_id="server-1",
    )

    with (
        patch(
            "lumabadger_server.discovery.bonjour.local_hostname",
            return_value="test-host.local.",
        ),
        patch(
            "lumabadger_server.discovery.bonjour.local_ipv4_addresses",
            return_value=[],
        ),
        patch("importlib.import_module", return_value=fake_module),
        caplog.at_level(
            logging.WARNING,
            logger="lumabadger_server.discovery.bonjour",
        ),
    ):
        await advertiser.start()

    responder = FakeZeroconf.instances[0]
    assert "addresses" not in responder.registered[0].kwargs
    assert "No physical IPv4 address found" in caplog.text

    await advertiser.stop()


@pytest.mark.asyncio
async def test_stop_continues_when_unregister_fails(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class UnregisterFailingZeroconf(FakeZeroconf):
        async def async_unregister_service(
            self, service_info: FakeServiceInfo
        ) -> object:
            self.unregistered.append(service_info)

            async def withdraw() -> None:
                raise RuntimeError("goodbye failed")

            return withdraw()

    FakeZeroconf.instances.clear()
    fake_module = SimpleNamespace(
        AsyncZeroconf=UnregisterFailingZeroconf,
        AsyncServiceInfo=FakeServiceInfo,
    )
    advertiser = BonjourAdvertiser(
        name="Living Room",
        port=8080,
        requires_auth=True,
        version="0.1.0",
        server_id="server-1",
    )

    with (
        patch(
            "lumabadger_server.discovery.bonjour.local_hostname",
            return_value="test-host.local.",
        ),
        patch(
            "lumabadger_server.discovery.bonjour.local_ipv4_addresses",
            return_value=["192.0.2.10"],
        ),
        patch("importlib.import_module", return_value=fake_module),
    ):
        await advertiser.start()

    responder = UnregisterFailingZeroconf.instances[0]
    with caplog.at_level(
        logging.WARNING,
        logger="lumabadger_server.discovery.bonjour",
    ):
        await advertiser.stop()

    assert responder.closed is True
    assert "Could not remove Bonjour advertisement" in caplog.text

    await advertiser.stop()

    assert len(responder.unregistered) == 1


@pytest.mark.asyncio
async def test_stop_continues_when_responder_close_fails(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class CloseFailingZeroconf(FakeZeroconf):
        async def async_close(self) -> None:
            raise RuntimeError("close failed")

    FakeZeroconf.instances.clear()
    fake_module = SimpleNamespace(
        AsyncZeroconf=CloseFailingZeroconf,
        AsyncServiceInfo=FakeServiceInfo,
    )
    advertiser = BonjourAdvertiser(
        name="Living Room",
        port=8080,
        requires_auth=True,
        version="0.1.0",
        server_id="server-1",
    )

    with (
        patch(
            "lumabadger_server.discovery.bonjour.local_hostname",
            return_value="test-host.local.",
        ),
        patch(
            "lumabadger_server.discovery.bonjour.local_ipv4_addresses",
            return_value=["192.0.2.10"],
        ),
        patch("importlib.import_module", return_value=fake_module),
    ):
        await advertiser.start()

    responder = CloseFailingZeroconf.instances[0]
    with caplog.at_level(
        logging.WARNING,
        logger="lumabadger_server.discovery.bonjour",
    ):
        await advertiser.stop()

    assert [info.name for info in responder.unregistered] == [
        f"Living-Room.{SERVICE_TYPE}"
    ]
    assert "Could not close Bonjour responder" in caplog.text

    await advertiser.stop()

    assert len(responder.unregistered) == 1
