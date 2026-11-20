"""FastAPI dependencies for authenticating paired devices."""

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from fastapi import Header, HTTPException, status

from openvideo_server.core.security import hash_client_token
from openvideo_server.storage.db import connect_database
from openvideo_server.storage.repository import (
    get_device_by_token_hash,
    touch_device_last_seen,
)


@dataclass(frozen=True)
class AuthContext:
    """The paired device authenticated for the current request."""

    device_id: str
    device_name: str


AuthDependency = Callable[..., Awaitable[AuthContext | None]]
LAST_SEEN_UPDATE_INTERVAL_SECONDS = 60


def create_auth_dependency(
    database_path: str | Path,
    *,
    require_pairing: bool,
) -> AuthDependency:
    """Build a dependency that validates ``Authorization: Bearer <token>``."""

    async def get_current_device(
        authorization: Annotated[str | None, Header()] = None,
    ) -> AuthContext | None:
        if not require_pairing:
            return None
        if authorization is None:
            raise _unauthorized()
        scheme, _, token = authorization.partition(" ")
        if scheme.casefold() != "bearer" or not token:
            raise _unauthorized()

        token_hash = hash_client_token(token)
        now = int(time.time())
        async with connect_database(database_path) as database:
            device = await get_device_by_token_hash(database, token_hash)
            if device is None:
                raise _unauthorized()
            if now - device.last_seen_at >= LAST_SEEN_UPDATE_INTERVAL_SECONDS:
                await touch_device_last_seen(database, device.id, now)
        return AuthContext(device_id=device.id, device_name=device.device_name)

    return get_current_device


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="A valid pairing token is required",
        headers={"WWW-Authenticate": "Bearer"},
    )
