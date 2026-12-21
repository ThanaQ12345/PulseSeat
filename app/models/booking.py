"""Booking, reserved-seat, and idempotency models."""

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class BookingState(StrEnum):
    """Supported payment and reservation states."""

    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"
    REFUND_INITIATED = "REFUND_INITIATED"


class Booking(Base):
    """A customer booking for one show."""

    __tablename__ = "bookings"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    show_id: Mapped[UUID] = mapped_column(
        ForeignKey("shows.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    customer_id: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    state: Mapped[BookingState] = mapped_column(
        Enum(
            BookingState,
            name="booking_state",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum_type: [item.value for item in enum_type],
        ),
        default=BookingState.PENDING,
        nullable=False,
    )
    price_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    total_price_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    seats: Mapped[list["BookingSeat"]] = relationship(
        back_populates="booking",
        cascade="all, delete-orphan",
    )


class BookingSeat(Base):
    """A seat held by a booking for a particular show."""

    __tablename__ = "booking_seats"
    __table_args__: tuple[UniqueConstraint, ...] = (
        UniqueConstraint("show_id", "seat_label", name="uq_booking_seats_show_seat"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    booking_id: Mapped[UUID] = mapped_column(
        ForeignKey("bookings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    show_id: Mapped[UUID] = mapped_column(
        ForeignKey("shows.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    seat_label: Mapped[str] = mapped_column(String(8), nullable=False)
    tier: Mapped[str] = mapped_column(String(20), nullable=False)

    booking: Mapped[Booking] = relationship(back_populates="seats")


class IdempotencyRecord(Base):
    """Stored response for a request idempotency key."""

    __tablename__ = "idempotency_records"

    idempotency_key: Mapped[str] = mapped_column(String(160), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response_status: Mapped[int] = mapped_column(Integer, nullable=False)
    response_body: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class ProcessedWebhook(Base):
    """Payment webhook event IDs already processed by the service."""

    __tablename__ = "processed_webhooks"

    event_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
