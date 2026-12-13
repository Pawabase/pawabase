"""The API's long-lived services, assembled once per process.

:class:`Platform` holds what handlers, jobs, the event processor and the
scheduler share: the event bus (Sillo events), the queue connection (Sillo
work), the cache (Sillo cache), storage and mail managers, the developer
database pool, the realtime hub, the secret box, and the
per-environment definition cache. It is bound process-wide so a queued job,
which has no request, can reach it the same way a handler does.
"""

from __future__ import annotations

import asyncio

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import httpx2
from sillo.cache import BaseCache, MemoryCache
from sillo.cache import base as cache_base
from tortoise.exceptions import IntegrityError

from pawabase_server.ai.gateway import Gateway
from pawabase_server.connectors.hub import ConnectorHub
from pawabase_server.core import cluster, envvars, namespace
from pawabase_server.core import redis as shared_redis
from pawabase_server.core.context import PlatformContext
from pawabase_server.core.crypto import SecretBox, is_reference, reference_name
from pawabase_server.core.events import EventBus, PlatformEvent
from pawabase_server.core.mounted_code import MountedCode, forget_mounted_code, load_mounted_code
from pawabase_server.core.record_buffer import RecordBuffer
from pawabase_server.core.telemetry import note, span
from pawabase_server.data.source import DataSourcePool
from pawabase_server.db import tenancy
from pawabase_server.environments.state import EnvironmentCache, EnvironmentState
from pawabase_server.infra.mail import MailManager
from pawabase_server.infra.storage.manager import StorageManager
from pawabase_server.projects.quotas import UsageMeter
from pawabase_server.settings import Settings

if TYPE_CHECKING:
    from sillo.work.queue import QueueConnection

logger = logging.getLogger("pawabase.api")

#: Queues the platform itself uses. Workers listen to these plus any
#: developer queues named in PAWABASE_WORKER_QUEUES.
PLATFORM_QUEUES = ["events", "webhooks", "flows", "mail", "default"]

_current: Platform | None = None


def get_platform() -> Platform:
    if _current is None:
        raise RuntimeError("the platform has not been started")
    return _current


class Platform:
    """Shared services for one API process."""

    def __init__(
        self,
        settings: Settings,
        *,
        cache: BaseCache | None = None,
        queue: QueueConnection | None = None,
        bus: EventBus | None = None,
    ) -> None:
        namespace.configure(settings.namespace)
        self.settings = settings
        self._deprecations: set[tuple[str, str]] = set()
        self.box = SecretBox(settings.master_key)
        self.sources = DataSourcePool()
        #: Tunnels from database connectors that this process holds (see ``connectors/hub.py``).
        self.connectors = ConnectorHub(self.box, self.sources)
        self.envs = EnvironmentCache(self)
        self.storage = StorageManager(self)
        self.ai = Gateway(self)
        self.mail = MailManager(self)
        self.bus = bus or EventBus.from_url(settings.redis_url or None, source="api")
        self.cache = cache or self._build_cache()
        self.queue = queue or self._build_queue()
        #: The realtime hub, attached when the server is assembled (``None`` where only the platform runs, as in some tests).
        self.realtime: Any = None
        #: The change-capture poller of a server process (see ``data/cdc.py``); ``None`` where none runs.
        self.capture: Any = None
        self.outbound = httpx.AsyncClient(
            timeout=30.0, follow_redirects=False, headers={"user-agent": "Pawabase/0.1"}
        )
        #: The same again for the AI SDKs that only take pydantic_ai's newer HTTP client.
        self.outbound2 = httpx2.AsyncClient(
            timeout=120.0, follow_redirects=False, headers={"user-agent": "Pawabase/0.1"}
        )
        self.code: MountedCode | None = None
        self.records = RecordBuffer(settings.record_buffer_seconds)
        #: Monthly plan metering (flow runs): see ``projects/quotas.py``.
        self.usage = UsageMeter()
        self.app: Any = None
        self.app: Any = None
        self.started_at = datetime.now(UTC)

    # ── construction ─────────────────────────────────────────────────────

    def _build_cache(self) -> BaseCache:
        if self.settings.redis_url:
            from sillo.cache import RedisCache

            return RedisCache(
                namespace=namespace.scoped("pawabase"),
                client=shared_redis.client(self.settings.redis_url),
            )
        return MemoryCache(namespace="pawabase")

    def _build_queue(self) -> Any:
        from sillo.work.commands import connection_for

        return connection_for(
            self.settings.redis_url or None, prefix=namespace.scoped(self.settings.queue_prefix)
        )

    def bind(self) -> Platform:
        global _current
        _current = self
        return self

    async def start(self) -> None:
        self.bind()
        await self.bus.start()
        self.records.start()
        logger.info(await self.storage.prepare_default())
        await self.prepare_tenancy()

    async def prepare_tenancy(self) -> None:
        """Fill the registry's environment and key indexes, then, in the background, give every project that keeps its platform in its
        own database any table or column added since it moved (db.tenancy). The schema work never holds up start-up: a server must
        answer its health check while a slow or busy project database is still being brought up to date."""
        try:
            found = await tenancy.rebuild_indexes()
        except Exception as error:  # noqa: BLE001 - before migrations ran, the registry tables may not exist yet
            logger.warning("the tenancy indexes were not rebuilt: %s", error)
            return
        logger.info("tenancy: %(environments)s environments and %(keys)s keys indexed", found)
        self._tenant_schemas = asyncio.create_task(self._prepare_tenant_schemas())

    async def _prepare_tenant_schemas(self) -> None:
        """Each project's platform schema up to the models, one project at a time; one that fails or is busy is logged and skipped.
        Every process starts this, so a lease per project (in the installation's database) lets one of them do each project: two
        racing on the same CREATE TABLE collide on Postgres' type names."""
        import os
        import socket

        from pawabase_server.core import leases
        from pawabase_server.db import platform_move

        holder = f"{socket.gethostname()}:{os.getpid()}"
        for project_id in await tenancy.projects_with_platform():
            name = f"tenant-schema:{project_id}"
            try:
                async with tenancy.use_core():
                    if not await leases.acquire(name, holder, 600):
                        continue
                try:
                    client = await tenancy.client_for(project_id)
                    if client is not None:
                        await platform_move.prepare_schema(client)
                finally:
                    async with tenancy.use_core():
                        await leases.release(name, holder)
            except Exception as error:  # noqa: BLE001
                logger.warning("tenancy: the platform schema of %s was not checked: %s", project_id, error)

    async def audit_configuration(self) -> None:
        """Say, once at start-up, which configuration is kept where it should not be.

        An environment that still stores ``infra`` settings gets one warning per setting, and any
        ``<ENV>_...`` variable that looks like a setting but names none (a typo) is reported, so
        a misspelt ``PRODUCTION_STORAGE_BUKET`` is not silently ignored.
        """
        from pawabase_server.db.models import Environment

        try:
            environments = await Environment.all()
        except Exception:  # the schema may not be migrated yet; nothing to audit then
            return
        for environment in environments:
            infra = environment.infra or {}
            prefix = envvars.prefix_for(environment.name)
            if infra.get("database_url"):
                self.deprecated(
                    environment.name, "infra.database_url", f"set {prefix}_DATA_URL instead"
                )
            if infra.get("storage"):
                self.deprecated(
                    environment.name, "infra.storage", f"set {prefix}_STORAGE_* variables instead"
                )
            if infra.get("mail"):
                self.deprecated(
                    environment.name,
                    "infra.mail",
                    f"set PAWABASE_MAIL_* or {prefix}_MAIL_* variables "
                    "(`python -m pawabase_server.environments.export_config` prints them from the old settings)",
                    removed=True,
                )
        for env, variables in envvars.unrecognised([e.name for e in environments]).items():
            logger.warning(
                "environment %r: %s name no known setting and are ignored (see pawabase_server.core.envvars.KEYS)",
                env,
                ", ".join(variables),
            )

    async def stop(self) -> None:
        await self.records.stop()  # before the database closes
        await self.usage.flush()
        await self.bus.stop()
        await self.connectors.close()
        await self.sources.close()
        await self.storage.close()
        await self.mail.close()
        await self.outbound.aclose()
        await self.outbound2.aclose()

    # ── environments ─────────────────────────────────────────────────────

    async def state(self, env: str) -> EnvironmentState:
        # Read where the environment's project keeps its platform (db.tenancy): a no-op inside a request already switched to it.
        async with tenancy.use_env(env):
            state = await self.envs.get(env)
        self.ensure_code()
        return state

    async def state_for(self, context: PlatformContext) -> EnvironmentState:
        return await self.state(context.env)

    async def state_for_version(
        self, context: PlatformContext, api_version: str
    ) -> EnvironmentState:
        state = await self.envs.get_version(context.env, api_version)
        self.ensure_code()
        return state

    def ensure_code(self) -> MountedCode:
        """Load the mounted code directory once: policies, transformers, routes."""
        if self.code is None:
            self.code = load_mounted_code(Path(self.settings.code_path))
            if self.code.errors:
                logger.warning("mounted code errors: %s", self.code.errors)
        return self.code

    def reload_code(self, *, announce: bool = True) -> MountedCode:
        """Import the mounted code again, here and (unless *announce* is off) in every other server process."""
        forget_mounted_code()
        self.code = None
        self.envs.forget(announce=False)
        if announce:
            cluster.announce("code.reload")
        return self.ensure_code()

    def deprecated(self, env: str, what: str, advice: str, *, removed: bool = False) -> None:
        """Warn, once per environment and setting, about configuration kept somewhere it should not be.

        ``removed`` says the old place is no longer read at all, so the setting has no effect.
        """
        if (env, what) not in self._deprecations:
            self._deprecations.add((env, what))
            state = "is no longer read" if removed else "is deprecated"
            logger.warning("environment %r: %s %s; %s", env, what, state, advice)

    def limit(self, env: str, key: str, default: int) -> int:
        """An environment's numeric limit: ``<ENV>_<KEY>`` from the process environment, else *default*."""
        return envvars.integer(env, key, default)

    def env_setting(self, state: EnvironmentState, key: str, default: Any = "") -> Any:
        """An environment's setting from the process environment (``<ENV>_<KEY>``), else *default*.

        The value may be a ``secret://NAME`` reference, which is resolved here, so a
        deployment can keep a password in the environment's secrets and name it in a variable.
        """
        value = envvars.get(state.env_name, key)
        return default if value is None else self.resolve_value(state, value)

    def resolve_value(self, state: EnvironmentState, value: Any) -> Any:
        """Replace a ``secret://NAME`` reference with the secret's value."""
        if is_reference(value):
            return state.secret_values.get(reference_name(value), "")
        return value

    # ── cache ────────────────────────────────────────────────────────────

    @staticmethod
    def cache_key(state: EnvironmentState, key: str) -> str:
        definition = state.cache_scope or f"live-{state.version}"
        return f"{state.env_name}:{definition}:{key}"

    @staticmethod
    def cache_tag(state: EnvironmentState, tag: str) -> str:
        definition = state.cache_scope or f"live-{state.version}"
        return f"{state.env_name}:{definition}:{tag}"

    async def cache_get(self, state: EnvironmentState, key: str) -> Any:
        with span("cache", f"get {key}") as step:
            value = await self.cache.get(self.cache_key(state, key))
            # Sillo's cache answers a miss with a sentinel object, not None.
            if value is getattr(cache_base, "_MISSING", None):
                value = None
            step.set(result="hit" if value is not None else "miss")
        note("cache", "hit" if value is not None else "miss", append=True)
        return value

    async def cache_set(
        self,
        state: EnvironmentState,
        key: str,
        value: Any,
        *,
        ttl: int | None = None,
        tags: list[str] | None = None,
    ) -> None:
        with span("cache", f"set {key}", ttl=ttl):
            await self.cache.set(
                self.cache_key(state, key),
                value,
                ttl=ttl,
                tags=[self.cache_tag(state, t) for t in tags or []],
            )

    async def cache_invalidate(self, state: EnvironmentState, tags: list[str]) -> int:
        if not tags:
            return 0
        with span("cache", "invalidate", tags=list(tags)) as step:
            removed = await self.cache.invalidate_tags(*[self.cache_tag(state, t) for t in tags])
            step.set(removed=removed)
            return removed

    # ── jobs ─────────────────────────────────────────────────────────────

    async def dispatch(
        self,
        job: type,
        *,
        env: str,
        queue: str | None = None,
        delay: int = 0,
        target: str = "",
        source: str = "api",
        **kwargs: Any,
    ) -> str:
        """Push a Pawabase job onto its queue and record it for Studio (in the environment's project's platform database)."""
        async with tenancy.use_env(env):
            return await self._dispatch(job, env=env, queue=queue, delay=delay, target=target, source=source, **kwargs)

    async def _dispatch(
        self,
        job: type,
        *,
        env: str,
        queue: str | None = None,
        delay: int = 0,
        target: str = "",
        source: str = "api",
        **kwargs: Any,
    ) -> str:
        from pawabase_server.db.models import JobRun

        queue_name = queue or job.queue
        payload = json.dumps(
            {
                "job": job.job_reference(),
                "args": [],
                "kwargs": {"env": env, **kwargs},
            },
            default=str,
        )
        with span("job", f"dispatch {job.__name__}", queue=queue_name, delay=int(delay or 0)):
            job_id = await self.queue.push(queue_name, payload, delay=int(delay or 0))
        if kwargs.get("_record"):
            # A retry of a job already on record: the record follows it; nothing new is created.
            return job_id
        now = datetime.now(UTC)
        describe = {
            "target": target,
            "source": source,
            "request_id": kwargs.get("request_id"),
            "max_attempts": getattr(job, "tries", 1),
            "payload": _truncate(kwargs),
            "available_at": now
            if not delay
            else datetime.fromtimestamp(now.timestamp() + delay, UTC),
        }
        try:
            await JobRun.create(
                id=job_id,
                env=env,
                queue=queue_name,
                job=job.__name__,
                status="delayed" if delay else "queued",
                **describe,
            )
        except IntegrityError:
            # A worker in another process picked the job up and recorded it
            # first; keep its status and add what only the dispatcher knows.
            await JobRun.filter(id=job_id).update(**describe)
        note("jobs", f"{job.__name__}:{job_id}", append=True)
        return job_id

    # ── events ───────────────────────────────────────────────────────────

    async def emit(
        self,
        state: EnvironmentState,
        name: str,
        payload: Any,
        *,
        actor: str | None = None,
        request_id: str | None = None,
    ) -> str:
        note("events", name, append=True)
        with span("event", f"emit {name}"):
            return await self.deliver_event(
                PlatformEvent(
                    name=name,
                    env=state.env_name,
                    payload=payload,
                    actor=actor,
                    source=self.bus.source,
                    request_id=request_id,
                )
            )

    async def deliver_event(self, event: PlatformEvent) -> str:
        """Hand an event to the event processor durably: as a job on the ``events`` queue.

        The queue holds it until a worker acknowledges it (a worker that dies mid-event leaves it to be taken again), retries a
        failure with backoff, and settles one that keeps failing as a failed job Studio can replay. Returns the event id.
        """
        from pawabase_server.automation.jobs.events import ProcessEventJob

        await self.dispatch(
            ProcessEventJob,
            env=event.env,
            target=event.name,
            source="event",
            event=event.to_dict(),
            request_id=event.request_id,
        )
        self.bus.published += 1
        return event.id

    # ── realtime ─────────────────────────────────────────────────────────

    async def publish(
        self, state: EnvironmentState, channel: str, event: str, payload: Any
    ) -> dict[str, Any]:
        """Publish on a realtime channel on this environment's behalf."""
        if self.realtime is None:
            raise RuntimeError("realtime is not running")
        note("realtime", channel, append=True)
        with span("realtime", f"publish {channel}", event=event):
            return await self.realtime.publish(
                state.env_name, channel, event, payload, sender="server"
            )

    # ── what identity, realtime and the edge ask of the platform ─────────

    async def resolve_secret(self, env: str, value: Any) -> Any:
        """*value* with a ``secret://NAME`` reference replaced by the environment's secret (an enterprise connection's client secret)."""
        if not is_reference(value):
            return value
        return self.resolve_value(await self.state(env), value)

    async def auth_settings(self, env: str) -> dict[str, Any]:
        """An environment's ``auth`` section with secret references resolved, plus what a sign-in page needs to name the project."""
        state = await self.state(env)
        config = dict(state.environment.auth or {})
        config["providers"] = {
            name: {key: self.resolve_value(state, value) for key, value in (provider or {}).items()}
            for name, provider in (config.get("providers") or {}).items()
        }
        if isinstance(config.get("captcha"), dict):
            config["captcha"] = {
                key: self.resolve_value(state, value) for key, value in config["captcha"].items()
            }
        return {
            "env": env,
            # What the project's emails and sign-in pages call it: the project's own name on a shared server, else the server's.
            "project_name": (None if state.project_is_default else state.project_name)
            or self.settings.project_name,
            "auth": config,
            "public_url": self.settings.public_url,
            "project": {"id": state.project_id, "limits": state.project_limits},
        }

    async def realtime_settings(self, env: str) -> dict[str, Any]:
        """The channel rules realtime enforces for an environment: its own JSON-configured rules, then any
        persisted ``RealtimeChannelConfig`` records (Studio's real CRUD surface — see
        ``pawabase_server/db/models/realtime.py``), then one auto-rule per realtime Resource. An environment that
        has never used the persisted kind behaves exactly as before: this is additive, not a replacement.
        """
        from pawabase_server.db.models import PolicyDef, RealtimeChannelConfig

        state = await self.state(env)
        environment = state.environment
        realtime = dict((environment.settings or {}).get("realtime") or {})
        channels = list(realtime.get("channels") or [])
        channels.extend(
            row.describe()
            for row in await RealtimeChannelConfig.filter(environment_id=environment.id)
        )
        for resource in state.resources.values():
            if resource.realtime:
                # Anyone may subscribe while the resource can be read at all: the read policy is a row policy (``owner``, a
                # ``$record`` condition) that has no row to judge at subscription, so it is applied to each change instead, per
                # subscriber, before it is sent (see ``Realtime._resource_message``).
                operations = resource.operations or {}
                readable = any((operations.get(op) or {}).get("enabled") for op in ("get", "list"))
                channels.append(
                    {
                        "pattern": f"resource:{resource.name}",
                        "subscribe": "public" if readable else "service",
                        "publish": "service",
                        "presence": False,
                    }
                )
        policies = await PolicyDef.filter(environment_id=environment.id)
        return {
            "version": environment.version,
            "channels": channels,
            "allow_client_publish": realtime.get("allow_client_publish", True),
            "default_policy": realtime.get("default_policy", "authenticated"),
            "policies": {
                p.name: {"condition": p.condition, "description": p.description} for p in policies
            },
        }

    async def emit_event(
        self, env: str, name: str, payload: Any, *, actor: str | None = None
    ) -> str:
        """Publish a platform event for *env* by name, for parts of the server that hold no environment state."""
        async with tenancy.use_env(env):
            return await self.emit(await self.state(env), name, payload, actor=actor)

    async def queue_mail(
        self,
        env: str,
        *,
        to: list[str],
        subject: str = "",
        text: str | None = None,
        html: str | None = None,
        template: str | None = None,
        data: dict[str, Any] | None = None,
        source: str = "identity",
    ) -> str:
        """Queue a message through the environment's mail settings; delivery happens in the worker, never in the request."""
        from pawabase_server.automation.jobs.mail import SendMailJob

        await self.state(env)
        return await self.dispatch(
            SendMailJob,
            env=env,
            target=",".join(to),
            source=source,
            to=to,
            subject=subject,
            text=text,
            html=html,
            template=template,
            data=data or {},
        )


def _truncate(value: Any, limit: int = 4000) -> Any:
    text = json.dumps(value, default=str)
    if len(text) <= limit:
        return json.loads(text)
    return {"truncated": True, "preview": text[:limit]}


def json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))
