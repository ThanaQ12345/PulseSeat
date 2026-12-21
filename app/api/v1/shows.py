"""Show seat availability and seat-hold endpoints."""

from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.v1.dependencies import get_seat_lock_service
from app.api.v1.schemas import HoldRequest, HoldResponse
from app.core.database import get_session
from app.models import BookingSeat, Show
from app.services.pricing import PricingEngine
from app.services.seat_lock import SeatLockService, SeatUnavailableError

router = APIRouter(tags=["shows"])


@router.get("/shows")
async def active_shows(session: AsyncSession = Depends(get_session)) -> list[dict[str, Any]]:
    """List active shows for the demo UI and client discovery."""
    shows = (
        await session.scalars(
            select(Show).where(Show.is_active.is_(True)).order_by(Show.starts_at)
        )
    ).all()
    return [
        {
            "id": str(show.id),
            "title": show.title,
            "starts_at": show.starts_at.isoformat(),
        }
        for show in shows
    ]


async def _show_or_404(session: AsyncSession, show_id: UUID) -> Show:
    show = await session.scalar(
        select(Show)
        .options(selectinload(Show.screen))
        .where(Show.id == show_id)
    )
    if show is None or not show.is_active:
        raise HTTPException(status_code=404, detail="Active show not found")
    return show


def _seat_rows(show: Show) -> list[dict[str, str]]:
    return [
        {"label": str(seat["label"]), "tier": str(seat["tier"])}
        for row in show.screen.seat_layout
        for seat in row
    ]


async def _occupancy(session: AsyncSession, show: Show) -> tuple[set[str], Decimal]:
    sold = set(
        (
            await session.scalars(
                select(BookingSeat.seat_label).where(BookingSeat.show_id == show.id)
            )
        ).all()
    )
    capacity = max(1, show.screen.seat_rows * show.screen.seat_columns)
    return sold, Decimal(len(sold)) / Decimal(capacity)


@router.get("/shows/{show_id}/seats")
async def show_seats(
    show_id: UUID,
    session: AsyncSession = Depends(get_session),
    seat_locks: SeatLockService = Depends(get_seat_lock_service),
) -> dict[str, Any]:
    """Return sold/held/free seats and current prices for an active show."""
    show = await _show_or_404(session, show_id)
    sold, occupancy = await _occupancy(session, show)
    seats = _seat_rows(show)
    held = await seat_locks.locked_seats(
        show_id,
        [seat["label"] for seat in seats],
    )
    pricing = PricingEngine()
    output: list[dict[str, Any]] = []
    for seat in seats:
        price = pricing.price_seat(seat["tier"], occupancy)
        state = (
            "sold"
            if seat["label"] in sold
            else "held"
            if seat["label"] in held
            else "available"
        )
        output.append(
            {
                **seat,
                "status": state,
                "price_cents": price.price_cents,
                "surge_applied": price.surge_applied,
            }
        )
    return {
        "show_id": str(show.id),
        "title": show.title,
        "occupancy": float(occupancy),
        "seats": output,
    }


@router.post("/shows/{show_id}/holds", response_model=HoldResponse, status_code=201)
async def hold_show_seats(
    show_id: UUID,
    body: HoldRequest,
    session: AsyncSession = Depends(get_session),
    seat_locks: SeatLockService = Depends(get_seat_lock_service),
) -> HoldResponse:
    """Atomically hold requested seats and snapshot their current prices."""
    show = await _show_or_404(session, show_id)
    sold, occupancy = await _occupancy(session, show)
    seat_map = {seat["label"]: seat for seat in _seat_rows(show)}
    unknown = set(body.seat_labels) - seat_map.keys()
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown seat labels: {', '.join(sorted(unknown))}",
        )
    already_sold = set(body.seat_labels) & sold
    if already_sold:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Seats are already sold: {', '.join(sorted(already_sold))}",
        )

    pricing = PricingEngine()
    snapshots = pricing.snapshot(
        [seat_map[label] for label in body.seat_labels],
        occupancy,
    )
    try:
        hold = await seat_locks.hold_seats(
            show_id=show.id,
            user_id=body.user_id,
            seat_snapshots=snapshots,
        )
    except SeatUnavailableError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Seat is already held: {error}",
        ) from error

    return HoldResponse(
        show_id=show.id,
        user_id=body.user_id,
        hold_token=hold["hold_token"],
        expires_at=hold["expires_at"],
        seat_snapshots=snapshots,
        total_price_cents=sum(
            int(seat["price_cents"]) for seat in snapshots.values()
        ),
    )
