"""Device pairing credentials and ephemeral PIN management."""

import asyncio
import hashlib
import math
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass

DEFAULT_PIN_TTL_SECONDS = 300
DEFAULT_MAX_FAILED_ATTEMPTS = 5
DEFAULT_LOCKOUT_SECONDS = 300


class PairingLockedOutError(Exception):
    """Raised when repeated failed pairing attempts trigger a lockout."""

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("Too many failed pairing attempts")
        self.retry_after_seconds = retry_after_seconds


@dataclass(frozen=True)
class ActivePin:
    """A short-lived pairing PIN and its absolute expiry timestamp."""

    pin: str
    expires_at: float


class PairingManager:
    """Issue and consume single-use, short-lived pairing PINs."""

    def __init__(
        self,
        *,
        pin_ttl_seconds: int = DEFAULT_PIN_TTL_SECONDS,
        max_failed_attempts: int = DEFAULT_MAX_FAILED_ATTEMPTS,
        lockout_seconds: int = DEFAULT_LOCKOUT_SECONDS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if pin_ttl_seconds <= 0:
            raise ValueError("pin_ttl_seconds must be positive")
        if max_failed_attempts <= 0:
            raise ValueError("max_failed_attempts must be positive")
        if lockout_seconds <= 0:
            raise ValueError("lockout_seconds must be positive")
        self._pin_ttl_seconds = pin_ttl_seconds
        self._max_failed_attempts = max_failed_attempts
        self._lockout_seconds = lockout_seconds
        self._clock = clock
        self._active_pin: ActivePin | None = None
        self._failed_attempts = 0
        self._locked_until = 0.0
        self._lock = asyncio.Lock()

    async def issue_pin(self) -> ActivePin:
        """Create a new six-digit PIN, replacing any previously active PIN."""
        async with self._lock:
            pin = f"{secrets.randbelow(1_000_000):06d}"
            expires_at = self._clock() + self._pin_ttl_seconds
            active = ActivePin(pin=pin, expires_at=expires_at)
            self._active_pin = active
            return active

    async def has_active_pin(self) -> bool:
        """Return whether an unexpired PIN is currently available."""
        async with self._lock:
            return self._current_pin() is not None

    async def verify_and_consume_pin(self, pin: str) -> bool:
        """Validate a PIN once, consuming it on success.

        Raises PairingLockedOutError after repeated failed guesses.
        """
        async with self._lock:
            self._raise_if_locked_out()
            active = self._current_pin()
            if active is None:
                return False
            if not secrets.compare_digest(active.pin, pin):
                self._failed_attempts += 1
                if self._failed_attempts >= self._max_failed_attempts:
                    self._locked_until = self._clock() + self._lockout_seconds
                    self._failed_attempts = 0
                    raise PairingLockedOutError(self._lockout_seconds)
                return False
            self._active_pin = None
            self._failed_attempts = 0
            return True

    async def lockout_remaining_seconds(self) -> int:
        """Return whole seconds until pairing attempts are allowed again."""
        async with self._lock:
            return max(0, math.ceil(self._locked_until - self._clock()))

    def _raise_if_locked_out(self) -> None:
        remaining = self._locked_until - self._clock()
        if remaining > 0:
            raise PairingLockedOutError(math.ceil(remaining))

    def _current_pin(self) -> ActivePin | None:
        active = self._active_pin
        if active is None:
            return None
        if active.expires_at <= self._clock():
            self._active_pin = None
            return None
        return active


def generate_client_token() -> str:
    """Return a cryptographically secure bearer token for a paired device."""
    return secrets.token_urlsafe(32)


def hash_client_token(token: str) -> str:
    """Return the stable SHA-256 digest used to persist a client token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
