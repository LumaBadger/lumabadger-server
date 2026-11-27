"""HTTP routes for device pairing and management."""

import ipaddress
import logging
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from openvideo_server.api.dependencies import DeviceAuthCache, create_auth_dependency
from openvideo_server.core.security import (
    PairingLockedOutError,
    PairingManager,
    generate_client_token,
    hash_client_token,
)
from openvideo_server.storage.db import connect_database
from openvideo_server.storage.repository import (
    PairedDevice,
    create_paired_device,
    delete_paired_device,
    list_paired_devices,
)

LOGGER = logging.getLogger(__name__)


class PinResponse(BaseModel):
    pin: str
    expires_at: int
    expires_in_seconds: int


class PairRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_name: str = Field(min_length=1, max_length=128)
    pin: str = Field(min_length=6, max_length=6)

    @field_validator("device_name")
    @classmethod
    def normalize_device_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("device_name cannot be blank")
        return normalized


class PairedDeviceResponse(BaseModel):
    device_id: str
    device_name: str
    client_token: str
    paired_at: int


class DeviceInfo(BaseModel):
    id: str
    device_name: str
    paired_at: int
    last_seen_at: int


def create_auth_router(
    *,
    database_path: str | Path,
    pairing_manager: PairingManager,
    trusted_proxies: list[str] | None = None,
    auth_cache: DeviceAuthCache | None = None,
) -> APIRouter:
    """Create pairing, token issuance, and device-management routes."""
    router = APIRouter()
    device_auth_cache = auth_cache or DeviceAuthCache()
    device_auth = create_auth_dependency(
        database_path,
        require_pairing=True,
        cache=device_auth_cache,
    )
    proxy_networks = _trusted_proxy_networks(trusted_proxies or [])

    @router.get("/pair", response_class=HTMLResponse, include_in_schema=False)
    async def pairing_page(request: Request) -> HTMLResponse:
        if not is_loopback_request(request, proxy_networks):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="The pairing page is only available on the server host",
            )
        return HTMLResponse(_PAIRING_PAGE_HTML)

    @router.post("/api/v1/auth/pin", response_model=PinResponse)
    async def issue_pin(request: Request) -> PinResponse:
        if not is_loopback_request(request, proxy_networks):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Pairing PINs may only be requested from the server host",
            )
        now = int(time.time())
        active = await pairing_manager.issue_pin()
        expires_in = max(0, int(active.expires_at) - now)
        LOGGER.info("Pairing PIN issued; valid for %d seconds", expires_in)
        return PinResponse(
            pin=active.pin,
            expires_at=int(active.expires_at),
            expires_in_seconds=expires_in,
        )

    @router.post(
        "/api/v1/auth/pair",
        response_model=PairedDeviceResponse,
        status_code=status.HTTP_201_CREATED,
    )
    async def pair_device(
        payload: PairRequest,
        request: Request,
    ) -> PairedDeviceResponse:
        try:
            verified = await pairing_manager.verify_and_consume_pin(
                payload.pin,
                source=request_source(request, proxy_networks),
            )
        except PairingLockedOutError as exc:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed pairing attempts; try again later",
                headers={"Retry-After": str(exc.retry_after_seconds)},
            ) from exc
        if not verified:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired pairing PIN",
            )

        client_token = generate_client_token()
        device_id = str(uuid.uuid4())
        paired_at = int(time.time())
        async with connect_database(database_path) as database:
            device = await create_paired_device(
                database,
                device_id=device_id,
                device_name=payload.device_name,
                client_token_hash=hash_client_token(client_token),
                paired_at=paired_at,
            )
        LOGGER.info("Paired new device %s (%s)", device.device_name, device.id)
        return PairedDeviceResponse(
            device_id=device.id,
            device_name=device.device_name,
            client_token=client_token,
            paired_at=device.paired_at,
        )

    @router.get(
        "/api/v1/auth/devices",
        response_model=list[DeviceInfo],
        dependencies=[Depends(device_auth)],
    )
    async def list_devices() -> list[DeviceInfo]:
        async with connect_database(database_path) as database:
            devices = await list_paired_devices(database)
        return [_device_info(device) for device in devices]

    @router.delete(
        "/api/v1/auth/devices/{device_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        response_class=Response,
        dependencies=[Depends(device_auth)],
    )
    async def revoke_device(device_id: str) -> Response:
        async with connect_database(database_path) as database:
            deleted = await delete_paired_device(database, device_id)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Device not found",
            )
        device_auth_cache.invalidate_device(device_id)
        LOGGER.info("Revoked paired device %s", device_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    return router


def _device_info(device: PairedDevice) -> DeviceInfo:
    return DeviceInfo(
        id=device.id,
        device_name=device.device_name,
        paired_at=device.paired_at,
        last_seen_at=device.last_seen_at,
    )


def is_loopback_request(
    request: Request,
    trusted_proxies: list[ipaddress.IPv4Network | ipaddress.IPv6Network] | None = None,
) -> bool:
    """Return whether the originating client is the server host itself.

    When the direct peer is a configured trusted reverse proxy, the first
    X-Forwarded-For entry (or X-Real-IP) identifies the real client.
    """
    host = request_source(request, trusted_proxies)
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def request_source(
    request: Request,
    trusted_proxies: list[ipaddress.IPv4Network | ipaddress.IPv6Network] | None = None,
) -> str:
    """Return the originating client address used for loopback and lockout checks.

    When the direct peer is a configured trusted reverse proxy, the first
    X-Forwarded-For entry (or X-Real-IP) identifies the real client.
    """
    client = request.client
    if client is None:
        return "unknown"

    host = client.host
    if trusted_proxies and _address_in_networks(host, trusted_proxies):
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            candidate = forwarded.split(",", 1)[0].strip()
            if candidate:
                host = candidate
        else:
            real_ip = request.headers.get("x-real-ip")
            if real_ip and real_ip.strip():
                host = real_ip.strip()
    return host


def _trusted_proxy_networks(
    trusted_proxies: list[str],
) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for value in trusted_proxies:
        try:
            network = ipaddress.ip_network(value, strict=False)
        except ValueError:
            continue
        if network.prefixlen == 0:
            continue
        networks.append(network)
    return networks


def _address_in_networks(
    host: str,
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(address in network for network in networks)


_PAIRING_PAGE_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>OpenVideo pairing</title>
<style>
body { font-family: -apple-system, BlinkMacSystemFont, sans-serif; margin: 3rem auto;
       max-width: 28rem; padding: 0 1rem; }
input, button { font-size: 1.1rem; padding: .6rem; width: 100%; margin: .4rem 0; }
#pin { letter-spacing: .4rem; text-align: center; }
#status { margin-top: 1rem; }
</style>
</head>
<body>
<h1>OpenVideo pairing</h1>
<p>Request a PIN, then enter it on your device.</p>
<button id="request">Request pairing PIN</button>
<p id="pin"></p>
<div id="status"></div>
<script>
document.getElementById('request').addEventListener('click', async () => {
  const status = document.getElementById('status');
  status.textContent = 'Requesting PIN...';
  const response = await fetch('/api/v1/auth/pin', { method: 'POST' });
  if (!response.ok) { status.textContent = 'Could not request a PIN.'; return; }
  const body = await response.json();
  document.getElementById('pin').textContent = body.pin;
  status.textContent = 'PIN valid for ' + body.expires_in_seconds + ' seconds.';
});
</script>
</body>
</html>
"""
