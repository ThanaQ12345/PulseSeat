"""Checkout and signed payment webhook endpoints."""

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request
from redis.asyncio import Redis

from app.api.v1.dependencies import get_booking_service, get_redis, get_seat_lock_service
from app.api.v1.schemas import CheckoutRequest, PaymentWebhook
from app.core.config import PaymentScenario, settings
from app.core.database import SessionFactory
from app.services.booking import (
    BookingNotFoundError,
    BookingService,
    HoldExpiredError,
    IdempotencyConflictError,
    WebhookPayloadMismatchError,
)
from app.services.payment import (
    dispatch_mock_payment,
    handle_payment_webhook,
    verify_webhook_signature,
)
from app.services.seat_lock import SeatLockService

router = APIRouter(tags=["payments"])


@router.post("/payments/checkout", status_code=202)
async def checkout(
    body: CheckoutRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=1, max_length=160),
    booking_service: BookingService = Depends(get_booking_service),
    redis: Redis = Depends(get_redis),
) -> dict[str, Any]:
    """Create an idempotent pending booking and schedule a mock payment webhook."""
    scenario: PaymentScenario = body.scenario or getattr(
        request.app.state, "payment_scenario", settings.payment_scenario
    )
    try:
        response_body, webhook_payload = await booking_service.checkout(
            show_id=body.show_id,
            user_id=body.user_id,
            hold_token=body.hold_token,
            idempotency_key=idempotency_key,
            scenario=scenario,
        )
    except HoldExpiredError as error:
        raise HTTPException(status_code=410, detail=str(error)) from error
    except IdempotencyConflictError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error

    if webhook_payload is not None:
        delay_seconds = float(
            getattr(
                request.app.state,
                "payment_delay_seconds",
                settings.payment_webhook_delay_seconds,
            )
        )
        background_tasks.add_task(
            dispatch_mock_payment,
            payload=webhook_payload,
            scenario=scenario,
            delay_seconds=delay_seconds,
            secret=settings.payment_webhook_secret,
            session_factory=SessionFactory,
            redis=redis,
            hold_ttl_seconds=settings.seat_hold_ttl_seconds,
        )
    return response_body


@router.post("/webhooks/payment")
async def payment_webhook(
    body: PaymentWebhook,
    signature: str = Header(alias="X-Webhook-Signature"),
    seat_locks: SeatLockService = Depends(get_seat_lock_service),
) -> dict[str, Any]:
    """Validate HMAC, deduplicate the event, and atomically finalize its booking."""
    payload = body.model_dump(mode="json")
    if not verify_webhook_signature(payload, signature, settings.payment_webhook_secret):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")
    try:
        return await handle_payment_webhook(
            payload=payload,
            signature=signature,
            secret=settings.payment_webhook_secret,
            session_factory=SessionFactory,
            seat_locks=seat_locks,
        )
    except BookingNotFoundError as error:
        raise HTTPException(status_code=404, detail="Booking not found") from error
    except WebhookPayloadMismatchError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
