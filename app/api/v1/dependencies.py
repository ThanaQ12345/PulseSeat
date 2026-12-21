"""Shared API dependencies."""

from typing import cast

from fastapi import Request
from redis.asyncio import Redis

from app.core.config import settings
from app.core.database import SessionFactory
from app.services.booking import BookingService
from app.services.seat_lock import SeatLockService


def get_redis(request: Request) -> Redis:
    """Get the lifespan-managed Redis client."""
    return cast(Redis, request.app.state.redis)


def get_booking_service(request: Request) -> BookingService:
    """Build request-scoped services over shared database and Redis pools."""
    seat_locks = SeatLockService(
        get_redis(request),
        ttl_seconds=settings.seat_hold_ttl_seconds,
    )
    return BookingService(SessionFactory, seat_locks)


def get_seat_lock_service(request: Request) -> SeatLockService:
    """Build the seat-lock service over the shared Redis pool."""
    return SeatLockService(
        get_redis(request),
        ttl_seconds=settings.seat_hold_ttl_seconds,
    )
