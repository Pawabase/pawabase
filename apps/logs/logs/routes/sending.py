"""``/ingest/v1``: what the instance's own services send (log lines, request traces, health numbers). Private network only: the front door does not route here."""

from __future__ import annotations

from typing import Any

from sillo import HttpContext, Router

from logs.collect import ingest
from logs.core import Core, core_of
from logs.routes.params import body

router = Router(prefix="/ingest/v1", tags=["ingest"])


async def read(ctx: HttpContext) -> tuple[Core, str, dict[str, Any]]:
    core, data = core_of(ctx), await body(ctx)
    core.auth.sender(ctx)
    return core, str(data.get("source") or "app")[:60], data


@router.post("/logs")
async def logs(ctx: HttpContext):
    core, source, data = await read(ctx)
    return {"accepted": await ingest.logs(core.pool, core.hub, source, ingest.items(data, "events"))}


@router.post("/traces")
async def traces(ctx: HttpContext):
    core, source, data = await read(ctx)
    return {"accepted": await ingest.traces(core.pool, source, ingest.items(data, "traces"))}


@router.post("/metrics")
async def metrics(ctx: HttpContext):
    core, source, data = await read(ctx)
    return {"accepted": await ingest.metrics(core.pool, source, ingest.items(data, "metrics"))}


@router.put("/plan")
async def plan(ctx: HttpContext):
    """What the project's plan lets it see. idhub sends it when the platform sets the plan."""
    core, data = core_of(ctx), await body(ctx)
    core.auth.sender(ctx)
    await core.plan.save(core.pool, data)
    return {"ok": True}
