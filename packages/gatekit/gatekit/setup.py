"""Putting the pieces on an app in the order they must run: telemetry, then the database context, then the gate, then routes."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections import deque
from typing import Any

from redis.asyncio import Redis
from sillo import SilloApp

from gatekit.context import require_service
from gatekit.errors import install_errors
from gatekit.kit import Kit
from gatekit.middleware import GateMiddleware
from gatekit.public import open_routes
from gatekit.ship import install as ship
from gatekit.telemetry import RequestRecord, Telemetry
from gatekit.together import current_service
from gatekit.tune import settle

REQUESTS = "pawabase:requests"
#: Reads that are the instance looking at itself, not requests anyone made.
UNRECORDED = ("/healthz", "/internal/", "/.well-known/")
#: How long a finished request waits for others, so that a busy service sends many in one call to Redis.
GATHER_SECONDS = 0.1
logger = logging.getLogger("gatekit")


class ToControl:
    """A telemetry sink that puts requests on the stream control reads. It never makes a request wait, and drops the oldest when Redis is away."""

    def __init__(self, redis: Redis) -> None:
        self.redis = redis
        self.waiting: deque[str] = deque(maxlen=5_000)
        self.task: asyncio.Task[None] | None = None

    async def __call__(self, item: RequestRecord) -> None:
        if item.path.startswith(UNRECORDED):
            return
        self.waiting.append(json.dumps(item.to_dict() | {"notes": brief(item.notes)}, default=str))
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._gather())

    async def _gather(self) -> None:
        await asyncio.sleep(GATHER_SECONDS)
        await self.flush()

    async def flush(self) -> None:
        while self.waiting:
            batch = [self.waiting.popleft() for _ in range(min(500, len(self.waiting)))]
            try:
                async with self.redis.pipeline(transaction=False) as calls:
                    for text in batch:
                        calls.xadd(REQUESTS, {"request": text}, maxlen=50_000, approximate=True)
                    await calls.execute()
            except Exception as exc:  # noqa: BLE001 - the history of requests is not worth failing over
                logger.warning("could not send %s requests to control: %s", len(batch), exc)
                return

    async def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
        await self.flush()


def brief(notes: dict[str, Any]) -> dict[str, Any]:
    """*notes* without what the log service already keeps: of the HTTP part, control only needs the headers that say which country it came from."""
    if "http" not in notes:
        return notes
    headers = [pair for pair in notes["http"].get("request_headers") or [] if pair[0] == "x-forwarded-for" or "country" in pair[0]]
    kept = {name: value for name, value in notes.items() if name != "http"}
    return kept | {"http": {"request_headers": headers}} if headers else kept


def close_last(app: SilloApp, database: Any) -> Any:
    """Close *database* after everything else the app stops. It is installed first, so it would close first, and a task that writes something as it
    ends (a lease it gives back) would open it again with nothing left to close it: on SQLite that connection's thread keeps the process alive."""

    async def reorder() -> None:
        app.shutdown_handlers.remove(database.shutdown)
        app.shutdown_handlers.append(database.shutdown)

    app.on_startup(reorder)  # by then every other handler is registered
    return database


def wire(app: SilloApp, *, service: str, kit: Kit, redis: Redis | None = None, record: Any = None) -> Any:
    """Install gate, database (*record*, a ``sillo.record.Record``), errors and telemetry. Returns the database manager, if any."""
    app.use(GateMiddleware, kit=kit)  # the last middleware registered is the outermost
    database = close_last(app, app.install(record)) if record is not None else None
    install_errors(app)
    telemetry = Telemetry(service).install(app)

    @app.get("/internal/v1/open-routes", exclude_from_schema=True)
    async def listed(ctx):
        """The routes that may be called without a key, for the front to publish to the edge."""
        require_service(ctx)
        return {"routes": open_routes(app)}

    if redis is not None:
        to_control = ToControl(redis)
        telemetry.add_sink(to_control)
        app.on_shutdown(to_control.stop)
    if (shipper := ship(app, service)) is not None:
        telemetry.add_sink(shipper.trace)
    settle_when_started(app)
    return database


def settle_when_started(app: SilloApp) -> None:
    """Call :func:`~gatekit.tune.settle` once *app* has started, unless it shares its process: the process does it then, after the last one."""

    async def started() -> None:
        if not current_service():
            settle()

    app.on_startup(started)
