"""Atomic Redis-backed seat holds."""

import json
import secrets
import time
from pathlib import Path
from typing import Any, cast
from uuid import UUID

from redis.asyncio import Redis

_LUA_DIR = Path(__file__).resolve().parents[1] / "core" / "lua"
_LOCK_SCRIPT = (_LUA_DIR / "lock_seats.lua").read_text(encoding="utf-8")
_RELEASE_SCRIPT = (_LUA_DIR / "release_seats.lua").read_text(encoding="utf-8")


class SeatUnavailableError(Exception):
    """Raised when one or more requested seats already have a hold."""


class SeatLockService:
    """Acquire, inspect, and release show-seat locks using Redis Lua scripts."""

    def __init__(self, redis: Redis, ttl_seconds: int = 300) -> None:
        self._redis = redis
        self._ttl_seconds = ttl_seconds

    @staticmethod
    def _seat_key(show_id: UUID | str, seat_label: str) -> str:
        return f"{{{show_id}}}:seat:{seat_label}"

    @staticmethod
    def _metadata_key(show_id: UUID | str, user_id: str, hold_token: str) -> str:
        return f"{{{show_id}}}:hold:{user_id}:{hold_token}"

    @staticmethod
    def _owner(user_id: str, hold_token: str) -> str:
        return f"{user_id}:{hold_token}"

    async def hold_seats(
        self,
        *,
        show_id: UUID | str,
        user_id: str,
        seat_snapshots: dict[str, dict[str, int | str | bool]],
    ) -> dict[str, Any]:
        """Atomically hold every seat and persist the price snapshot with the same TTL."""
        if not seat_snapshots:
            raise ValueError("At least one seat is required")
        hold_token = secrets.token_urlsafe(24)
        owner = self._owner(user_id, hold_token)
        now = time.time()
        metadata: dict[str, Any] = {
            "show_id": str(show_id),
            "user_id": user_id,
            "hold_token": hold_token,
            "owner": owner,
            "seat_snapshots": seat_snapshots,
            "expires_at": now + self._ttl_seconds,
        }
        seat_labels = sorted(seat_snapshots)
        channel = self._channel(show_id)
        event = {
            "type": "SEAT_HELD",
            "show_id": str(show_id),
            "seat_labels": seat_labels,
            "user_id": user_id,
            "expires_at": metadata["expires_at"],
        }
        keys = [self._seat_key(show_id, label) for label in seat_labels]
        keys.append(self._metadata_key(show_id, user_id, hold_token))
        result = await self._redis.eval(
            _LOCK_SCRIPT,
            len(keys),
            *keys,
            owner,
            self._ttl_seconds,
            json.dumps(metadata, separators=(",", ":"), sort_keys=True),
            channel,
            json.dumps(event, separators=(",", ":"), sort_keys=True),
        )
        if int(result) != 0:
            raise SeatUnavailableError(seat_labels[int(result) - 1])
        return metadata

    async def get_hold(
        self,
        *,
        show_id: UUID | str,
        user_id: str,
        hold_token: str,
    ) -> dict[str, Any] | None:
        """Return hold metadata only while all associated seat locks remain owned."""
        metadata_key = self._metadata_key(show_id, user_id, hold_token)
        raw_metadata = await self._redis.get(metadata_key)
        if raw_metadata is None:
            return None
        metadata = cast(dict[str, Any], json.loads(raw_metadata))
        seat_labels = sorted(metadata["seat_snapshots"])
        keys = [self._seat_key(show_id, label) for label in seat_labels]
        owners = await self._redis.mget(keys)
        expected_owner = self._owner(user_id, hold_token)
        if any(owner != expected_owner for owner in owners):
            return None
        return metadata

    async def release_seats(
        self,
        *,
        show_id: UUID | str,
        user_id: str,
        hold_token: str,
        seat_labels: list[str] | None = None,
        event_type: str = "SEAT_RELEASED",
        booking_id: str | None = None,
        booking_state: str | None = None,
    ) -> int:
        """Release only locks still owned by this user and hold token."""
        if seat_labels is None:
            hold = await self.get_hold(
                show_id=show_id,
                user_id=user_id,
                hold_token=hold_token,
            )
            seat_labels = sorted(hold["seat_snapshots"]) if hold is not None else []
        keys = [self._seat_key(show_id, label) for label in sorted(set(seat_labels))]
        keys.append(self._metadata_key(show_id, user_id, hold_token))
        event: dict[str, Any] = {
            "type": event_type,
            "show_id": str(show_id),
            "seat_labels": sorted(set(seat_labels)),
            "user_id": user_id,
        }
        if booking_id is not None:
            event["booking_id"] = booking_id
        if booking_state is not None:
            event["booking_state"] = booking_state
        result = await self._redis.eval(
            _RELEASE_SCRIPT,
            len(keys),
            *keys,
            self._owner(user_id, hold_token),
            self._channel(show_id),
            json.dumps(event, separators=(",", ":"), sort_keys=True),
        )
        return int(result)

    async def locked_seats(self, show_id: UUID | str, seat_labels: list[str]) -> set[str]:
        """Return seats with currently active Redis holds."""
        if not seat_labels:
            return set()
        keys = [self._seat_key(show_id, label) for label in seat_labels]
        values = await self._redis.mget(keys)
        return {
            label
            for label, owner in zip(seat_labels, values, strict=True)
            if owner is not None
        }

    @staticmethod
    def _channel(show_id: UUID | str) -> str:
        return f"pulseseat:show:{show_id}:events"
