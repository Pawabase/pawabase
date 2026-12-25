"""Send a service's logs, request traces and health numbers to The log service (``POST /ingest/v1/logs``, ``/traces`` and ``/metrics``).

Off unless ``LOGS_URL``, ``LOGS_TOKEN`` and ``LOGS_PROJECT`` are all set, so a bare instance runs the same without it. Nothing here can slow
or break a request: records wait in a bounded queue (the oldest are dropped when it is full), and one background task posts them in batches and swallows
every failure. A trace is what one request did inside the service (spans, policy decision, error); the request log itself is written by the edge.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import resource
import threading
import time
from collections import deque
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import httpx
from sillo import SilloApp

from gatekit.telemetry import RequestRecord, current_caller, current_request_id
from gatekit.together import current_service

#: Loggers whose records must never be shipped (shipping them would log about shipping).
MUTE = ("httpx", "httpcore", "gatekit.ship")
QUEUE = 5_000
BATCH = 500
#: A trace larger than this (a request that ran hundreds of queries) keeps its summary and loses its notes.
MAX_TRACE = 64_000
UNTRACED = ("/healthz", "/internal/", "/.well-known/")
FLUSH_SECONDS = 2.0
#: Batches of one kind sent per flush, so a burst catches up without one flush running for ever.
MAX_POSTS = 5
METRICS_SECONDS = 30.0
#: What the container is allowed (cgroup v2): name, file, divisor to the unit the name says.
CGROUP = (("memory_limit_mb", "/sys/fs/cgroup/memory.max", 1048576), ("memory_container_mb", "/sys/fs/cgroup/memory.current", 1048576))
logger = logging.getLogger("gatekit.ship")


def resource_mb() -> float:
    """This process's resident memory in megabytes (the current one from ``/proc``, else the peak)."""
    try:
        with open("/proc/self/statm") as handle:
            return int(handle.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1048576
    except (OSError, ValueError, IndexError):
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak / 1048576 if os.uname().sysname == "Darwin" else peak / 1024


#: The running shipper of each service in this process (one, unless several share it), so any code can record an action without being handed it.
#: Empty when shipping is off.
_active: dict[str, Shipper] = {}
#: "Work out who from the request being served" (as opposed to ``None``, which says nobody).
INFER: Any = object()
#: A statement gets a log line of its own when it took this long or failed; the others are only counted (each is still a step of its request's trace).
SLOW_QUERY_MS = 50.0
#: Most queries one request records as actions, and how much of a statement is kept.
MAX_QUERIES = 100
MAX_SQL = 1_000


def action(name: str, message: str = "", /, *, user_id: Any = INFER, role: Any = INFER, level: str = "info", **fields: Any) -> None:
    """Record that something was done, with who did it: ``action("auth.login", "Signed in", user_id=str(user.id), method="password")``.

    Kept for as long as logs are, shown in Logs next to requests, and searchable by ``action:`` and ``user:``. With no ``user_id`` the caller of the
    request being served is used; pass ``user_id=None`` for something done by nobody signed in (a failed sign-in). Does nothing when shipping is off.
    """
    if (shipper := _active.get(current_service())) is not None:
        shipper.act(name, message, user_id, role, level, fields)


def measure(name: str, value: float) -> None:
    """Send one number of the running service, to be read over time under *name* (``GET /v1/metrics?name=…``). Does nothing when shipping is off."""
    if (shipper := _active.get(current_service())) is not None:
        shipper.measure(name, value)


class Shipper(logging.Handler):
    """A logging handler that queues records, plus the loop that posts them and a heartbeat of metrics."""

    def __init__(self, *, url: str, token: str, project: str, service: str, level: int = logging.WARNING) -> None:
        super().__init__(level)
        self.url, self.project, self.service = url.rstrip("/"), project, service
        self.owner = current_service()
        self.headers = {"authorization": f"Bearer {token}", "content-type": "application/json"}
        self.logs: deque[dict[str, Any]] = deque(maxlen=QUEUE)
        self.metrics: deque[dict[str, Any]] = deque(maxlen=QUEUE)
        self.traces: deque[str] = deque(maxlen=QUEUE)  # already JSON
        self.queries, self.query_ms = 0, 0.0  # run since the last heartbeat
        self.tasks: list[asyncio.Task] = []
        self.client: httpx.AsyncClient | None = None
        self.failing = False

    def emit(self, record: logging.LogRecord) -> None:
        if record.name.startswith(MUTE) or current_service() != self.owner:  # another service of this process sends its own
            return
        try:
            message = record.getMessage()
            if record.exc_info:
                message += "\n" + self.format(record).split("\n", 1)[-1]
            event: dict[str, Any] = {"ts": datetime.fromtimestamp(record.created, UTC).isoformat(), "level": record.levelname.lower(), "message": message[:8000]}
            if record.name:
                event["fields"] = {"logger": record.name}
            if request_id := current_request_id():
                event["request_id"] = request_id
            event["user_id"], event["role"] = current_caller()
            self.logs.append(event)
        except Exception:  # noqa: BLE001 - a logging handler never raises
            self.handleError(record)

    def act(self, name: str, message: str, user_id: Any, role: Any, level: str, fields: dict[str, Any]) -> None:
        caller, kind = current_caller()
        event: dict[str, Any] = {"ts": datetime.now(UTC).isoformat(), "level": level, "message": (message or name)[:8000], "action": name[:120], "user_id": caller if user_id is INFER else user_id, "role": kind if role is INFER else role}
        if fields:
            event["fields"] = fields
        if request_id := current_request_id():
            event["request_id"] = request_id
        self.logs.append(event)

    async def trace(self, item: RequestRecord) -> None:
        """A telemetry sink: queue what one request did, and each slow or failed database statement as an action by whoever made it."""
        if item.path.startswith(UNTRACED) or not item.request_id:
            return
        ran = [s for s in item.notes.get("spans", ()) if s.get("kind") == "db"]
        self.queries += len(ran)
        self.query_ms += sum(s.get("duration_ms") or 0 for s in ran)
        for step in [s for s in ran if s.get("status") == "error" or (s.get("duration_ms") or 0) >= SLOW_QUERY_MS][:MAX_QUERIES]:
            failed = step.get("status") == "error"
            self.logs.append({"ts": item.started_at, "level": "error" if failed else "info", "message": str(step.get("name") or "")[:MAX_SQL], "action": "db.query", "user_id": item.user, "role": item.role, "request_id": item.request_id,
                              "fields": {"service": item.service, "duration_ms": step.get("duration_ms"), "op": (step.get("attrs") or {}).get("op"), "rows": (step.get("attrs") or {}).get("rows"), **({"error": step["attrs"]["error"]} if failed else {})}})  # fmt: skip
        body = json.dumps(item.to_dict(), default=str)
        self.traces.append(body if len(body) <= MAX_TRACE else json.dumps(item.to_dict() | {"notes": {"dropped": "too large"}}, default=str))

    def measure(self, name: str, value: float) -> None:
        self.metrics.append({"ts": datetime.now(UTC).isoformat(), "name": name, "value": float(value)})

    def count_queries(self) -> None:
        if self.queries:
            self.measure("db_queries", self.queries)
            self.measure("db_query_ms", self.query_ms)
            self.queries, self.query_ms = 0, 0.0

    async def post(self, path: str, key: str, queue: deque[Any]) -> None:
        batch = [queue.popleft() for _ in range(min(BATCH, len(queue)))]
        if not batch or self.client is None:
            return
        try:
            entries = ",".join(entry if isinstance(entry, str) else json.dumps(entry, default=str) for entry in batch)
            body = f'{{"project":{json.dumps(self.project)},"source":{json.dumps(self.service)},"{key}":[{entries}]}}'
            answer = await self.client.post(f"{self.url}/ingest/v1/{path}", content=body, headers=self.headers)
            problem = f"it answered {answer.status_code}" if answer.status_code >= 400 else ""
        except Exception as exc:  # noqa: BLE001 - The log service being away must not matter here; the batch is dropped
            problem = type(exc).__name__
        if problem and not self.failing:  # said once, in this service's own log, until it works again
            logger.warning("The log service at %s is not taking what this service sends (%s); it is dropped until it does", self.url, problem)
        self.failing = bool(problem)

    async def ship(self) -> None:
        for path, key, queue in (("logs", "events", self.logs), ("traces", "traces", self.traces), ("metrics", "metrics", self.metrics)):
            for _ in range(MAX_POSTS):
                if not queue:
                    break
                await self.post(path, key, queue)

    async def flush_loop(self) -> None:
        while True:
            await asyncio.sleep(FLUSH_SECONDS)
            await self.ship()

    def sample(self, cpu_before: float, wall_before: float, lag_ms: float) -> tuple[float, float]:
        """Process numbers for Compute: CPU share, memory, threads, open files, running tasks and how late the event loop woke."""
        cpu, wall = time.process_time(), time.monotonic()
        self.measure("cpu_percent", 100 * (cpu - cpu_before) / max(wall - wall_before, 1e-6))
        self.measure("memory_mb", resource_mb())
        self.measure("threads", threading.active_count())
        self.measure("tasks", len(asyncio.all_tasks()))
        self.measure("loop_lag_ms", lag_ms)
        with contextlib.suppress(OSError):
            self.measure("open_files", len(os.listdir("/proc/self/fd")))
        for name, path, scale in CGROUP:
            with contextlib.suppress(OSError, ValueError):
                with open(path) as handle:
                    text = handle.read().strip()
                if text != "max":
                    self.measure(name, int(text) / scale)
        return cpu, wall

    async def heartbeat(self) -> None:
        """``up`` and the process numbers, twice a minute: how a service that stopped is noticed, and what a running one costs."""
        cpu, wall = time.process_time(), time.monotonic()
        while True:
            started = time.monotonic()
            await asyncio.sleep(METRICS_SECONDS)
            lag = max(0.0, time.monotonic() - started - METRICS_SECONDS) * 1000
            self.measure("up", 1)
            self.count_queries()
            if not self.owner:  # what a shared process costs is reported once, by the process
                cpu, wall = self.sample(cpu, wall, lag)

    async def start(self) -> None:
        self.client = httpx.AsyncClient(timeout=3.0)
        _active[self.owner] = self
        self.tasks = [asyncio.create_task(self.flush_loop()), asyncio.create_task(self.heartbeat())]
        self.measure("up", 1)

    async def stop(self) -> None:
        for task in self.tasks:
            task.cancel()
        for task in self.tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self.count_queries()
        await self.ship()
        if self.client:
            await self.client.aclose()
        if _active.get(self.owner) is self:
            del _active[self.owner]
        logging.getLogger().removeHandler(self)


def shipper_for(service: str, env: Mapping[str, str]) -> Shipper | None:
    url, token, project = env.get("LOGS_URL", ""), env.get("LOGS_TOKEN", ""), env.get("LOGS_PROJECT", "")
    if not (url and token and project):
        return None
    level = getattr(logging, env.get("LOGS_LEVEL", "WARNING").upper(), logging.WARNING)
    return Shipper(url=url, token=token, project=project, service=service, level=level)


def install(app: SilloApp, service: str, env: Mapping[str, str] | None = None) -> Shipper | None:
    """Start shipping this service's warnings and errors (``LOGS_LEVEL`` changes the level) and heartbeat, when it is configured."""
    shipper = shipper_for(service, os.environ if env is None else env)
    if shipper is None:
        return None
    logging.getLogger().addHandler(shipper)
    app.on_startup(shipper.start)
    app.on_shutdown(shipper.stop)
    return shipper
