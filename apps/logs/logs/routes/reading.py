"""``/v1`` for Studio: numbers, search, traces, errors and the live tail. Needs a Studio token."""

from __future__ import annotations

import datetime as dt

from sillo import HttpContext, Router, sse
from sillo.exceptions import HTTPException

from logs.core import core_of
from logs.plan import AUDIENCE
from logs.read import observe, search, stats
from logs.routes.params import bad, body, integer, minutes, window

router = Router(prefix="/v1", tags=["read"])
ENGINES = ("postgres", "pgbouncer")
LIVE_SECONDS = 600  # a live tail ends with the token that opened it; Studio opens the next one


def who(ctx: HttpContext):
    """The core, once the caller has shown a valid Studio token."""
    core = core_of(ctx)
    core.auth.check(ctx)
    return core


async def span(core, ctx: HttpContext) -> int:
    """The period asked for, once the plan reaches that far back."""
    return await core.plan.reach(core.pool, minutes(ctx))


async def by(core, ctx: HttpContext) -> str:
    """What to group by. Who is calling is a part of its own."""
    found = ctx.query_params.get("by") or "route"
    if found in AUDIENCE:
        await core.plan.need(core.pool, "audience")
    return found


@router.get("/overview")
async def overview(ctx: HttpContext):
    core = who(ctx)
    return await stats.overview(core.pool, await span(core, ctx), ctx.query_params.get("service") or None, ctx.query_params.get("each") == "1")


@router.get("/breakdown")
async def breakdown(ctx: HttpContext):
    core = who(ctx)
    q = ctx.query_params
    try:
        return {"data": await stats.breakdown(core.pool, await span(core, ctx), await by(core, ctx), q.get("order") or "requests", integer(ctx, "limit", 25, 1, 300), q.get("service") or None)}
    except ValueError as exc:
        raise bad(str(exc)) from exc


@router.get("/breakdown/routes")
async def breakdown_routes(ctx: HttpContext):
    core = who(ctx)
    service = ctx.query_params.get("service")
    if not service:
        raise bad("say which service")
    return await stats.routes_over_time(core.pool, await span(core, ctx), service, integer(ctx, "limit", 200, 1, 300))


@router.get("/breakdown/one")
async def breakdown_one(ctx: HttpContext):
    core = who(ctx)
    try:
        return await stats.one(core.pool, await span(core, ctx), await by(core, ctx), ctx.query_params.get("name") or "")
    except ValueError as exc:
        raise bad(str(exc)) from exc


@router.get("/requests")
async def requests(ctx: HttpContext):
    core = who(ctx)
    q = ctx.query_params
    try:
        return await search.requests(core.pool, *window(ctx), q.get("q") or "", integer(ctx, "limit", 100, 1, 500), q.get("before"), q.get("facets") == "1")
    except search.BadSearch as exc:
        raise bad(str(exc)) from exc


@router.get("/logs")
async def logs(ctx: HttpContext):
    core = who(ctx)
    q = ctx.query_params
    try:
        return await search.logs(core.pool, *window(ctx), q.get("q") or "", integer(ctx, "limit", 100, 1, 500), q.get("before"))
    except search.BadSearch as exc:
        raise bad(str(exc)) from exc


@router.get("/stream")
async def stream(ctx: HttpContext):
    core = who(ctx)
    q = ctx.query_params
    try:
        return await search.stream(core.pool, *window(ctx), q.get("q") or "", integer(ctx, "limit", 100, 1, 500), q.get("before"))
    except search.BadSearch as exc:
        raise bad(str(exc)) from exc


@router.get("/stream/volume")
async def volume(ctx: HttpContext):
    core = who(ctx)
    try:
        return await search.volume(core.pool, *window(ctx), ctx.query_params.get("q") or "")
    except search.BadSearch as exc:
        raise bad(str(exc)) from exc


@router.get("/trace")
async def trace(ctx: HttpContext):
    core = who(ctx)
    await core.plan.need(core.pool, "tracing")
    found = await search.trace(core.pool, ctx.query_params.get("id") or "")
    if found is None:
        raise HTTPException(status_code=404, detail="Nothing is kept about that request. It may be older than this project's log retention.")
    return found


@router.get("/live")
async def live(ctx: HttpContext):
    core = who(ctx)

    async def events():
        loop_end = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=LIVE_SECONDS)
        with core.hub.watch() as queue:
            if queue is None:
                yield {"type": "full"}
                return
            yield {"type": "ready"}
            while dt.datetime.now(dt.UTC) < loop_end:
                yield await queue.get()

    return sse(events())


@router.get("/usage")
async def usage(ctx: HttpContext):
    core = who(ctx)
    return {"data": await stats.usage(core.pool, integer(ctx, "days", 30, 1, 400))}


@router.get("/compute")
async def compute(ctx: HttpContext):
    core = who(ctx)
    return await observe.compute(core.pool, await span(core, ctx))


@router.get("/slow-queries")
async def slow_queries(ctx: HttpContext):
    core = who(ctx)
    await core.plan.need(core.pool, "queries")
    return await observe.slow_queries(core.pool, await span(core, ctx), float(integer(ctx, "over", 100, 1, 600000)), integer(ctx, "limit", 50, 1, 300), ctx.query_params.get("service") or None)


@router.get("/metrics")
async def metrics(ctx: HttpContext):
    core = who(ctx)
    name = ctx.query_params.get("name")
    if ctx.query_params.get("service") in ENGINES:
        await core.plan.need(core.pool, "engines")
    if not name:
        return {"data": await observe.catalogue(core.pool)}
    return await observe.series(core.pool, name, ctx.query_params.get("service") or None, await span(core, ctx))


@router.get("/errors")
async def errors(ctx: HttpContext):
    core = who(ctx)
    return {"data": await search.errors(core.pool, ctx.query_params.get("status") or "open", window(ctx)[0], integer(ctx, "limit", 100, 1, 300))}


@router.patch("/errors/{group:int}")
async def error_update(ctx: HttpContext, group: int):
    core = who(ctx)
    status = (await body(ctx)).get("status")
    if status not in ("open", "resolved", "ignored"):
        raise bad("status must be open, resolved or ignored")
    if not await core.pool.fetchval("UPDATE error_groups SET status = $2, resolved_at = CASE WHEN $2 = 'resolved' THEN now() END WHERE id = $1 RETURNING id", group, status):
        raise HTTPException(status_code=404, detail="That error is not here any more")
    return {"ok": True}
