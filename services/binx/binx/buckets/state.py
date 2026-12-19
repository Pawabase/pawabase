"""What a request needs to know about an environment's storage: its buckets, its policies and its limits."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from gatekit import Kit, PawabaseError, Unavailable
from redis.asyncio import Redis
from redis.exceptions import RedisError
from vetto.engine import PolicyEngine

from binx.buckets.models import Bucket
from binx.platform import envvars
from binx.platform.registry import Registry
from binx.platform.secrets import REFERENCE, Secrets

#: The storage variables an environment may override, and the configuration field each sets.
ENVIRONMENT_STORAGE = {
    "STORAGE_DRIVER": "driver",
    "STORAGE_ENDPOINT": "endpoint",
    "STORAGE_PUBLIC_ENDPOINT": "public_endpoint",
    "STORAGE_BUCKET": "bucket",
    "STORAGE_REGION": "region",
    "STORAGE_ACCESS_KEY": "access_key",
    "STORAGE_SECRET_KEY": "secret_key",
    "STORAGE_PREFIX": "prefix",
    "STORAGE_PATH_STYLE": "path_style",
}


@dataclass(slots=True)
class EnvironmentState:
    env_name: str
    buckets: dict[str, Bucket] = field(default_factory=dict)
    engine: PolicyEngine = field(default_factory=PolicyEngine)
    project_limits: dict[str, Any] = field(default_factory=dict)
    #: ``infra.storage`` of an environment set up before storage moved to variables.
    infra: dict[str, Any] = field(default_factory=dict)
    #: The values of every ``secret://NAME`` its storage settings use.
    secret_values: dict[str, str] = field(default_factory=dict)


class States:
    """Loads :class:`EnvironmentState`. Buckets are kept in memory until their environment's version, held in Redis, moves."""

    TTL = 30.0

    def __init__(self, kit: Kit, redis: Redis | None, registry: Registry, secrets: Secrets) -> None:
        self.kit = kit
        self.redis = redis
        self.registry = registry
        self.secrets = secrets
        self._local: dict[str, int] = {}
        self._buckets: dict[str, tuple[str, float, dict[str, Bucket]]] = {}

    async def _version(self, env: str) -> str | None:
        """The version of the environment's buckets, or ``None`` when it cannot be known and nothing may be reused."""
        if self.redis is None:
            return str(self._local.get(env, 0))
        try:
            return str(await self.redis.get(f"binx:version:{env}") or 0)
        except RedisError:
            return None

    async def bump(self, env: str) -> None:
        """The environment's buckets changed: every process reads them again."""
        self._buckets.pop(env, None)
        self._local[env] = self._local.get(env, 0) + 1
        if self.redis is not None:
            try:
                await self.redis.incr(f"binx:version:{env}")
            except RedisError:
                return  # other processes notice when their copy expires

    async def buckets(self, env: str) -> dict[str, Bucket]:
        version = await self._version(env)  # read before the rows, so a change in between is noticed next time
        held = self._buckets.get(env)
        if held is not None and held[0] == version and held[1] > time.monotonic():
            return held[2]
        found = {bucket.name: bucket for bucket in await Bucket.filter(env=env)}
        if version is not None:
            if len(self._buckets) > 1000:
                self._buckets.clear()
            self._buckets[env] = (version, time.monotonic() + self.TTL, found)
        return found

    async def engine(self, env: str) -> PolicyEngine:
        try:
            return await self.kit.engine(env)
        except Unavailable as exc:
            raise PawabaseError("The policies could not be read. Try again shortly.", status=503, code="key_service_unavailable") from exc

    async def load(self, env: str) -> EnvironmentState:
        """The environment as it is now. One nobody defined a bucket in (or that does not exist) has no buckets."""
        buckets = await self.buckets(env)
        if not buckets:
            return EnvironmentState(env)
        settings = await self.registry.settings(env)
        state = EnvironmentState(
            env,
            buckets=buckets,
            engine=await self.engine(env),
            project_limits=settings.get("project_limits") or {},
            infra=settings.get("infra") or {},
        )
        values = [*(state.infra.get("storage") or {}).values(), *(envvars.get(env, name) for name in ENVIRONMENT_STORAGE)]
        for value in values:
            if isinstance(value, str) and value.startswith(REFERENCE):
                state.secret_values[value] = await self.secrets.resolve(env, value)
        return state
