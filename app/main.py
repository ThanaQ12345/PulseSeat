"""FastAPI application entry point."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from prometheus_fastapi_instrumentator import Instrumentator
from redis.asyncio import Redis

from app.api.v1.router import router as api_v1_router
from app.api.websockets import router as websocket_router
from app.core.config import settings
from app.core.database import engine, initialize_database


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    """Create and dispose asynchronous service clients with the app lifecycle."""
    redis_client = Redis.from_url(settings.redis_url, decode_responses=True)
    application.state.database_engine = engine
    application.state.redis = redis_client
    try:
        await initialize_database()
        yield
    finally:
        await redis_client.aclose()
        await engine.dispose()


app = FastAPI(title="PulseSeat", version="0.1.0", lifespan=lifespan)
app.include_router(api_v1_router, prefix="/api/v1")
app.include_router(websocket_router)
Instrumentator().instrument(app).expose(app)

_INDEX_FILE = Path.cwd() / "static" / "index.html"


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    """Serve the zero-build browser interface."""
    return FileResponse(_INDEX_FILE, media_type="text/html")


@app.get("/health", tags=["health"])
async def health() -> dict[str, str]:
    """Return process liveness."""
    return {"status": "ok"}
