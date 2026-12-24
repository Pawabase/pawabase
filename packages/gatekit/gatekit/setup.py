"""Putting the pieces on an app in the order they must run: telemetry, then the database context, then the gate, then routes."""

from __future__ import annotations

import json
import logging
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

REQUESTS = "pawabase:requests"
#: Reads that are the instance looking at itself, not requests anyone made.
UNRECORDED = ("/healthz", "/internal/", "/.well-known/")
logger = logging.getLogger("gatekit")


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

    async def to_control(item: RequestRecord) -> None:
        if redis is None or item.path.startswith(UNRECORDED):
            return
        await redis.xadd(REQUESTS, {"request": json.dumps(item.to_dict(), default=str)}, maxlen=50_000, approximate=True)

    telemetry.add_sink(to_control)
    if (shipper := ship(app, service)) is not None:
        telemetry.add_sink(shipper.trace)
    return database
