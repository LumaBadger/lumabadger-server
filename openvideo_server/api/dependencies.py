"""FastAPI dependencies for authenticating paired devices."""

import logging
import time
from collections import OrderedDict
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

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AuthContext:
    """The paired device authenticated for the current request."""

    device_id: str
    device_name: str


AuthDependency = Callable[..., Awaitable[AuthContext | None]]
LAST_SEEN_UPDATE_INTERVAL_SECONDS = 60
AUTH_CACHE_TTL_SECONDS = 30
AUTH_CACHE_LIMIT = 512


@dataclass
class _CachedDeviceAuth:
    context: AuthContext
    expires_at: float
    last_seen_at: int


class DeviceAuthCache:
    """Bounded, short-lived cache of paired-device lookups.

    Revocation and database reset invalidate affected entries so a revoked
    token cannot be used until its cache entry expires.
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = AUTH_CACHE_TTL_SECONDS,
        limit: int = AUTH_CACHE_LIMIT,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._limit = limit
        self._clock = clock
        self._entries: OrderedDict[str, _CachedDeviceAuth] = OrderedDict()

    def get(self, token_hash: str, now: float) -> _CachedDeviceAuth | None:
        entry = self._entries.get(token_hash)
        if entry is None:
            return None
        if entry.expires_at <= now:
            del self._entries[token_hash]
            return None
        self._entries.move_to_end(token_hash)
        return entry

    def put(
        self,
        token_hash: str,
        context: AuthContext,
        *,
        last_seen_at: int,
        now: float,
    ) -> None:
        self._entries[token_hash] = _CachedDeviceAuth(
            context=context,
            expires_at=now + self._ttl_seconds,
            last_seen_at=last_seen_at,
        )
        self._entries.move_to_end(token_hash)
        while len(self._entries) > self._limit:
            self._entries.popitem(last=False)

    def invalidate_device(self, device_id: str) -> None:
        for token_hash, entry in list(self._entries.items()):
            if entry.context.device_id == device_id:
                del self._entries[token_hash]

    def clear(self) -> None:
        self._entries.clear()


def create_auth_dependency(
    database_path: str | Path,
    *,
    require_pairing: bool,
    clock: Callable[[], float] = time.time,
    cache: DeviceAuthCache | None = None,
) -> AuthDependency:
    """Build a dependency that validates ``Authorization: Bearer <token>``."""
    auth_cache = cache or DeviceAuthCache(clock=clock)

    async def get_current_device(
        authorization: Annotated[str | None, Header()] = None,
    ) -> AuthContext | None:
        if not require_pairing:
            return None
        if authorization is None:
            logger.debug("Rejected request with no Authorization header")
            raise _unauthorized()
        scheme, _, token = authorization.partition(" ")
        if scheme.casefold() != "bearer" or not token:
            logger.debug("Rejected request with a malformed Authorization header")
            raise _unauthorized()

        token_hash = hash_client_token(token)
        now = clock()
        current_time = int(now)
        cached = auth_cache.get(token_hash, now)
        if cached is not None:
            if current_time - cached.last_seen_at >= LAST_SEEN_UPDATE_INTERVAL_SECONDS:
                async with connect_database(database_path) as database:
                    await touch_device_last_seen(
                        database,
                        cached.context.device_id,
                        current_time,
                    )
                cached.last_seen_at = current_time
                logger.debug(
                    "Updated last-seen time for device %s", cached.context.device_id
                )
            logger.debug(
                "Authenticated device %s from auth cache", cached.context.device_id
            )
            return cached.context

        async with connect_database(database_path) as database:
            device = await get_device_by_token_hash(database, token_hash)
            if device is None:
                logger.debug("Rejected request with an unknown device token")
                raise _unauthorized()
            if current_time - device.last_seen_at >= LAST_SEEN_UPDATE_INTERVAL_SECONDS:
                await touch_device_last_seen(database, device.id, current_time)
                logger.debug("Updated last-seen time for device %s", device.id)
        context = AuthContext(
            device_id=device.id,
            device_name=device.device_name,
        )
        auth_cache.put(
            token_hash,
            context,
            last_seen_at=current_time,
            now=now,
        )
        logger.debug("Authenticated device %s from the database", device.id)
        return context

    return get_current_device


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="A valid pairing token is required",
        headers={"WWW-Authenticate": "Bearer"},
    )
