"""What kessi tells the rest of the instance: CloudEvents on the Redis stream ``pawabase:events``.

Other services never read kessi's tables; they listen here. Without Redis (tests, a single process) events stay in memory.
Publishing never fails the request that caused it.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from redis.asyncio import Redis

from kessi.platform.ids import new_ulid, utcnow

STREAM = "pawabase:events"
REVOKED_KEYS = "pawabase:revoked_keys"
POLICY_VERSION = "pawabase:policy_version"

logger = logging.getLogger("kessi.events")


class Events:
    def __init__(self, redis: Redis | None) -> None:
        self.redis = redis
        self.memory: list[dict[str, Any]] = []
        self.revoked: set[str] = set()

    async def emit(self, env: str, type_: str, data: dict[str, Any], *, actor: str | None = None, subject: str | None = None) -> dict[str, Any]:
        event = {
            "specversion": "1.0",
            "id": new_ulid(),
            "source": "kessi",
            "type": type_,
            "subject": subject or str(data.get("user_id") or data.get("organization") or ""),
            "time": utcnow().isoformat(),
            "datacontenttype": "application/json",
            "env": env,
            "actor": actor,
            "data": data,
        }
        self.memory.append(event)
        del self.memory[:-500]
        if self.redis is not None:
            try:
                await self.redis.xadd(STREAM, {"event": json.dumps(event, default=str)}, maxlen=100_000, approximate=True)
            except Exception as exc:  # noqa: BLE001 - an event bus outage must not fail a sign-in
                logger.warning("could not publish %s: %s", type_, exc)
        return event

    def of(self, type_: str) -> list[dict[str, Any]]:
        return [e for e in self.memory if e["type"] == type_]

    async def revoke_key(self, key_id: str) -> None:
        """Every service keeps this set to refuse a revoked key at once."""
        self.revoked.add(key_id)
        if self.redis is not None:
            await self.redis.sadd(REVOKED_KEYS, key_id)

    async def bump_policy_version(self) -> int:
        if self.redis is None:
            return 0
        return int(await self.redis.incr(POLICY_VERSION))
