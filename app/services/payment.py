"""Mock payment gateway and authenticated webhook handling."""

import asyncio
import hashlib
import hmac
import json
import time
from typing import Any

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import PaymentScenario
from app.services.booking import BookingService
from app.services.seat_lock import SeatLockService


def canonical_webhook_body(payload: dict[str, Any]) -> bytes:
    """Serialize a webhook payload deterministically for HMAC signing."""
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()


def sign_webhook(payload: dict[str, Any], secret: str) -> str:
    """Return a lowercase hexadecimal HMAC-SHA256 signature."""
    return hmac.new(
        secret.encode(),
        canonical_webhook_body(payload),
        hashlib.sha256,
    ).hexdigest()


def verify_webhook_signature(
    payload: dict[str, Any],
    signature: str,
    secret: str,
) -> bool:
    """Compare webhook signatures in constant time."""
    expected = sign_webhook(payload, secret)
    candidate = signature.removeprefix("sha256=")
    return hmac.compare_digest(expected, candidate)


async def handle_payment_webhook(
    *,
    payload: dict[str, Any],
    signature: str,
    secret: str,
    session_factory: async_sessionmaker[AsyncSession],
    seat_locks: SeatLockService,
) -> dict[str, Any]:
    """Authenticate and apply a webhook event."""
    if not verify_webhook_signature(payload, signature, secret):
        raise ValueError("Invalid webhook signature")
    return await BookingService(session_factory, seat_locks).process_webhook(payload)


async def dispatch_mock_payment(
    *,
    payload: dict[str, Any],
    scenario: PaymentScenario,
    delay_seconds: float,
    secret: str,
    session_factory: async_sessionmaker[AsyncSession],
    redis: Redis,
    hold_ttl_seconds: int,
) -> None:
    """Deliver a deterministic mock payment result through webhook verification."""
    if scenario == "late_after_expiry":
        delay_seconds = max(
            delay_seconds,
            float(payload["hold_expires_at"]) - time.time() + 0.1,
        )
    await asyncio.sleep(max(0.0, delay_seconds))

    event = dict(payload)
    event["outcome"] = "fail" if scenario == "fail" else "success"
    signature = sign_webhook(event, secret)
    seat_locks = SeatLockService(redis, ttl_seconds=hold_ttl_seconds)
    await handle_payment_webhook(
        payload=event,
        signature=signature,
        secret=secret,
        session_factory=session_factory,
        seat_locks=seat_locks,
    )
    if scenario == "duplicate_webhook":
        await handle_payment_webhook(
            payload=event,
            signature=signature,
            secret=secret,
            session_factory=session_factory,
            seat_locks=seat_locks,
        )
