"""What realtime asks about the instance: its settings, plan limits, resources, policies and channel rules.

Settings are idhub's ``GET /platform/v1/settings``, definitions are tablo's database, and policies come through gatekit.
Each is cached for ``config_ttl`` seconds and forgotten when the event stream says it changed; while its owner is away
the last answer is used for ``stale_config_ttl`` more.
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
from gatekit.policy.engine import BUILTIN_POLICIES, PolicyEngine

from realtime.channels.models import RealtimeChannelConfig
from realtime.platform.definitions import Definitions, Resource
from realtime.platform.errors import ServiceUnavailable
from realtime.platform.tablo import Tablo
from realtime.settings import Settings
from realtime.usage.meter import UsageMeter

logger = logging.getLogger("realtime.instance")

#: A resource a change names but the cache does not know is looked up again, at most this often.
REFRESH_FLOOR = 1.0


class Held:
    """One cached value: fetched once however many ask, and kept past its time while its source is away."""

    def __init__(self, fetch: Callable[[], Awaitable[Any]], *, ttl: float, stale_ttl: float) -> None:
        self.fetch, self.ttl, self.stale_ttl = fetch, ttl, stale_ttl
        self._held: tuple[float, Any] | None = None
        self._lock = asyncio.Lock()

    def _fresh(self, ttl: float) -> tuple[float, Any] | None:
        held = self._held
        return held if held is not None and time.monotonic() - held[0] < ttl else None

    async def get(self, *, ttl: float | None = None) -> Any:
        ttl = self.ttl if ttl is None else ttl
        if (held := self._fresh(ttl)) is not None:
            return held[1]
        async with self._lock:
            if (held := self._fresh(ttl)) is not None:
                return held[1]
            try:
                value = await self.fetch()
            except (ServiceUnavailable, Unavailable) as exc:
                if (held := self._fresh(self.ttl + self.stale_ttl)) is not None:
                    logger.warning("using the last answer: %s", exc)
                    return held[1]
                raise
            self._held = (time.monotonic(), value)
            return value

    def forget(self) -> None:
        """Make the next ask fetch again. The old value stays as the fallback for a source that is away."""
        if self._held is not None:
            self._held = (self._held[0] - self.ttl, self._held[1])


@dataclass
class InstanceState:
    """The instance as the record checks see it."""

    settings: dict[str, Any]
    definitions: Definitions
    engine: PolicyEngine

    @property
    def resources(self) -> dict[str, Resource]:
        return self.definitions.resources

    @property
    def schemas(self) -> dict[str, list[dict[str, Any]]]:
        return self.definitions.schemas


class Instance:
    def __init__(
        self, settings: Settings, *, kit: Kit, tablo: Tablo, events: EventBus, usage: UsageMeter, in_db: Callable[..., Awaitable[Any]]
    ) -> None:
        self.kit, self.tablo, self.events, self.usage, self.in_db = kit, tablo, events, usage, in_db
        times = {"ttl": settings.config_ttl, "stale_ttl": settings.stale_config_ttl}
        self._settings = Held(self._fetch_settings, **times)
        self._definitions = Held(tablo.definitions, **times)

    async def _fetch_settings(self) -> dict[str, Any]:
        try:
            reply = await self.kit.http.get("/platform/v1/settings")
        except httpx.HTTPError as exc:
            raise ServiceUnavailable("The instance's settings could not be read; try again shortly.") from exc
        if reply.status_code >= 400:
            raise ServiceUnavailable("The instance's settings could not be read; try again shortly.")
        return dict(reply.json().get("settings") or {})

    async def settings(self) -> dict[str, Any]:
        return await self._settings.get()

    async def limits(self) -> dict[str, Any]:
        """The plan's limits, or ``{}`` when the project has none."""
        found = (await self.settings()).get("project_limits")
        return found if isinstance(found, dict) else {}

    async def engine(self) -> PolicyEngine:
        try:
            return await self.kit.engine()
        except Unavailable as exc:
            raise ServiceUnavailable("The instance's policies could not be read; try again shortly.") from exc

    async def state(self) -> InstanceState:
        return InstanceState(await self.settings(), await self._definitions.get(), await self.engine())

    async def expect_realtime(self, resource: str) -> None:
        """A change of *resource* says it is broadcast; if the definition held here disagrees, it is older than the change."""
        known = (await self._definitions.get()).resources.get(resource)
        if known is None or not known.realtime:
            await self._definitions.get(ttl=REFRESH_FLOOR)

    async def row(self, resource: Resource, key: Any) -> dict[str, Any] | None:
        return await self.tablo.row(resource, key)

    def forget(self) -> None:
        self._settings.forget()
        self._definitions.forget()

    async def realtime_settings(self) -> dict[str, Any]:
        """The channel rules realtime enforces: JSON-configured rules, then the persisted
        :class:`RealtimeChannelConfig` records Studio edits, then one automatic rule per realtime resource.

        ``version`` is a digest of everything else, so any change (a rule, a resource, a policy) makes open subscriptions be checked again.
        """
        realtime = dict((await self.settings()).get("realtime") or {})
        channels = list(realtime.get("channels") or [])
        rows = await self.in_db(lambda: RealtimeChannelConfig.all())
        channels.extend(row.describe() for row in rows)
        try:
            resources = list((await self._definitions.get()).resources.values())
        except ServiceUnavailable as exc:
            # Chat channels do not depend on tablo. A resource channel without its rule carries nothing: every change is checked
            # against the definition before it is sent.
            logger.warning("no resource channels for now: %s", exc)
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
        named = (await self.engine()).policies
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

    async def emit_event(self, name: str, payload: Any, *, actor: str | None = None) -> str:
        return (await self.events.emit(name, payload, actor=actor))["id"]
