"""Redis Pub/Sub-backed show seat updates."""

import asyncio
from contextlib import suppress
from typing import Any, cast
from uuid import UUID

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from redis.asyncio import Redis

router = APIRouter()


async def _forward_events(websocket: WebSocket, pubsub: Any) -> None:
    async for message in pubsub.listen():
        if message["type"] == "message":
            payload = message["data"]
            if isinstance(payload, bytes):
                payload = payload.decode()
            await websocket.send_text(str(payload))


async def _watch_disconnect(websocket: WebSocket) -> None:
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        return


@router.websocket("/ws/shows/{show_id}")
async def show_seat_updates(websocket: WebSocket, show_id: UUID) -> None:
    """Subscribe a socket to all seat events for one show."""
    await websocket.accept()
    redis = cast(Redis, websocket.app.state.redis)
    async with redis.pubsub() as pubsub:
        await pubsub.subscribe(f"pulseseat:show:{show_id}:events")
        await websocket.send_json(
            {"type": "CONNECTED", "show_id": str(show_id)}
        )
        forward_task = asyncio.create_task(_forward_events(websocket, pubsub))
        disconnect_task = asyncio.create_task(_watch_disconnect(websocket))
        tasks = {forward_task, disconnect_task}
        try:
            done, pending = await asyncio.wait(
                tasks,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in done:
                task.result()
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            for task in tasks:
                with suppress(asyncio.CancelledError):
                    await task
