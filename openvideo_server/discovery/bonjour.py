"""Bonjour/mDNS advertisement for local network discovery."""

import importlib
import logging
import socket
import uuid
from pathlib import Path
from typing import Any

from openvideo_server import __version__

SERVICE_TYPE = "_openvideo._tcp.local."
DEFAULT_SERVICE_NAME = "OpenVideo-Server"
LOGGER = logging.getLogger(__name__)


def normalize_service_name(name: str) -> str:
    """Replace whitespace in a configured name with hyphens for mDNS."""
    normalized = "-".join(name.split())
    return normalized or DEFAULT_SERVICE_NAME


def server_id_for(server_name: str, hostname: str | None = None) -> str:
    """Derive a stable server identity from the server name and host.

    Renaming the server or changing the machine's hostname changes the result,
    which invalidates saved pairings. Persist an identifier instead if the
    identity must survive those changes.
    """
    host = socket.gethostname() if hostname is None else hostname
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"openvideo:{server_name}:{host}"))


def local_hostname() -> str:
    """Return the fully qualified mDNS hostname for this machine."""
    hostname = socket.gethostname()
    if "." not in hostname:
        hostname = f"{hostname}.local"
    if not hostname.endswith("."):
        hostname += "."
    return hostname


def local_ipv4_addresses() -> list[str]:
    """Return non-loopback IPv4 addresses for this machine."""
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return []
    addresses: list[str] = []
    for info in infos:
        address = info[4][0]
        if not isinstance(address, str):
            continue
        if address == "0.0.0.0" or address.startswith(("127.", "169.254.")):
            continue
        if address not in addresses:
            addresses.append(address)
    return addresses


def build_txt_records(
    *,
    server_id: str,
    version: str,
    requires_auth: bool,
) -> dict[str, str]:
    """Build the TXT metadata advertised with the Bonjour service."""
    return {
        "server_id": server_id,
        "version": version,
        "requires_auth": "true" if requires_auth else "false",
    }


class BonjourAdvertiser:
    """Advertise the server as ``_openvideo._tcp.local`` over mDNS."""

    def __init__(
        self,
        *,
        name: str,
        port: int,
        requires_auth: bool,
        version: str = __version__,
        server_id: str | None = None,
        state_path: str | Path | None = None,
    ) -> None:
        self._name = normalize_service_name(name)
        self._port = port
        self._requires_auth = requires_auth
        self._version = version
        self._server_id = server_id_for(name) if server_id is None else server_id
        self._state_path = None if state_path is None else Path(state_path)
        self._zeroconf: Any | None = None
        self._service_info: Any | None = None

    @property
    def server_id(self) -> str:
        return self._server_id

    @property
    def is_running(self) -> bool:
        return self._zeroconf is not None

    def service_name(self) -> str:
        return f"{self._name}.{SERVICE_TYPE}"

    def txt_records(self) -> dict[str, str]:
        return build_txt_records(
            server_id=self._server_id,
            version=self._version,
            requires_auth=self._requires_auth,
        )

    async def start(self) -> None:
        """Register the service, or log a warning when zeroconf is absent."""
        try:
            zeroconf_asyncio = importlib.import_module("zeroconf.asyncio")
        except ImportError:
            LOGGER.warning("zeroconf is not installed; skipping Bonjour advertisement")
            return

        self._zeroconf = zeroconf_asyncio.AsyncZeroconf()
        previous_name = self._read_previous_name()
        if previous_name is not None and previous_name != self._name:
            previous_info = zeroconf_asyncio.AsyncServiceInfo(
                SERVICE_TYPE,
                f"{previous_name}.{SERVICE_TYPE}",
            )
            try:
                await self._zeroconf.async_unregister_service(previous_info)
            except Exception:
                LOGGER.warning(
                    "Could not remove previous Bonjour advertisement %s",
                    previous_name,
                    exc_info=True,
                )
        service_info_kwargs: dict[str, Any] = {
            "port": self._port,
            "properties": self.txt_records(),
            "server": local_hostname(),
        }
        addresses = local_ipv4_addresses()
        if addresses:
            service_info_kwargs["addresses"] = addresses
        self._service_info = zeroconf_asyncio.AsyncServiceInfo(
            SERVICE_TYPE,
            self.service_name(),
            **service_info_kwargs,
        )
        await self._zeroconf.async_register_service(self._service_info)
        self._write_current_name()
        LOGGER.info("Advertising %s on %s", self.service_name(), SERVICE_TYPE)

    def _read_previous_name(self) -> str | None:
        if self._state_path is None:
            return None
        try:
            previous_name = self._state_path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return previous_name or None

    def _write_current_name(self) -> None:
        if self._state_path is None:
            return
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            self._state_path.write_text(self._name, encoding="utf-8")
        except OSError:
            LOGGER.warning(
                "Could not persist Bonjour advertisement name",
                exc_info=True,
            )

    async def stop(self) -> None:
        """Unregister the service and close the underlying responder."""
        zeroconf = self._zeroconf
        if zeroconf is None:
            return
        try:
            if self._service_info is not None:
                await zeroconf.async_unregister_service(self._service_info)
        finally:
            await zeroconf.async_close()
            self._zeroconf = None
            self._service_info = None
