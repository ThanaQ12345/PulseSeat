"""PostgreSQL and Redis integration tests for booking race guarantees."""

import asyncio
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from redis.asyncio import Redis
from sqlalchemy import delete, func, select

from app.core.config import settings
from app.core.database import SessionFactory, engine, initialize_database
from app.main import app
from app.models import (
    Booking,
    BookingSeat,
    BookingState,
    IdempotencyRecord,
    ProcessedWebhook,
    Screen,
    Show,
)
from app.services.booking import BookingService
from app.services.payment import sign_webhook
from app.services.seat_lock import SeatLockService

pytestmark = pytest.mark.skipif(
    os.getenv("PULSESEAT_INTEGRATION") != "1",
    reason="Set PULSESEAT_INTEGRATION=1 to run PostgreSQL/Redis integration tests",
)


@dataclass
class IntegrationEnvironment:
    """Isolated show, Redis client, HTTP client, and cleanup IDs per test."""

    client: httpx.AsyncClient
    redis: Redis
    show_id: UUID
    webhook_ids: list[str] = field(default_factory=list)


@pytest_asyncio.fixture
async def integration_environment() -> AsyncIterator[IntegrationEnvironment]:
    """Create isolated integration resources against configured services."""
    await initialize_database()

    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    await redis.ping()
    async with SessionFactory() as session:
        screen_id = await session.scalar(select(Screen.id).limit(1))
    if screen_id is None:
        await redis.aclose()
        await engine.dispose()
        await engine.dispose()
        pytest.fail("The idempotent seeder did not create a screen")

    show_id = uuid4()
    starts_at = datetime.now(UTC) + timedelta(days=1)
    async with SessionFactory.begin() as session:
        session.add(
            Show(
                id=show_id,
                screen_id=screen_id,
                title=f"Integration show {show_id}",
                starts_at=starts_at,
                ends_at=starts_at + timedelta(hours=2),
                is_active=True,
            )
        )

    app.state.redis = redis
    app.state.payment_delay_seconds = 0.0
    app.state.payment_scenario = "success"
    environment = IntegrationEnvironment(
        client=httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ),
        redis=redis,
        show_id=show_id,
    )
    try:
        yield environment
    finally:
        await environment.client.aclose()
        matching_keys = [
            key
            async for key in redis.scan_iter(match=f"{{{show_id}}}:*")
        ]
        if matching_keys:
            await redis.delete(*matching_keys)
        async with SessionFactory.begin() as session:
            await session.execute(
                delete(BookingSeat).where(BookingSeat.show_id == show_id)
            )
            await session.execute(delete(Booking).where(Booking.show_id == show_id))
            await session.execute(delete(Show).where(Show.id == show_id))
            await session.execute(
                delete(IdempotencyRecord).where(
                    IdempotencyRecord.idempotency_key.like(f"{show_id}:%")
                )
            )
            if environment.webhook_ids:
                await session.execute(
                    delete(ProcessedWebhook).where(
                        ProcessedWebhook.event_id.in_(environment.webhook_ids)
                    )
                )
        await redis.aclose()
        await engine.dispose()


async def _create_hold(
    environment: IntegrationEnvironment,
    *,
    user_id: str,
    seat_labels: list[str],
) -> httpx.Response:
    return await environment.client.post(
        f"/api/v1/shows/{environment.show_id}/holds",
        json={"user_id": user_id, "seat_labels": seat_labels},
    )


@pytest.mark.asyncio
async def test_one_of_one_hundred_simultaneous_holds_wins(
    integration_environment: IntegrationEnvironment,
) -> None:
    environment = integration_environment
    responses = await asyncio.gather(
        *(
            _create_hold(
                environment,
                user_id=f"racer_{index}",
                seat_labels=["E07", "E08"],
            )
            for index in range(100)
        )
    )

    statuses = [response.status_code for response in responses]
    assert statuses.count(201) == 1
    assert statuses.count(409) == 99


@pytest.mark.asyncio
async def test_concurrent_idempotency_retries_create_one_booking(
    integration_environment: IntegrationEnvironment,
) -> None:
    environment = integration_environment
    hold_response = await _create_hold(
        environment,
        user_id="idempotent_customer",
        seat_labels=["F05", "F06"],
    )
    assert hold_response.status_code == 201
    hold = hold_response.json()
    request = {
        "show_id": str(environment.show_id),
        "user_id": "idempotent_customer",
        "hold_token": hold["hold_token"],
        "scenario": "success",
    }
    headers = {"Idempotency-Key": f"{environment.show_id}:checkout"}

    responses = await asyncio.gather(
        *(
            environment.client.post(
                "/api/v1/payments/checkout",
                json=request,
                headers=headers,
            )
            for _ in range(2)
        )
    )

    assert [response.status_code for response in responses] == [202, 202]
    assert responses[0].json() == responses[1].json()
    event_id = responses[0].json()["payment_event_id"]
    environment.webhook_ids.append(event_id)
    async with SessionFactory() as session:
        booking_count = await session.scalar(
            select(func.count()).select_from(Booking).where(
                Booking.show_id == environment.show_id
            )
        )
        record_count = await session.scalar(
            select(func.count()).select_from(IdempotencyRecord).where(
                IdempotencyRecord.idempotency_key == headers["Idempotency-Key"]
            )
        )
        seat_count = await session.scalar(
            select(func.count())
            .select_from(BookingSeat)
            .where(BookingSeat.show_id == environment.show_id)
        )
        webhook_count = await session.scalar(
            select(func.count())
            .select_from(ProcessedWebhook)
            .where(ProcessedWebhook.event_id == event_id)
        )
    assert booking_count == 1
    assert record_count == 1
    assert webhook_count == 1
    assert seat_count == 2


@pytest.mark.asyncio
async def test_duplicate_webhook_event_is_processed_once(
    integration_environment: IntegrationEnvironment,
) -> None:
    environment = integration_environment
    hold_response = await _create_hold(
        environment,
        user_id="webhook_customer",
        seat_labels=["G03", "G04"],
    )
    assert hold_response.status_code == 201
    hold = hold_response.json()
    booking_service = BookingService(
        SessionFactory,
        SeatLockService(environment.redis),
    )
    _, payload = await booking_service.checkout(
        show_id=environment.show_id,
        user_id="webhook_customer",
        hold_token=hold["hold_token"],
        idempotency_key=f"{environment.show_id}:duplicate",
        scenario="success",
    )
    assert payload is not None
    payload["event_id"] = f"{environment.show_id}:duplicate-event"
    environment.webhook_ids.append(payload["event_id"])
    signature = sign_webhook(payload, settings.payment_webhook_secret)

    responses = await asyncio.gather(
        *(
            environment.client.post(
                "/api/v1/webhooks/payment",
                json=payload,
                headers={"X-Webhook-Signature": signature},
            )
            for _ in range(2)
        )
    )

    assert [response.status_code for response in responses] == [200, 200]
    results = [
        response.json().get("status", response.json().get("state"))
        for response in responses
    ]
    assert sorted(results) == ["CONFIRMED", "duplicate"]
    async with SessionFactory() as session:
        booking = await session.scalar(
            select(Booking).where(Booking.id == UUID(payload["booking_id"]))
        )
        seat_count = await session.scalar(
            select(func.count())
            .select_from(BookingSeat)
            .where(BookingSeat.booking_id == UUID(payload["booking_id"]))
        )
        webhook_count = await session.scalar(
            select(func.count())
            .select_from(ProcessedWebhook)
            .where(ProcessedWebhook.event_id == payload["event_id"])
        )
    assert booking is not None
    assert booking.state == BookingState.CONFIRMED
    assert seat_count == 2
    assert webhook_count == 1


@pytest.mark.asyncio
async def test_late_payment_refunds_without_releasing_another_users_hold(
    integration_environment: IntegrationEnvironment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    environment = integration_environment
    monkeypatch.setattr(settings, "seat_hold_ttl_seconds", 1)
    first_hold_response = await _create_hold(
        environment,
        user_id="first_customer",
        seat_labels=["E07", "E08"],
    )
    assert first_hold_response.status_code == 201
    first_hold = first_hold_response.json()
    booking_service = BookingService(
        SessionFactory,
        SeatLockService(environment.redis, ttl_seconds=1),
    )
    _, payload = await booking_service.checkout(
        show_id=environment.show_id,
        user_id="first_customer",
        hold_token=first_hold["hold_token"],
        idempotency_key=f"{environment.show_id}:late",
        scenario="late_after_expiry",
    )
    assert payload is not None
    payload["event_id"] = f"{environment.show_id}:late-event"
    environment.webhook_ids.append(payload["event_id"])

    await asyncio.sleep(1.1)
    second_hold_response = await _create_hold(
        environment,
        user_id="second_customer",
        seat_labels=["E07", "E08"],
    )
    assert second_hold_response.status_code == 201
    second_hold = second_hold_response.json()

    signature = sign_webhook(payload, settings.payment_webhook_secret)
    webhook_response = await environment.client.post(
        "/api/v1/webhooks/payment",
        json=payload,
        headers={"X-Webhook-Signature": signature},
    )

    assert webhook_response.status_code == 200
    assert webhook_response.json()["state"] == BookingState.REFUND_INITIATED.value
    async with SessionFactory() as session:
        booking = await session.scalar(
            select(Booking).where(Booking.id == UUID(payload["booking_id"]))
        )
    assert booking is not None
    assert booking.state == BookingState.REFUND_INITIATED
    retained_hold = await SeatLockService(
        environment.redis,
        ttl_seconds=1,
    ).get_hold(
        show_id=environment.show_id,
        user_id="second_customer",
        hold_token=second_hold["hold_token"],
    )
    assert retained_hold is not None
