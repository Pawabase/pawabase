"""Putting the pieces on an app in the order they must run: telemetry, then the database context, then the gate, then routes."""

from __future__ import annotations

import json
import logging
from typing import Any

from redis.asyncio import Redis
from sillo import SilloApp

from gatekit.errors import install_errors
from gatekit.kit import Kit
from gatekit.middleware import GateMiddleware
from gatekit.telemetry import RequestRecord, Telemetry

REQUESTS = "pawabase:requests"
#: Reads that are the instance looking at itself, not requests anyone made.
UNRECORDED = ("/healthz", "/internal/", "/.well-known/")
logger = logging.getLogger("gatekit")


def wire(app: SilloApp, *, service: str, kit: Kit, redis: Redis | None = None, record: Any = None) -> Any:
    """Install gate, database (*record*, a ``sillo.record.Record``), errors and telemetry. Returns the database manager, if any."""
    app.use(GateMiddleware, kit=kit)  # the last middleware registered is the outermost
    database = app.install(record) if record is not None else None
    install_errors(app)
    telemetry = Telemetry(service).install(app)

    async def to_control(item: RequestRecord) -> None:
        if redis is None or item.path.startswith(UNRECORDED):
            return
        await redis.xadd(REQUESTS, {"request": json.dumps(item.to_dict(), default=str)}, maxlen=50_000, approximate=True)

    telemetry.add_sink(to_control)
    return database
