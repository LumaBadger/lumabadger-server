"""HTTP routes for device pairing and management."""

import ipaddress
import logging
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from openvideo_server.api.dependencies import create_auth_dependency
from openvideo_server.core.security import (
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
) -> APIRouter:
    """Create pairing, token issuance, and device-management routes."""
    router = APIRouter()
    device_auth = create_auth_dependency(database_path, require_pairing=True)

    @router.post("/api/v1/auth/pin", response_model=PinResponse)
    async def issue_pin(request: Request) -> PinResponse:
        if not _is_loopback(request):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Pairing PINs may only be requested from the server host",
            )
        now = int(time.time())
        active = await pairing_manager.issue_pin()
        expires_in = max(0, int(active.expires_at) - now)
        LOGGER.info(
            "Pairing PIN %s issued; valid for %d seconds", active.pin, expires_in
        )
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
    async def pair_device(payload: PairRequest) -> PairedDeviceResponse:
        if not await pairing_manager.verify_and_consume_pin(payload.pin):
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


def _is_loopback(request: Request) -> bool:
    client = request.client
    if client is None:
        return False
    host = client.host
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
