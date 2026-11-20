"""Bonjour/mDNS advertisement for local network discovery."""

import importlib
import logging
import socket
import uuid
from typing import Any

from openvideo_server import __version__

SERVICE_TYPE = "_openvideo._tcp.local."
LOGGER = logging.getLogger(__name__)


def server_id_for(server_name: str, hostname: str | None = None) -> str:
    """Derive a stable server identity from the server name and host."""
    host = socket.gethostname() if hostname is None else hostname
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"openvideo:{server_name}:{host}"))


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
    ) -> None:
        self._name = name
        self._port = port
        self._requires_auth = requires_auth
        self._version = version
        self._server_id = server_id_for(name) if server_id is None else server_id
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
        self._service_info = zeroconf_asyncio.AsyncServiceInfo(
            SERVICE_TYPE,
            self.service_name(),
            port=self._port,
            properties=self.txt_records(),
        )
        await self._zeroconf.async_register_service(self._service_info)
        LOGGER.info("Advertising %s on %s", self.service_name(), SERVICE_TYPE)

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
