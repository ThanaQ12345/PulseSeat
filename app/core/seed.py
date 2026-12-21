"""Idempotent demo theatre and show seeding."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Screen, Show, Theatre

THEATRE_NAME = "PulseSeat Demo Theatre"
SCREEN_NAME = "Main Screen"


def build_seat_layout(rows: int = 10, columns: int = 15) -> list[list[dict[str, Any]]]:
    """Build labeled seats with front VIP, middle recliner, and rear standard tiers."""
    layout: list[list[dict[str, Any]]] = []
    for row_index in range(rows):
        if row_index < 2:
            tier = "VIP"
        elif row_index < 5:
            tier = "RECLINER"
        else:
            tier = "STANDARD"
        row_label = chr(ord("A") + row_index)
        layout.append(
            [
                {"label": f"{row_label}{seat_index + 1:02d}", "tier": tier}
                for seat_index in range(columns)
            ]
        )
    return layout


async def seed_database(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Create the demo theatre, screen, and two active shows once."""
    async with session_factory.begin() as session:
        await session.execute(text("SELECT pg_advisory_xact_lock(794215603)"))
        theatre = await session.scalar(
            select(Theatre).where(Theatre.name == THEATRE_NAME)
        )
        if theatre is None:
            theatre = Theatre(name=THEATRE_NAME, address="Demo address")
            session.add(theatre)
            await session.flush()

        screen = await session.scalar(
            select(Screen).where(
                Screen.theatre_id == theatre.id,
                Screen.name == SCREEN_NAME,
            )
        )
        if screen is None:
            screen = Screen(
                theatre_id=theatre.id,
                name=SCREEN_NAME,
                seat_rows=10,
                seat_columns=15,
                seat_layout=build_seat_layout(),
            )
            session.add(screen)
            await session.flush()

        now = datetime.now(UTC)
        demo_shows: Sequence[tuple[str, str, int]] = (
            ("demo-movie-1", "The Last Horizon", 6),
            ("demo-movie-2", "Midnight at Orion", 9),
        )
        for seed_key, title, start_offset_hours in demo_shows:
            existing_show = await session.scalar(
                select(Show).where(Show.seed_key == seed_key)
            )
            if existing_show is None:
                starts_at = now + timedelta(hours=start_offset_hours)
                session.add(
                    Show(
                        screen_id=screen.id,
                        title=title,
                        starts_at=starts_at,
                        ends_at=starts_at + timedelta(hours=2),
                        is_active=True,
                        seed_key=seed_key,
                    )
                )
