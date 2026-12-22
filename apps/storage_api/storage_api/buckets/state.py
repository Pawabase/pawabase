"""What a request needs to know about this instance's storage: its buckets, its policies and its limits."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from gatekit import Kit, PawabaseError, Unavailable
from redis.asyncio import Redis
from redis.exceptions import RedisError
from gatekit.policy.engine import PolicyEngine

from storage_api.buckets.models import Bucket
from storage_api.platform.secrets import REFERENCE, Secrets
from storage_api.platform.settings import InstanceSettings
from storage_api.settings import Settings

VERSION_KEY = "storage_api:version"


@dataclass(slots=True)
class StorageState:
    buckets: dict[str, Bucket] = field(default_factory=dict)
    engine: PolicyEngine = field(default_factory=PolicyEngine)
    project_limits: dict[str, Any] = field(default_factory=dict)
    #: The values of every ``secret://NAME`` the storage settings use.
    secret_values: dict[str, str] = field(default_factory=dict)


class States:
    """Loads :class:`StorageState`. Buckets are kept in memory until their version, held in Redis, moves."""

    TTL = 30.0

    def __init__(self, kit: Kit, redis: Redis | None, instance: InstanceSettings, secrets: Secrets, settings: Settings) -> None:
        self.kit = kit
        self.redis = redis
        self.instance = instance
        self.secrets = secrets
        self.settings = settings
        self._local = 0
        self._buckets: tuple[str, float, dict[str, Bucket]] | None = None

    async def _version(self) -> str | None:
        """The version of the buckets, or ``None`` when it cannot be known and nothing may be reused."""
        if self.redis is None:
            return str(self._local)
        try:
            return str(await self.redis.get(VERSION_KEY) or 0)
        except RedisError:
            return None

    async def bump(self) -> None:
        """The buckets changed: every process reads them again."""
        self._buckets = None
        self._local += 1
        if self.redis is not None:
            try:
                await self.redis.incr(VERSION_KEY)
            except RedisError:
                return  # other processes notice when their copy expires

    async def buckets(self) -> dict[str, Bucket]:
        version = await self._version()  # read before the rows, so a change in between is noticed next time
        held = self._buckets
        if held is not None and held[0] == version and held[1] > time.monotonic():
            return held[2]
        found = {bucket.name: bucket for bucket in await Bucket.all()}
        if version is not None:
            self._buckets = (version, time.monotonic() + self.TTL, found)
        return found

    async def engine(self) -> PolicyEngine:
        try:
            return await self.kit.engine()
        except Unavailable as exc:
            raise PawabaseError("The policies could not be read. Try again shortly.", status=503, code="key_service_unavailable") from exc

    async def load(self) -> StorageState:
        """The instance as it is now. One nobody defined a bucket in has no buckets."""
        buckets = await self.buckets()
        if not buckets:
            return StorageState()
        limits = await self.instance.project_limits()
        state = StorageState(
            buckets=buckets,
            engine=await self.engine(),
            project_limits=limits,
        )
        for value in self.settings.default_storage().values():
            if isinstance(value, str) and value.startswith(REFERENCE):
                state.secret_values[value] = await self.secrets.resolve(value)
        return state
