"""Device pairing credentials and ephemeral PIN management."""

import asyncio
import hashlib
import math
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, replace

DEFAULT_PIN_TTL_SECONDS = 300
DEFAULT_PIN_MAX_USES = 1
DEFAULT_MAX_FAILED_ATTEMPTS = 5
DEFAULT_LOCKOUT_SECONDS = 300
DEFAULT_MAX_TRACKED_SOURCES = 1_024
_SOURCE_STATE_RETENTION_SECONDS = 3_600


class PairingLockedOutError(Exception):
    """Raised when repeated failed pairing attempts trigger a lockout."""

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("Too many failed pairing attempts")
        self.retry_after_seconds = retry_after_seconds


@dataclass(frozen=True)
class ActivePin:
    """A short-lived pairing PIN, its expiry, and its remaining uses."""

    pin: str
    expires_at: float
    max_uses: int = 1
    uses_remaining: int = 1


@dataclass
class _SourceAttempts:
    """Failed pairing state for one requesting client address."""

    failed_attempts: int = 0
    locked_until: float = 0.0
    last_attempt_at: float = 0.0


class PairingManager:
    """Issue and consume short-lived pairing PINs with a bounded use count."""

    def __init__(
        self,
        *,
        pin_ttl_seconds: int = DEFAULT_PIN_TTL_SECONDS,
        pin_max_uses: int = DEFAULT_PIN_MAX_USES,
        max_failed_attempts: int = DEFAULT_MAX_FAILED_ATTEMPTS,
        lockout_seconds: int = DEFAULT_LOCKOUT_SECONDS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if pin_ttl_seconds <= 0:
            raise ValueError("pin_ttl_seconds must be positive")
        if pin_max_uses <= 0:
            raise ValueError("pin_max_uses must be positive")
        if max_failed_attempts <= 0:
            raise ValueError("max_failed_attempts must be positive")
        if lockout_seconds <= 0:
            raise ValueError("lockout_seconds must be positive")
        self._pin_ttl_seconds = pin_ttl_seconds
        self._pin_max_uses = pin_max_uses
        self._max_failed_attempts = max_failed_attempts
        self._lockout_seconds = lockout_seconds
        self._clock = clock
        self._active_pin: ActivePin | None = None
        self._source_attempts: dict[str, _SourceAttempts] = {}
        self._lock = asyncio.Lock()

    async def issue_pin(self) -> ActivePin:
        """Create a new six-digit PIN, replacing any previously active PIN."""
        async with self._lock:
            pin = f"{secrets.randbelow(1_000_000):06d}"
            expires_at = self._clock() + self._pin_ttl_seconds
            active = ActivePin(
                pin=pin,
                expires_at=expires_at,
                max_uses=self._pin_max_uses,
                uses_remaining=self._pin_max_uses,
            )
            self._active_pin = active
            return active

    async def has_active_pin(self) -> bool:
        """Return whether an unexpired PIN is currently available."""
        async with self._lock:
            return self._current_pin() is not None

    async def verify_and_consume_pin(
        self,
        pin: str,
        *,
        source: str = "default",
    ) -> bool:
        """Validate a PIN, consuming one of its uses on success.

        A PIN issued with `pin_max_uses` greater than one stays valid until its
        uses are exhausted, it expires, or a newer PIN replaces it. Failed
        attempts are tracked per requesting source so one client cannot lock
        out every other client. Raises PairingLockedOutError for that source
        after repeated failed guesses.
        """
        async with self._lock:
            attempts = self._attempts_for(source)
            self._raise_if_locked_out(attempts)
            active = self._current_pin()
            if active is None:
                return False
            if not secrets.compare_digest(active.pin, pin):
                attempts.last_attempt_at = self._clock()
                attempts.failed_attempts += 1
                if attempts.failed_attempts >= self._max_failed_attempts:
                    attempts.locked_until = self._clock() + self._lockout_seconds
                    attempts.failed_attempts = 0
                    raise PairingLockedOutError(self._lockout_seconds)
                return False
            remaining = active.uses_remaining - 1
            if remaining <= 0:
                self._active_pin = None
            else:
                self._active_pin = replace(active, uses_remaining=remaining)
            self._source_attempts.pop(source, None)
            return True

    def _attempts_for(self, source: str) -> _SourceAttempts:
        self._prune_source_attempts()
        attempts = self._source_attempts.get(source)
        if attempts is None:
            attempts = _SourceAttempts()
            self._source_attempts[source] = attempts
        return attempts

    def _prune_source_attempts(self) -> None:
        now = self._clock()
        stale = [
            source
            for source, attempts in self._source_attempts.items()
            if attempts.locked_until <= now
            and now - attempts.last_attempt_at > _SOURCE_STATE_RETENTION_SECONDS
        ]
        for source in stale:
            del self._source_attempts[source]

        if len(self._source_attempts) < DEFAULT_MAX_TRACKED_SOURCES:
            return
        unlocked = [
            source
            for source, attempts in self._source_attempts.items()
            if attempts.locked_until <= now
        ]
        if not unlocked:
            return
        oldest = min(
            unlocked,
            key=lambda source: self._source_attempts[source].last_attempt_at,
        )
        del self._source_attempts[oldest]

    def _raise_if_locked_out(self, attempts: _SourceAttempts) -> None:
        remaining = attempts.locked_until - self._clock()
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
