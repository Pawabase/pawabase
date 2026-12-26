"""The instance's event stream: CloudEvents on the Redis stream ``pawabase:events``, with ``actor`` beside the standard fields."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import secrets
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import ResponseError

from gatekit.context import CAUSE
from gatekit.kit import decode_event
from gatekit.ship import action

STREAM = "pawabase:events"
logger = logging.getLogger("gatekit.events")


class EventBus:
    """Publishing. Never fails the request that caused the event. ``memory`` keeps the newest 500 for tests."""

    def __init__(self, source: str, redis: Redis | None) -> None:
        self.source = source
        self.redis = redis
        self.memory: list[dict[str, Any]] = []

    async def emit(self, type_: str, data: dict[str, Any], *, actor: str | None = None, subject: str = "", id: str | None = None) -> dict[str, Any]:
        return await self.send(self.make(type_, data, actor=actor, subject=subject, id=id))

    def make(self, type_: str, data: dict[str, Any], *, actor: str | None = None, subject: str = "", id: str | None = None) -> dict[str, Any]:
        """The event, not published yet."""
        return {
            "specversion": "1.0",
            "id": id or secrets.token_hex(13),
            "source": self.source,
            "type": type_,
            "subject": subject,
            "time": datetime.now(UTC).isoformat(),
            "datacontenttype": "application/json",
            "actor": actor,
            "data": data,
            **({"cause": cause} if (cause := CAUSE.get()) else {}),
        }

    async def send(self, event: dict[str, Any]) -> dict[str, Any]:
        type_, data, actor, subject = event["type"], event["data"], event["actor"], event["subject"]
        self.memory.append(event)
        # what happened is also a line in the project's logs, with who did it (an audit entry is named by what was done)
        done = data.get("action") if type_ == "audit.recorded" and isinstance(data, dict) else None
        action(str(done or type_), subject or "", user_id=actor, **{k: v for k, v in (data if isinstance(data, dict) else {}).items() if k not in ("action", "user_id", "role", "level") and isinstance(v, (str, int, float, bool))})
        del self.memory[:-500]
        if self.redis is not None:
            try:
                await self.redis.xadd(STREAM, {"event": json.dumps(event, default=str)}, maxlen=100_000, approximate=True)
            except Exception as exc:  # noqa: BLE001
                logger.warning("could not publish %s: %s", type_, exc)
        return event

    async def audit(self, action: str, *, target: str = "", actor: str | None = None, details: dict[str, Any] | None = None) -> None:
        """Someone managed something (``buckets.created``): control keeps these as the audit log."""
        await self.emit("audit.recorded", {"action": action, "target": target, "details": details or {}}, actor=actor, subject=target)


async def consume(redis: Redis, group: str, consumer: str, handle: Callable[[dict[str, Any]], Awaitable[None]], *, claim_after_ms: int = 60_000, parallel: int = 1) -> None:
    """Deliver every event to *handle* at least once, as consumer group *group*, until cancelled.

    An event is acknowledged only after *handle* returns. One whose consumer died is claimed by another after ``claim_after_ms``, so
    handlers must be idempotent (dedupe on ``event["id"]``). An event that raises is logged and retried the same way.

    With ``parallel`` above 1 the events of one read are handled together (up to that many at once), so a handler that waits on a
    database no longer holds up the ones behind it; order within a batch is then not guaranteed.
    """
    gate = asyncio.Semaphore(max(1, parallel))

    async def one(entry_id: Any, fields: Any) -> Any:
        async with gate:
            try:
                await handle(decode_event(fields))
            except Exception:
                logger.exception("event %s failed in %s; it will be retried", entry_id, group)
                return None
        return entry_id

    try:
        await redis.xgroup_create(STREAM, group, id="$", mkstream=True)
    except ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise
    look = 0.0  # when to look for abandoned events again: often enough to matter little against the time they wait first
    while True:
        try:
            entries: list[Any] = []
            if (now := time.monotonic()) >= look:
                claimed = await redis.xautoclaim(STREAM, group, consumer, min_idle_time=claim_after_ms, count=50)
                entries = [e for e in claimed[1] if e[1]]
                look = now if entries else now + claim_after_ms / 6000
            if not entries:
                found = await redis.xreadgroup(group, consumer, {STREAM: ">"}, count=50, block=2000)
                entries = found[0][1] if found else []
            done = [i for i in await asyncio.gather(*(one(i, f) for i, f in entries)) if i is not None]
            if done:
                await redis.xack(STREAM, group, *done)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - Redis away: try again
            logger.warning("event reader %s: %s", group, exc)
            await asyncio.sleep(1)
