"""The project's environments, as kessi publishes them: their names, which is the default, and each one's settings.

Read from the Redis hash ``pawabase:environments``, or from kessi itself when the hash is missing.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import httpx
from gatekit import Kit, Unavailable
from redis.asyncio import Redis
from redis.exceptions import RedisError

KEY = "pawabase:environments"
TTL = 5.0
logger = logging.getLogger("binx.registry")


class Registry:
    def __init__(self, kit: Kit, redis: Redis | None, project_ref: str) -> None:
        self.kit = kit
        self.redis = redis
        self.project_ref = project_ref
        self._held: dict[str, dict[str, Any]] | None = None
        self._until = 0.0

    def forget(self) -> None:
        self._until = 0.0

    async def all(self) -> dict[str, dict[str, Any]]:
        """Every environment by name: ``{"default", "settings"}``. Raises :class:`Unavailable` when it was never read and cannot be."""
        if self._held is not None and self._until > time.monotonic():
            return self._held
        try:
            held = await self._read()
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            if self._held is None:
                raise Unavailable(f"the environments could not be read: {exc}") from exc
            logger.warning("could not refresh the environments; using the last ones: %s", exc)
            held = self._held
        self._held, self._until = held, time.monotonic() + TTL
        return held

    async def _read(self) -> dict[str, dict[str, Any]]:
        if self.redis is not None:
            try:
                rows = await self.redis.hgetall(KEY)
            except RedisError as exc:
                logger.warning("could not read the environments from Redis: %s", exc)
                rows = {}
            if rows:
                return {_text(name): json.loads(value) for name, value in rows.items()}
        reply = await self.kit.http.get("/platform/v1/envs")
        reply.raise_for_status()
        return {row["name"]: {"default": row.get("is_default", False), "settings": row.get("settings") or {}} for row in reply.json()["data"]}

    async def settings(self, env: str) -> dict[str, Any]:
        """The environment's settings; empty when it is unknown or the registry cannot be read (limits then do not apply)."""
        try:
            return (await self.all()).get(env, {}).get("settings") or {}
        except Unavailable as exc:
            logger.warning("%s", exc)
            return {}

    async def full_name(self, segment: str) -> str:
        """The environment a keyless URL names: its name, ``<ref>-<name>`` or ``<ref>.<name>`` (the old forms), or ``<ref>``: the default."""
        try:
            names = await self.all()
        except Unavailable:
            return segment
        if segment in names:
            return segment
        ref = self.project_ref
        if segment == ref:
            return next((name for name, row in names.items() if row.get("default")), segment)
        if ref and segment.startswith((f"{ref}-", f"{ref}.")) and segment[len(ref) + 1 :] in names:
            return segment[len(ref) + 1 :]
        return segment


def _text(value: str | bytes) -> str:
    return value.decode() if isinstance(value, bytes) else value
