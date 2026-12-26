"""The history of queued work and running it again: the same addresses for functions and for webhooks."""

from __future__ import annotations

import time
from typing import Any

from sillo import HttpContext, Router, accepted

from functions.common.clock import now as this_moment
from functions.common.query import limit_of, number, span_of
from functions.container import managing
from functions.jobs import history
from functions.jobs.models import Replay, read_again


def register(r: Router, path: str, *, kind: str, tag: str, by: str) -> None:
    """The routes of one *kind* of run under *path*. *by* is what the query calls its target."""

    def only(ctx: HttpContext) -> dict[str, Any]:
        return {"target": ctx.query_params.get(by) or None, "trigger_id": number(ctx, "trigger")}

    @r.get(path, tags=[tag], summary="The latest runs, newest first. `before` continues after the last id")
    async def runs(ctx: HttpContext):
        f = managing(ctx)
        state = ctx.query_params.get("state") or None
        rows = await f.jobs.latest(limit=limit_of(ctx), before=number(ctx, "before"), kind=kind, state=state, **only(ctx))
        shown = [{key: value for key, value in history.view(row).items() if key != "body"} for row in rows]
        return {"data": shown, "waiting": await f.jobs.waiting(kind)}

    @r.get(f"{path}/timeline", tags=[tag], summary="How many ran and failed over the last `hours`")
    async def over_time(ctx: HttpContext):
        f = managing(ctx)
        since, step = span_of(ctx)
        return {"step": step, "data": await history.timeline(f, kind, since, step, **only(ctx))}

    @r.post(
        f"{path}/replay",
        tags=[tag],
        request_model=Replay,
        summary="Run several again: those with these ids, or all that failed lately",
    )
    async def many(ctx: HttpContext, payload: Replay):
        return accepted({"count": await history.replay(managing(ctx), kind, payload)})

    @r.get(f"{path}/{{id:int}}", tags=[tag], summary="One run with every try")
    async def one(ctx: HttpContext, id: int):
        f = managing(ctx)
        row = await history.details(f, id, kind)
        if row is None:
            raise history.no_run()
        if row["received_id"] and row["body"] is None:  # what a webhook brought is kept with the message
            row["body"] = ((await f.incoming.message(row["received_id"])) or {}).get("data")
        return row

    @r.post(f"{path}/{{id:int}}/again", tags=[tag], summary="Run it again as a new run, as it was or with other data")
    async def again(ctx: HttpContext, id: int):
        return accepted({"id": await history.run_again(managing(ctx), id, kind, await read_again(ctx))})

    @r.post(f"{path}/{{id:int}}/now", tags=[tag], summary="Try a waiting one now instead of later")
    async def now(ctx: HttpContext, id: int):
        await history.change_waiting(managing(ctx), id, kind, due=time.time())
        return accepted({"id": id})

    @r.post(f"{path}/{{id:int}}/stop", tags=[tag], summary="Do not try a waiting one any more")
    async def stop(ctx: HttpContext, id: int):
        await history.change_waiting(managing(ctx), id, kind, state="stopped", finished_at=this_moment())
        return accepted({"id": id})
