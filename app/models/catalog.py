"""Theatre, screen, and show catalog models."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class Theatre(Base):
    """A theatre location containing one or more screens."""

    __tablename__ = "theatres"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    address: Mapped[str] = mapped_column(String(300), default="", nullable=False)

    screens: Mapped[list["Screen"]] = relationship(
        back_populates="theatre",
        cascade="all, delete-orphan",
    )


class Screen(Base):
    """A theatre auditorium and its configured seating grid."""

    __tablename__ = "screens"
    __table_args__ = (
        UniqueConstraint("theatre_id", "name", name="uq_screens_theatre_name"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    theatre_id: Mapped[UUID] = mapped_column(
        ForeignKey("theatres.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    seat_rows: Mapped[int] = mapped_column(Integer, nullable=False)
    seat_columns: Mapped[int] = mapped_column(Integer, nullable=False)
    seat_layout: Mapped[list[list[dict[str, Any]]]] = mapped_column(JSON, nullable=False)

    theatre: Mapped[Theatre] = relationship(back_populates="screens")
    shows: Mapped[list["Show"]] = relationship(
        back_populates="screen",
        cascade="all, delete-orphan",
    )


class Show(Base):
    """A scheduled movie screening."""

    __tablename__ = "shows"
    __table_args__ = (
        UniqueConstraint("seed_key", name="uq_shows_seed_key"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    screen_id: Mapped[UUID] = mapped_column(
        ForeignKey("screens.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    seed_key: Mapped[str | None] = mapped_column(String(80), nullable=True)

    screen: Mapped[Screen] = relationship(back_populates="shows")
