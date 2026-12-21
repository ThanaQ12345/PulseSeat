"""Validated API request and response models."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.core.config import PaymentScenario


class HoldRequest(BaseModel):
    """Seat hold input."""

    user_id: str = Field(min_length=1, max_length=160)
    seat_labels: list[str] = Field(min_length=1, max_length=150)

    @field_validator("seat_labels")
    @classmethod
    def unique_seats(cls, labels: list[str]) -> list[str]:
        if len(set(labels)) != len(labels):
            raise ValueError("Seat labels must be unique")
        return labels


class CheckoutRequest(BaseModel):
    """Payment checkout input."""

    show_id: UUID
    user_id: str = Field(min_length=1, max_length=160)
    hold_token: str = Field(min_length=1, max_length=200)
    scenario: PaymentScenario | None = None


class PaymentWebhook(BaseModel):
    """Authenticated payment gateway event body."""

    event_id: str = Field(min_length=1, max_length=200)
    booking_id: UUID
    show_id: UUID
    user_id: str = Field(min_length=1, max_length=160)
    hold_token: str = Field(min_length=1, max_length=200)
    outcome: Literal["success", "fail"]
    hold_expires_at: float
    seat_snapshots: dict[str, dict[str, int | str | bool]]


class ChaosRequest(BaseModel):
    """Admin-only controls for mock payment delivery."""

    scenario: PaymentScenario
    delay_seconds: float = Field(ge=0, le=300)


class HoldResponse(BaseModel):
    """Successful seat hold and frozen price quote."""

    show_id: UUID
    user_id: str
    hold_token: str
    expires_at: float
    seat_snapshots: dict[str, dict[str, int | str | bool]]
    total_price_cents: int
    currency: str = "USD"
