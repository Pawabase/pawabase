"""What every flowrun feature shares (the old ``Platform``): settings, the other services, the queue, events, and the instance's
definitions, loaded and cached (the old ``platform.state()``)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from gatekit import EventBus, GateSettings, Kit
from redis.asyncio import Redis
from sillo import HttpContext
from tortoise.exceptions import IntegrityError
from tortoise.transactions import in_transaction
from gatekit.policy.engine import PolicyEngine

from flowrun.definitions.models import DefinitionVersion
from flowrun.endpoints.models import RouteDef
from flowrun.endpoints.mounted_code import load_mounted_code
from flowrun.events.envelope import PlatformEvent
from flowrun.events.models import EventLog, EventSubscription
from flowrun.events.processor import UNLOGGED_EVENTS, has_consumers
from flowrun.flows.ledger import RunLedger
from flowrun.flows.models import Flow
from flowrun.hooks.models import InboundHook, WebhookEndpoint
from flowrun.jobs.models import JobRun
from flowrun.jobs.queue import JobQueue
from flowrun.platform.clients import Services
from flowrun.platform.crypto.box import SecretBox
from flowrun.platform.http import truncate
from flowrun.platform.ids import new_ulid
from flowrun.platform.schemas import compile_schemas
from flowrun.schedules.models import Schedule
from flowrun.settings import Settings

STATE_KEY = "flowrun"
#: The platform queues every worker serves, in this order (``jobs/worker.py`` rotates the busy ones).
PLATFORM_QUEUES = ["events", "flows", "webhooks", "mail", "default"]
logger = logging.getLogger("flowrun")


@dataclass
class State:
    """The definitions that flowrun owns, and what it needs from the others (settings, schemas, policies)."""

    platform: Flowrun
    version: int
    engine: PolicyEngine
    settings: dict[str, Any] = field(default_factory=dict)
    flows: dict[str, Flow] = field(default_factory=dict)
    routes: list[RouteDef] = field(default_factory=list)
    subscriptions: list[EventSubscription] = field(default_factory=list)
    webhooks: list[WebhookEndpoint] = field(default_factory=list)
    inbound_hooks: dict[str, InboundHook] = field(default_factory=dict)
    schedules: list[Schedule] = field(default_factory=list)
    resources: dict[str, dict[str, Any]] = field(default_factory=dict)
    schemas: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    compiled_schemas: dict[str, Any] = field(default_factory=dict)
    schema_problems: list[str] = field(default_factory=list)
    loaded_at: float = field(default_factory=time.monotonic)
    #: When the definitions' version was last compared with the database; it is asked about once a second, not on every use.
    checked_at: float = field(default_factory=time.monotonic)
    _app: Any = None
    _triggers: list[tuple[str, str, str, dict[str, Any]]] | None = None

    @property
    def event_triggers(self) -> list[tuple[str, str, str, dict[str, Any]]]:
        """``(flow, node, block, configuration)`` of every trigger an event can start: found once, then only matched for each event."""
        if self._triggers is None:
            self._triggers = [
                (flow.name, node["id"], data.get("block"), data.get("config") or {})
                for flow in self.flows.values()
                if flow.enabled
                for node in flow.definition.get("nodes", [])
                if (data := node.get("data") or {}).get("block") in ("trigger.event", "trigger.realtime", "trigger.resource")
            ]
        return self._triggers

    @property
    def project_id(self) -> str:
        return self.platform.settings.project_ref

    def limit(self, name: str) -> int | None:
        """The plan's allowance for *name*, from ``project_limits`` in the registry's settings. Absent or 0: no limit."""
        value = (self.settings.get("project_limits") or {}).get(name)
        return int(value) if value else None

    async def secret(self, name: str) -> str | None:
        return await self.platform.services.secret(name)

    async def compiled(self) -> Any:
        """The custom routes as a Sillo application (see ``endpoints/compile.py``)."""
        if self._app is None:
            from flowrun.endpoints.compile import (
                compile_app,  # cycle: compile reads this module's State
            )
            from flowrun.endpoints.mounted_code import (
                forget_mounted_code,
                load_mounted_code,
            )

            forget_mounted_code()
            self.platform.code = load_mounted_code(self.platform.settings.code_path)
            self._app = compile_app(self)
        return self._app


#: On an event flowrun published itself: its flows and webhooks already have it.
ROUTED = "routed"


class Flowrun:
    def __init__(self, settings: Settings, *, kit: Kit | None = None, redis: Redis | None = None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.redis = redis if redis is not None else (Redis.from_url(settings.redis_url, decode_responses=True) if settings.redis_url else None)
        self.kit = kit or Kit(GateSettings(settings.idhub_url, settings.service_key, database_url=settings.database_url), redis=self.redis)
        self.box = SecretBox(settings.secret)
        self.events = EventBus("flowrun", self.redis)
        self.services = Services(settings, transport=transport, data=getattr(settings, "_data", None))
        #: Outbound calls flows and webhooks make to the world. Tests swap the transport.
        self.outbound = httpx.AsyncClient(timeout=30, follow_redirects=False)
        self.queue = JobQueue()
        self.ledger = RunLedger(self, settings.run_record_delay)
        self.db: Any = None
        self.app: Any = None
        self.code = load_mounted_code(settings.code_path)
        self._state: State | None = None
        self._memory_cache: dict[str, tuple[float, Any]] = {}
        self._event_locks: dict[str, asyncio.Lock] = {}
        #: Events nobody consumes, waiting to be recorded for Studio's inspector in one insert.
        self._unconsumed: list[PlatformEvent] = []
        self._unconsumed_flush: asyncio.Task[None] | None = None

    def event_lock(self, event_id: str) -> asyncio.Lock:
        """One router at a time for an event, so a stream delivery and the local dispatch cannot both run its consumers."""
        lock = self._event_locks.get(event_id)
        if lock is None:
            lock = asyncio.Lock()
            self._event_locks[event_id] = lock
        return lock

    async def intake(self, event: dict[str, Any]) -> None:
        """Take in one event: queue its routing only when something consumes it, otherwise just record it (in batches).

        Every service publishes every table change, sign-in and counter here; most have no flow, subscription or webhook, and a queued job
        plus two writes for each of them once buried the events that did matter.
        """
        envelope = PlatformEvent.from_dict(event)
        payload = envelope.payload if isinstance(envelope.payload, dict) else {}
        if payload.get("resource") and payload.get("events") is False:
            return  # tablo said this change is for realtime, not for flows
        state = await self.state()
        if has_consumers(state, envelope):
            from flowrun.jobs.events import (
                ProcessEventJob,  # cycle: the job runs the processor, which uses this module
            )

            # The stream delivers at least once, perhaps to two processes: the key makes it one job.
            await self.dispatch(ProcessEventJob, target=envelope.name, source="event", dedupe_key=f"event:{envelope.id}", event=event)
            return
        if envelope.name in UNLOGGED_EVENTS:
            return
        self._unconsumed.append(envelope)
        if len(self._unconsumed) >= 200:
            await self.flush_unconsumed()
        elif self._unconsumed_flush is None or self._unconsumed_flush.done():
            self._unconsumed_flush = asyncio.create_task(self._flush_soon())

    async def _flush_soon(self) -> None:
        await asyncio.sleep(0.5)
        await self.flush_unconsumed()

    async def flush_unconsumed(self) -> None:
        batch, self._unconsumed = self._unconsumed, []
        if not batch:
            return
        now = datetime.now(UTC)
        rows = [
            EventLog(
                event_id=e.id, name=e.name, source=e.source, actor=e.actor, payload=e.payload,
                request_id=e.request_id, occurred_at=e.occurred_at, consumers=[], routed_at=now,
            )
            for e in batch
        ]
        try:
            await self.in_db(lambda: EventLog.bulk_create(rows, ignore_conflicts=True))
        except Exception as exc:  # noqa: BLE001 - a record nobody consumes is not worth failing for
            logger.warning("%d unconsumed events were not recorded: %s", len(rows), exc)

    async def in_db(self, work: Callable[[], Awaitable[Any]]) -> Any:
        return await self.db.ensure_context(None, work)

    async def close(self) -> None:
        await self.flush_unconsumed()
        await self.ledger.flush()
        await self.services.close()
        await self.outbound.aclose()
        await self.kit.close()
        if self.redis is not None:
            await self.redis.aclose()

    # ── definitions ──────────────────────────────────────────────────────

    async def changed(self) -> None:
        """Note that the definitions changed, so every process loads them again."""
        updated = await DefinitionVersion.all().update(version=int(time.time() * 1000))
        if not updated:
            try:
                await DefinitionVersion.create(version=int(time.time() * 1000))
            except IntegrityError:
                pass
        self._state = None

    def forget(self) -> None:
        self._state = None

    async def state(self) -> State:
        held = self._state
        if held is not None and time.monotonic() - held.checked_at < 1.0:
            return held  # the version was read less than a second ago; events and requests by the hundred do not each ask again
        row = await DefinitionVersion.first()
        version = row.version if row else 0
        if held is not None and held.version == version and time.monotonic() - held.loaded_at < self.settings.remote_ttl:
            held.checked_at = time.monotonic()
            return held
        try:
            engine = await self.kit.engine()
        except Exception as exc:  # noqa: BLE001 - idhub away and never read: policies by name are refused, inline ones still work
            logger.warning("policies could not be read: %s", exc)
            engine = PolicyEngine({})
        state = State(self, version, engine)
        try:
            found = await self.services.project()
        except Exception:  # noqa: BLE001
            found = None
        state.settings = dict((found or {}).get("settings") or {})
        state.flows = {flow.name: flow for flow in await Flow.all()}
        state.routes = list(await RouteDef.filter(enabled=True))
        state.subscriptions = list(await EventSubscription.filter(enabled=True))
        state.webhooks = list(await WebhookEndpoint.all())
        state.inbound_hooks = {hook.slug: hook for hook in await InboundHook.all()}
        state.schedules = list(await Schedule.all())
        try:
            state.resources = {item["name"]: item for item in await self.services.resources()}
            state.schemas = await self.services.schemas()
            problems: list[str] = []
            state.compiled_schemas = compile_schemas(state.schemas, problems=problems)
            state.schema_problems = problems
        except Exception as exc:  # noqa: BLE001 - routes without schemas still serve
            logger.debug("tables and schemas could not be read: %s", exc)
        self._state = state
        return state

    async def state_for(self, context: Any) -> State:
        return await self.state()

    # ── jobs, events, realtime ───────────────────────────────────────────

    async def dispatch(self, job: Any, *, queue: str | None = None, delay: float = 0, target: str = "", source: str = "api",
                       request_id: str | None = None, dedupe_key: str | None = None, **params: Any) -> str:
        """Queue *job* (a ``PawabaseJob`` class) with *params*, recorded in ``pb_job_runs``. With *dedupe_key*, once."""
        name = queue or job.queue
        job_id = params.pop("_id", None) or new_ulid()
        record = params.get("_record")
        if request_id:
            params["request_id"] = request_id
        if record is None and dedupe_key:
            held = await JobRun.get_or_none(dedupe_key=dedupe_key)
            if held is not None:
                return held.id
        describe = {
            "target": str(target or "")[:255], "source": source, "request_id": request_id,
            "max_attempts": int(params.get("max_attempts") or job.tries), "payload": truncate(params), "dedupe_key": dedupe_key,
            "available_at": datetime.now(UTC) + timedelta(seconds=float(delay or 0)) if delay else None,
        }
        new = {"queue": name, "job": job.__name__, "status": "delayed" if delay else "queued"}
        if dedupe_key and record is None:
            # The run's unique key decides who queues the work, so it is written first and both are kept or neither: two processes
            # asking at the same moment would otherwise each have queued a job before either noticed the other.
            try:
                async with in_transaction() as db:
                    await JobRun.create(id=job_id, using_db=db, **new, **describe)
                    await self.queue.push(name, job=job.__name__, params=params, delay=delay, id=job_id, using=db)
            except IntegrityError:
                held = await JobRun.get_or_none(dedupe_key=dedupe_key)
                if held is None:
                    raise
                return held.id
            if not delay:
                self.queue.pushed.set()  # again: a worker woken inside the transaction could not see the job yet
            return job_id
        pushed = await self.queue.push(name, job=job.__name__, params=params, delay=delay, id=job_id)
        if record is not None:
            return pushed
        try:
            await JobRun.create(id=pushed, **new, **describe)
        except IntegrityError:
            # A worker picked the job up and recorded it first; keep its status and add what only the dispatcher knows.
            await JobRun.filter(id=pushed).update(**describe)
        return pushed

    async def emit(self, state: State, name: str, payload: Any, *, actor: str | None = None, request_id: str | None = None) -> str:
        return await self.emit_event(name, payload, actor=actor, request_id=request_id)

    async def emit_event(self, name: str, payload: Any, *, actor: str | None = None, request_id: str | None = None) -> str:
        """Route an event to the flows and webhooks that want it, then publish it on the instance's stream for the other services.

        Flowrun reads that stream too, so what is routed here says so (:data:`ROUTED`) and is not routed again. One that could not be is
        published without the mark, and the reader tries it."""
        data = payload if isinstance(payload, dict) else {"value": payload}
        event = self.events.make(name, data, actor=actor)
        if request_id:
            event["request_id"] = request_id
        try:
            await self.intake(event)
            event[ROUTED] = True
        except Exception as exc:  # noqa: BLE001
            if self.redis is None:
                raise
            logger.warning("%s could not be routed yet: %s", name, exc)
        await self.events.send(event)
        return event["id"]

    async def publish(self, state: State, channel: str, event: str, payload: Any) -> dict[str, Any]:
        return await self.services.publish(channel, event, payload)

    # ── cache (flows' cache blocks and cached routes) ────────────────────

    def cache_key(self, state: State, key: str) -> str:
        return f"flowrun:cache:{key}"

    async def cache_get(self, state: State, key: str) -> Any:
        full = self.cache_key(state, key)
        if self.redis is None:
            held = self._memory_cache.get(full)
            return held[1] if held and held[0] > time.time() else None
        raw = await self.redis.get(full)
        return None if raw is None else json.loads(raw)

    async def cache_set(self, state: State, key: str, value: Any, *, ttl: int | None = None, tags: list[str] | None = None) -> None:
        full = self.cache_key(state, key)
        ttl = int(ttl or 300)
        if self.redis is None:
            self._memory_cache[full] = (time.time() + ttl, value)
            for tag in tags or []:
                self._memory_cache.setdefault(f"tag:{tag}", (float("inf"), set()))[1].add(full)
            return
        await self.redis.set(full, json.dumps(value, default=str), ex=ttl)
        for tag in tags or []:
            await self.redis.sadd(f"flowrun:tag:{tag}", full)

    async def cache_delete(self, state: State, key: str) -> bool:
        full = self.cache_key(state, key)
        if self.redis is None:
            return self._memory_cache.pop(full, None) is not None
        return bool(await self.redis.delete(full))

    async def cache_invalidate(self, state: State, tags: list[str]) -> int:
        removed = 0
        for tag in tags:
            if self.redis is None:
                for full in self._memory_cache.pop(f"tag:{tag}", (0, set()))[1]:
                    removed += self._memory_cache.pop(full, None) is not None
                continue
            members = await self.redis.smembers(f"flowrun:tag:{tag}")
            if members:
                removed += await self.redis.delete(*members)
            await self.redis.delete(f"flowrun:tag:{tag}")
        return removed


def flowrun_of(ctx: HttpContext) -> Flowrun:
    held = ctx.base_app.state.get(STATE_KEY) if hasattr(ctx.base_app.state, "get") else None
    if held is not None:
        return held
    try:
        return ctx.base_app.state[STATE_KEY]
    except Exception:
        state = ctx.base_app.state.get("state") if hasattr(ctx.base_app.state, "get") else ctx.base_app.state["state"]
        return state.platform
