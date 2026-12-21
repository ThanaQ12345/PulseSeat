"""Booking checkout and payment webhook persistence."""

import hashlib
import json
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import PaymentScenario
from app.models import (
    Booking,
    BookingSeat,
    BookingState,
    IdempotencyRecord,
    ProcessedWebhook,
)
from app.services.seat_lock import SeatLockService


class HoldExpiredError(Exception):
    """Raised when checkout references a hold that no longer exists."""


class IdempotencyConflictError(Exception):
    """Raised when an idempotency key is reused for different checkout input."""


class BookingNotFoundError(Exception):
    """Raised when a webhook references a nonexistent booking."""


class WebhookPayloadMismatchError(Exception):
    """Raised when a signed event does not match the stored pending booking."""


class BookingService:
    """Create pending bookings and atomically finalize webhook outcomes."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        seat_locks: SeatLockService,
    ) -> None:
        self._session_factory = session_factory
        self._seat_locks = seat_locks

    @staticmethod
    def _request_hash(
        show_id: UUID,
        user_id: str,
        hold_token: str,
        scenario: PaymentScenario,
    ) -> str:
        request = json.dumps(
            {
                "show_id": str(show_id),
                "user_id": user_id,
                "hold_token": hold_token,
                "scenario": scenario,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(request.encode()).hexdigest()

    async def checkout(
        self,
        *,
        show_id: UUID,
        user_id: str,
        hold_token: str,
        idempotency_key: str,
        scenario: PaymentScenario,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """Create or replay a pending booking and its signed webhook payload."""
        request_hash = self._request_hash(show_id, user_id, hold_token, scenario)
        async with self._session_factory() as session:
            async with session.begin():
                existing_record = await session.get(IdempotencyRecord, idempotency_key)
                if existing_record is not None:
                    if existing_record.request_hash != request_hash:
                        raise IdempotencyConflictError(
                            "Idempotency-Key was already used for another request"
                        )
                    return existing_record.response_body, None

                hold = await self._seat_locks.get_hold(
                    show_id=show_id,
                    user_id=user_id,
                    hold_token=hold_token,
                )
                if hold is None:
                    raise HoldExpiredError("Seat hold is missing or expired")

                booking_id = uuid4()
                event_id = str(uuid4())
                seat_snapshots = hold["seat_snapshots"]
                total_price_cents = sum(
                    int(seat["price_cents"]) for seat in seat_snapshots.values()
                )
                response_body: dict[str, Any] = {
                    "booking_id": str(booking_id),
                    "state": BookingState.PENDING.value,
                    "total_price_cents": total_price_cents,
                    "currency": "USD",
                    "payment_event_id": event_id,
                }
                insert_result = await session.execute(
                    pg_insert(IdempotencyRecord)
                    .values(
                        idempotency_key=idempotency_key,
                        request_hash=request_hash,
                        response_status=202,
                        response_body=response_body,
                    )
                    .on_conflict_do_nothing(
                        index_elements=[IdempotencyRecord.idempotency_key]
                    )
                    .returning(IdempotencyRecord.idempotency_key)
                )
                if insert_result.scalar_one_or_none() is None:
                    concurrent_record = await session.get(
                        IdempotencyRecord,
                        idempotency_key,
                    )
                    if concurrent_record is None:
                        raise RuntimeError("Idempotency record disappeared after conflict")
                    if concurrent_record.request_hash != request_hash:
                        raise IdempotencyConflictError(
                            "Idempotency-Key was already used for another request"
                        )
                    return concurrent_record.response_body, None

                booking = Booking(
                    id=booking_id,
                    show_id=show_id,
                    customer_id=user_id,
                    state=BookingState.PENDING,
                    price_snapshot=seat_snapshots,
                    total_price_cents=total_price_cents,
                )
                session.add(booking)

                webhook_payload = {
                    "event_id": event_id,
                    "booking_id": str(booking_id),
                    "show_id": str(show_id),
                    "user_id": user_id,
                    "hold_token": hold_token,
                    "outcome": "success",
                    "hold_expires_at": float(hold["expires_at"]),
                    "seat_snapshots": seat_snapshots,
                }
                return response_body, webhook_payload

    async def process_webhook(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Deduplicate an event and commit its booking transition and seats atomically."""
        event_id = str(payload["event_id"])
        booking_id = UUID(str(payload["booking_id"]))
        show_id = UUID(str(payload["show_id"]))
        user_id = str(payload["user_id"])
        hold_token = str(payload["hold_token"])
        outcome = str(payload["outcome"])

        try:
            async with self._session_factory() as session:
                async with session.begin():
                    inserted = await session.execute(
                        pg_insert(ProcessedWebhook)
                        .values(event_id=event_id)
                        .on_conflict_do_nothing(
                            index_elements=[ProcessedWebhook.event_id]
                        )
                        .returning(ProcessedWebhook.event_id)
                    )
                    if inserted.scalar_one_or_none() is None:
                        return {"event_id": event_id, "status": "duplicate"}

                    booking = await session.scalar(
                        select(Booking)
                        .where(Booking.id == booking_id)
                        .with_for_update()
                    )
                    if booking is None:
                        raise BookingNotFoundError(str(booking_id))
                    if booking.state != BookingState.PENDING:
                        return {
                            "event_id": event_id,
                            "booking_id": str(booking_id),
                            "state": booking.state.value,
                        }
                    if (
                        str(booking.show_id) != str(show_id)
                        or booking.customer_id != user_id
                        or booking.price_snapshot != payload["seat_snapshots"]
                    ):
                        raise WebhookPayloadMismatchError(
                            "Webhook does not match the pending booking"
                        )

                    hold = await self._seat_locks.get_hold(
                        show_id=show_id,
                        user_id=user_id,
                        hold_token=hold_token,
                    )
                    if outcome != "success":
                        booking.state = (
                            BookingState.EXPIRED
                            if hold is None
                            else BookingState.FAILED
                        )
                    elif hold is None:
                        booking.state = BookingState.REFUND_INITIATED
                    else:
                        for label, snapshot in payload["seat_snapshots"].items():
                            session.add(
                                BookingSeat(
                                    booking_id=booking_id,
                                    show_id=show_id,
                                    seat_label=label,
                                    tier=str(snapshot["tier"]),
                                )
                            )
                        booking.state = BookingState.CONFIRMED
                        await session.flush()
                    state = booking.state.value
        except IntegrityError:
            await self._mark_refund_and_deduplicate(event_id, booking_id)
            state = BookingState.REFUND_INITIATED.value

        await self._seat_locks.release_seats(
            show_id=show_id,
            user_id=user_id,
            hold_token=hold_token,
            seat_labels=list(payload["seat_snapshots"]),
            event_type=(
                "SEAT_BOOKED"
                if state == BookingState.CONFIRMED.value
                else "SEAT_RELEASED"
            ),
            booking_id=str(booking_id),
            booking_state=state,
        )
        return {
            "event_id": event_id,
            "booking_id": str(booking_id),
            "state": state,
        }

    async def _mark_refund_and_deduplicate(
        self,
        event_id: str,
        booking_id: UUID,
    ) -> None:
        """Persist a refund transition after a seat constraint rolls back confirmation."""
        async with self._session_factory() as session:
            async with session.begin():
                await session.execute(
                    pg_insert(ProcessedWebhook)
                    .values(event_id=event_id)
                    .on_conflict_do_nothing(
                        index_elements=[ProcessedWebhook.event_id]
                    )
                )
                booking = await session.scalar(
                    select(Booking)
                    .where(Booking.id == booking_id)
                    .with_for_update()
                )
                if booking is not None:
                    booking.state = BookingState.REFUND_INITIATED
