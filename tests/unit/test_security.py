"""Tests for pairing PINs and client-token helpers."""

import pytest

from lumabadger_server.core.security import (
    PairingLockedOutError,
    PairingManager,
    generate_client_token,
    hash_client_token,
)


@pytest.mark.asyncio
async def test_issue_pin_returns_six_digits_and_expiry() -> None:
    manager = PairingManager(pin_ttl_seconds=60, clock=lambda: 1_000.0)

    active = await manager.issue_pin()

    assert len(active.pin) == 6
    assert active.pin.isdigit()
    assert active.expires_at == 1_060.0
    assert await manager.has_active_pin() is True


@pytest.mark.asyncio
async def test_no_pin_is_active_before_issuance() -> None:
    manager = PairingManager()

    assert await manager.has_active_pin() is False
    assert await manager.verify_and_consume_pin("123456") is False


@pytest.mark.asyncio
async def test_verify_and_consume_pin_is_single_use() -> None:
    manager = PairingManager()
    active = await manager.issue_pin()

    assert await manager.verify_and_consume_pin(active.pin) is True
    assert await manager.verify_and_consume_pin(active.pin) is False
    assert await manager.has_active_pin() is False


@pytest.mark.asyncio
async def test_pin_can_be_used_more_than_once_when_configured() -> None:
    manager = PairingManager(pin_max_uses=2)
    active = await manager.issue_pin()

    assert active.max_uses == 2
    assert active.uses_remaining == 2
    assert await manager.verify_and_consume_pin(active.pin) is True
    assert await manager.has_active_pin() is True
    assert await manager.verify_and_consume_pin(active.pin) is True
    assert await manager.has_active_pin() is False
    assert await manager.verify_and_consume_pin(active.pin) is False


def test_pin_max_uses_must_be_positive() -> None:
    with pytest.raises(ValueError):
        PairingManager(pin_max_uses=0)


@pytest.mark.asyncio
async def test_wrong_pin_does_not_consume_active_pin() -> None:
    manager = PairingManager()
    active = await manager.issue_pin()
    wrong_pin = f"{(int(active.pin) + 1) % 1_000_000:06d}"

    assert await manager.verify_and_consume_pin(wrong_pin) is False
    assert await manager.has_active_pin() is True
    assert await manager.verify_and_consume_pin(active.pin) is True


@pytest.mark.asyncio
async def test_expired_pin_cannot_be_consumed() -> None:
    now = [1_000.0]
    manager = PairingManager(pin_ttl_seconds=30, clock=lambda: now[0])
    active = await manager.issue_pin()

    now[0] = 1_030.0

    assert await manager.has_active_pin() is False
    assert await manager.verify_and_consume_pin(active.pin) is False


@pytest.mark.asyncio
async def test_lockout_is_scoped_to_the_failed_source() -> None:
    manager = PairingManager(
        max_failed_attempts=2,
        lockout_seconds=300,
        clock=lambda: 1_000.0,
    )
    active = await manager.issue_pin()
    wrong_pin = f"{(int(active.pin) + 1) % 1_000_000:06d}"

    assert await manager.verify_and_consume_pin(wrong_pin, source="attacker") is False
    with pytest.raises(PairingLockedOutError) as lockout:
        await manager.verify_and_consume_pin(wrong_pin, source="attacker")

    assert lockout.value.retry_after_seconds == 300
    assert await manager.verify_and_consume_pin(active.pin, source="other") is True


@pytest.mark.asyncio
async def test_issuing_pin_replaces_previous_pin() -> None:
    manager = PairingManager()
    first = await manager.issue_pin()
    second = await manager.issue_pin()

    assert first.pin != second.pin
    assert await manager.verify_and_consume_pin(first.pin) is False
    assert await manager.verify_and_consume_pin(second.pin) is True


def test_pin_ttl_must_be_positive() -> None:
    with pytest.raises(ValueError):
        PairingManager(pin_ttl_seconds=0)


def test_client_tokens_are_unique_and_hashed_with_sha256() -> None:
    first = generate_client_token()
    second = generate_client_token()

    assert first != second
    assert len(first) >= 32
    assert first not in hash_client_token(first)
    assert hash_client_token(first) == hash_client_token(first)
    assert len(hash_client_token(first)) == 64
    assert hash_client_token("abc") == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )
