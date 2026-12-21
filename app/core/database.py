"""Async SQLAlchemy engine and session factory."""

from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import normalize_database_url, settings
from app.models.base import Base


def database_engine_options(
    database_url: str,
    database_ssl: bool = False,
) -> tuple[URL, dict[str, Any]]:
    """Prepare a driver URL and asyncpg SSL options for PostgreSQL."""
    url = make_url(normalize_database_url(database_url))
    query = dict(url.query)
    sslmode = query.pop("sslmode", None)
    if isinstance(sslmode, tuple):
        sslmode = sslmode[0] if sslmode else None
    host = url.host or ""
    if sslmode is not None:
        ssl_value = sslmode.lower()
        use_ssl = ssl_value != "disable"
    else:
        use_ssl = database_ssl or host.endswith(".neon.tech")
        ssl_value = "require"
    options = {"connect_args": {"ssl": ssl_value}} if use_ssl else {}
    return url.set(query=query), options


_database_url, _engine_options = database_engine_options(
    settings.database_url,
    settings.database_ssl,
)
engine = create_async_engine(
    _database_url,
    pool_pre_ping=True,
    **_engine_options,
)
SessionFactory = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    """Yield a session for FastAPI dependency injection."""
    async with SessionFactory() as session:
        yield session


async def initialize_database() -> None:
    """Create missing tables and insert the deterministic demo data."""
    from app.core.seed import seed_database

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    await seed_database(SessionFactory)
