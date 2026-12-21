"""API liveness checks."""

from decimal import Decimal

from fastapi.testclient import TestClient
from pytest import MonkeyPatch
from sqlalchemy import UniqueConstraint

from app import main
from app.api.websockets import router as websocket_router
from app.core.config import Settings, normalize_database_url
from app.core.database import database_engine_options
from app.core.seed import build_seat_layout
from app.main import app
from app.models import BookingSeat, BookingState, IdempotencyRecord, ProcessedWebhook
from app.services.payment import sign_webhook, verify_webhook_signature
from app.services.pricing import PricingEngine


def test_normalize_postgres_urls_for_asyncpg() -> None:
    assert (
        normalize_database_url("postgres://user:pass@db.example/app")
        == "postgresql+asyncpg://user:pass@db.example/app"
    )
    assert (
        normalize_database_url("postgresql://user:pass@db.example/app")
        == "postgresql+asyncpg://user:pass@db.example/app"
    )
    assert (
        normalize_database_url("postgresql+asyncpg://user:pass@db.example/app")
        == "postgresql+asyncpg://user:pass@db.example/app"
    )


def test_settings_normalize_database_url_from_environment() -> None:
    configured = Settings(database_url="postgres://user:pass@db.example/app")

    assert configured.database_url == "postgresql+asyncpg://user:pass@db.example/app"


def test_neon_database_url_uses_asyncpg_with_ssl() -> None:
    url, options = database_engine_options(
        "postgresql://user:pass@ep.example.neon.tech/app",
    )

    assert url.drivername == "postgresql+asyncpg"
    assert options == {"connect_args": {"ssl": "require"}}


def test_sslmode_is_consumed_as_asyncpg_connect_option() -> None:
    url, options = database_engine_options(
        "postgresql://user:pass@db.example/app?sslmode=require",
    )

    assert "sslmode" not in url.query
    assert options == {"connect_args": {"ssl": "require"}}


def test_sslmode_verification_is_preserved() -> None:
    _, options = database_engine_options(
        "postgresql://user:pass@db.example/app?sslmode=verify-full",
    )

    assert options == {"connect_args": {"ssl": "verify-full"}}


def test_booking_schema_and_webhook_deduplication_constraints() -> None:
    seat_constraint = next(
        constraint
        for constraint in BookingSeat.__table_args__
        if isinstance(constraint, UniqueConstraint)
    )
    assert seat_constraint.name == "uq_booking_seats_show_seat"
    assert [column.name for column in seat_constraint.columns] == ["show_id", "seat_label"]
    assert set(BookingState) == {
        BookingState.PENDING,
        BookingState.CONFIRMED,
        BookingState.FAILED,
        BookingState.EXPIRED,
        BookingState.REFUND_INITIATED,
    }
    assert IdempotencyRecord.idempotency_key.property.columns[0].primary_key
    assert ProcessedWebhook.event_id.property.columns[0].primary_key


def test_seed_seat_grid_has_expected_dimensions_and_tiers() -> None:
    grid = build_seat_layout()

    assert len(grid) == 10
    assert all(len(row) == 15 for row in grid)
    assert {seat["tier"] for row in grid for seat in row} == {
        "VIP",
        "RECLINER",
        "STANDARD",
    }


def test_pricing_applies_surge_only_above_eighty_percent() -> None:
    engine = PricingEngine()
    at_threshold = engine.price_seat("STANDARD", Decimal("0.80"))
    above_threshold = engine.price_seat("VIP", Decimal("0.81"))

    assert at_threshold.price_cents == 2500
    assert at_threshold.surge_applied is False
    assert above_threshold.price_cents == 5750
    assert above_threshold.surge_applied is True


def test_webhook_signatures_are_payload_bound_and_constant_format() -> None:
    payload = {"event_id": "event-1", "outcome": "success"}
    signature = sign_webhook(payload, "test-secret")

    assert verify_webhook_signature(payload, signature, "test-secret")
    assert not verify_webhook_signature(
        {**payload, "outcome": "fail"},
        signature,
        "test-secret",
    )


def test_api_routes_are_registered() -> None:
    paths = set(app.openapi()["paths"])

    assert {
        "/api/v1/shows/{show_id}/seats",
        "/api/v1/shows/{show_id}/holds",
        "/api/v1/payments/checkout",
        "/api/v1/webhooks/payment",
        "/api/v1/admin/chaos",
        "/api/v1/shows",
    } <= paths
    assert any(
        getattr(route, "path", None) == "/ws/shows/{show_id}"
        and type(route).__name__ == "APIWebSocketRoute"
        for route in websocket_router.routes
    )


def test_health_endpoint(monkeypatch: MonkeyPatch) -> None:
    async def skip_database_setup() -> None:
        return None

    monkeypatch.setattr(main, "initialize_database", skip_database_setup)
    with TestClient(app) as client:
        response = client.get("/health")
        page = client.get("/")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert page.status_code == 200
    assert "PulseSeat" in page.text
