"""What realtime asks about an environment: its settings, plan limits, resources, policies and channel rules.

The registry is kessi's (the Redis hash ``pawabase:environments``, or its API when the hash lacks the name), definitions are tablo's and
policies come through gatekit. Each is cached for ``config_ttl`` seconds and forgotten when the event stream says it changed; while its
owner is away the last answer is used for ``stale_config_ttl`` more.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx
from gatekit import EventBus, Kit, Unavailable
from redis.asyncio import Redis
from sillo.exceptions import HTTPException
from vetto.engine import BUILTIN_POLICIES, PolicyEngine

from pingr.channels.models import RealtimeChannelConfig
from pingr.platform.definitions import Definitions, Resource
from pingr.platform.errors import ServiceUnavailable
from pingr.platform.tablo import Tablo
from pingr.settings import Settings
from pingr.usage.meter import UsageMeter

logger = logging.getLogger("pingr.environments")

REGISTRY = "pawabase:environments"
#: A resource a change names but the cache does not know is looked up again, at most this often.
REFRESH_FLOOR = 1.0


class Held:
    """One value per environment: cached, fetched once however many ask, and kept past its time while its source is away."""

    def __init__(self, fetch: Callable[[str], Awaitable[Any]], *, ttl: float, stale_ttl: float) -> None:
        self.fetch, self.ttl, self.stale_ttl = fetch, ttl, stale_ttl
        self._values: dict[str, tuple[float, Any]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _fresh(self, env: str, ttl: float) -> tuple[float, Any] | None:
        held = self._values.get(env)
        return held if held is not None and time.monotonic() - held[0] < ttl else None

    async def get(self, env: str, *, ttl: float | None = None) -> Any:
        ttl = self.ttl if ttl is None else ttl
        if (held := self._fresh(env, ttl)) is not None:
            return held[1]
        async with self._locks.setdefault(env, asyncio.Lock()):
            if (held := self._fresh(env, ttl)) is not None:
                return held[1]
            try:
                value = await self.fetch(env)
            except (ServiceUnavailable, Unavailable) as exc:
                if (held := self._fresh(env, self.ttl + self.stale_ttl)) is not None:
                    logger.warning("using the last answer about %s: %s", env, exc)
                    return held[1]
                raise
            self._values[env] = (time.monotonic(), value)
            return value

    def forget(self, env: str | None = None) -> None:
        """Make the next ask fetch again. The old value stays as the fallback for a source that is away."""
        for name in [env] if env is not None else list(self._values):
            if name in self._values:
                self._values[name] = (self._values[name][0] - self.ttl, self._values[name][1])


@dataclass
class EnvironmentState:
    """One environment as the record checks see it."""

    env_name: str
    settings: dict[str, Any]
    definitions: Definitions
    engine: PolicyEngine

    @property
    def resources(self) -> dict[str, Resource]:
        return self.definitions.resources

    @property
    def schemas(self) -> dict[str, list[dict[str, Any]]]:
        return self.definitions.schemas


class Environments:
    def __init__(
        self, settings: Settings, *, kit: Kit, redis: Redis | None, tablo: Tablo, events: EventBus, usage: UsageMeter, in_db: Callable[..., Awaitable[Any]]
    ) -> None:
        self.kit, self.redis, self.tablo, self.events, self.usage, self.in_db = kit, redis, tablo, events, usage, in_db
        times = {"ttl": settings.config_ttl, "stale_ttl": settings.stale_config_ttl}
        self._settings = Held(self._fetch_settings, **times)
        self._definitions = Held(tablo.definitions, **times)

    # ── the registry ─────────────────────────────────────────────────────

    async def _fetch_settings(self, env: str) -> dict[str, Any]:
        raw = None
        if self.redis is not None:
            try:
                raw = await self.redis.hget(REGISTRY, env)
            except Exception as exc:  # noqa: BLE001 - kessi can still answer
                logger.warning("could not read the registry from Redis: %s", exc)
        if raw is not None:
            return dict(json.loads(raw).get("settings") or {})
        try:
            reply = await self.kit.http.get(f"/platform/v1/envs/{env}", headers={"x-environment": env})
        except httpx.HTTPError as exc:
            raise ServiceUnavailable("The environment's settings could not be read; try again shortly.") from exc
        if reply.status_code in (401, 404):  # a key that names an environment that does not exist is refused before the route
            raise HTTPException(status_code=404, detail=f"no environment {env!r}")
        if reply.status_code >= 400:
            raise ServiceUnavailable("The environment's settings could not be read; try again shortly.")
        return dict(reply.json().get("settings") or {})

    async def settings(self, env: str) -> dict[str, Any]:
        return await self._settings.get(env)

    async def limits(self, env: str) -> dict[str, Any]:
        """The plan's limits, or ``{}`` when the project has none."""
        found = (await self.settings(env)).get("project_limits")
        return found if isinstance(found, dict) else {}

    # ── definitions and policies ─────────────────────────────────────────

    async def engine(self, env: str) -> PolicyEngine:
        try:
            return await self.kit.engine(env)
        except Unavailable as exc:
            raise ServiceUnavailable("The environment's policies could not be read; try again shortly.") from exc

    async def state(self, env: str) -> EnvironmentState:
        return EnvironmentState(env, await self.settings(env), await self._definitions.get(env), await self.engine(env))

    async def expect_realtime(self, env: str, resource: str) -> None:
        """A change of *resource* says it is broadcast; if the definition held here disagrees, it is older than the change."""
        known = (await self._definitions.get(env)).resources.get(resource)
        if known is None or not known.realtime:
            await self._definitions.get(env, ttl=REFRESH_FLOOR)

    async def row(self, env: str, resource: Resource, key: Any) -> dict[str, Any] | None:
        return await self.tablo.row(env, resource, key)

    def forget(self, env: str | None = None) -> None:
        self._settings.forget(env)
        self._definitions.forget(env)

    # ── channel rules ────────────────────────────────────────────────────

    async def realtime_settings(self, env: str) -> dict[str, Any]:
        """The channel rules realtime enforces for an environment: its own JSON-configured rules, then the persisted
        :class:`RealtimeChannelConfig` records Studio edits, then one automatic rule per realtime resource.

        ``version`` is a digest of everything else, so any change (a rule, a resource, a policy) makes open subscriptions be checked again.
        """
        realtime = dict((await self.settings(env)).get("realtime") or {})
        channels = list(realtime.get("channels") or [])
        rows = await self.in_db(lambda: RealtimeChannelConfig.filter(env=env))
        channels.extend(row.describe() for row in rows)
        try:
            resources = list((await self._definitions.get(env)).resources.values())
        except ServiceUnavailable as exc:
            # Chat channels do not depend on tablo. A resource channel without its rule carries nothing: every change is checked
            # against the definition before it is sent.
            logger.warning("no resource channels in %s for now: %s", env, exc)
            resources = []
        for resource in resources:
            if resource.realtime:
                # Anyone may subscribe while the resource can be read at all: the read policy is a row policy (``owner``, a ``$record``
                # condition) that has no row to judge at subscription, so it is applied to each change instead, per subscriber, before
                # it is sent (see ``records/visibility.py``).
                channels.append(
                    {
                        "pattern": f"resource:{resource.name}",
                        "subscribe": "public" if resource.readable else "service",
                        "publish": "service",
                        "presence": False,
                    }
                )
        named = (await self.engine(env)).policies
        rules = {
            "channels": channels,
            "allow_client_publish": realtime.get("allow_client_publish", True),
            "default_policy": realtime.get("default_policy", "authenticated"),
            "policies": {
                name: {"condition": p.condition, "description": p.description} for name, p in named.items() if p is not BUILTIN_POLICIES.get(name)
            },
        }
        digest = hashlib.sha256(json.dumps(rules, sort_keys=True, default=str).encode()).hexdigest()
        return {"version": int(digest[:12], 16), **rules}

    # ── events ───────────────────────────────────────────────────────────

    async def emit_event(self, env: str, name: str, payload: Any, *, actor: str | None = None) -> str:
        return (await self.events.emit(env, name, payload, actor=actor))["id"]
