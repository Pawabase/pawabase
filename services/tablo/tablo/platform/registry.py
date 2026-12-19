"""The instance's environments, as kessi keeps them: their names and settings, read from Redis and, failing that, from kessi itself."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
from gatekit import Kit, Unavailable
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sillo.exceptions import HTTPException

ENVIRONMENTS = "pawabase:environments"
TTL = 2.0


@dataclass
class Environment:
    name: str
    settings: dict[str, Any] = field(default_factory=dict)
    is_default: bool = False

    @property
    def limits(self) -> dict[str, Any]:
        """The plan limits set on the environment. Absent means unlimited."""
        return dict(self.settings.get("project_limits") or {})

    @property
    def paused(self) -> bool:
        return bool((self.settings.get("maintenance") or {}).get("paused"))


class Registry:
    def __init__(self, kit: Kit, redis: Redis | None) -> None:
        self.kit = kit
        self.redis = redis
        self._held: dict[str, tuple[float, Environment]] = {}

    async def get(self, name: str) -> Environment:
        """The environment called *name*: 404 when there is none. The last answer is used while neither Redis nor kessi answers."""
        held = self._held.get(name)
        if held is not None and time.monotonic() - held[0] < TTL:
            return held[1]
        found = await self._from_redis(name)
        if found is None:
            try:
                found = await self._from_kessi(name)
            except (httpx.HTTPError, ValueError) as exc:
                if held is not None:
                    return held[1]
                raise Unavailable(str(exc)) from exc
        if found is None:
            self._held.pop(name, None)
            raise HTTPException(status_code=404, detail=f"no environment {name!r}")
        self._held[name] = (time.monotonic(), found)
        return found

    def forget(self, name: str | None = None) -> None:
        if name is None:
            self._held.clear()
        else:
            self._held.pop(name, None)

    async def _from_redis(self, name: str) -> Environment | None:
        if self.redis is None:
            return None
        try:
            raw = await self.redis.hget(ENVIRONMENTS, name)
        except RedisError:
            return None
        if not raw:
            return None
        row = json.loads(raw)
        return Environment(name, row.get("settings") or {}, bool(row.get("default")))

    async def _from_kessi(self, name: str) -> Environment | None:
        reply = await self.kit.http.get(f"/platform/v1/envs/{name}")
        if reply.status_code == 404:
            return None
        reply.raise_for_status()
        row = reply.json()
        return Environment(name, row.get("settings") or {}, bool(row.get("is_default")))
