"""``/webhooks/v1/manage/incoming-webhooks`` and ``/received-webhooks``: who may send here, and what came."""

from __future__ import annotations

from typing import Any

from sillo import HttpContext, Router, accepted, created, no_content

from functions.common.clock import hours_ago
from functions.common.errors import not_found, refuse
from functions.common.query import limit_of, number, span_of
from functions.container import Functions, managing
from functions.jobs import history
from functions.jobs.models import read_again
from functions.store.database import Row
from functions.webhooks.incoming.models import ChangeSource, NewSource, ReplayReceived
from functions.webhooks.incoming.verify import UNSIGNED
from functions.webhooks.names import HEADER, view


async def check(f: Functions, kind: str, options: dict[str, Any], function: str | None, *, secret: bool) -> None:
    if kind in ("hmac", "token") and not HEADER.match(options["header"]):
        raise refuse(f"Say which header the {'signature' if kind == 'hmac' else 'token'} is in.", "header_needed")
    if options["id_header"] and not HEADER.match(options["id_header"]):
        raise refuse("The header with the message's id is not a header name.", "invalid_header")
    if kind not in UNSIGNED and not secret:
        raise refuse("Give the secret the sender signs with.", "secret_needed")
    if function and await f.definitions.get(function) is None:
        raise refuse(f"There is no function called {function}.", "no_function")


async def find(f: Functions, name: str) -> Row:
    source = await f.incoming.source(name)
    if source is None:
        raise not_found(f"No webhook called {name} is received here.")
    return source


def shown(f: Functions, source: Row) -> Row:
    return {**view(source), "has_secret": bool(f.incoming.secret(source)), "url": f"{f.settings.address}/webhooks/v1/{source['name']}"}


def register(r: Router) -> None:
    @r.get("/incoming-webhooks", tags=["webhooks"], summary="Addresses other services send to, with their last day")
    async def sources(ctx: HttpContext):
        f = managing(ctx)
        return {"data": [shown(f, source) for source in await f.incoming.sources()]}

    @r.post(
        "/incoming-webhooks",
        tags=["webhooks"],
        request_model=NewSource,
        summary="Make an address another service can send to. It needs its secret once it is on",
    )
    async def new_source(ctx: HttpContext, payload: NewSource):
        f, options = managing(ctx), payload.options.model_dump()
        if await f.incoming.source(payload.name) is not None:
            raise refuse(f"The name {payload.name} is taken.", "taken", 409)
        await check(f, payload.kind, options, payload.function, secret=bool(payload.secret) or not payload.enabled)
        await f.incoming.save_source(
            payload.name,
            kind=payload.kind,
            secret=payload.secret or "",
            options=options,
            function=payload.function or None,
            enabled=payload.enabled,
        )
        return created(shown(f, await find(f, payload.name)))

    @r.get("/incoming-webhooks/{name}", tags=["webhooks"], summary="One address")
    async def one_source(ctx: HttpContext, name: str):
        f = managing(ctx)
        return shown(f, await find(f, name))

    @r.patch(
        "/incoming-webhooks/{name}",
        tags=["webhooks"],
        request_model=ChangeSource,
        summary="Change who sends to it, its secret, or what it runs",
    )
    async def change_source(ctx: HttpContext, name: str, payload: ChangeSource):
        f = managing(ctx)
        before, asked = await find(f, name), payload.model_dump(exclude_unset=True)
        kind = payload.kind or before["kind"]
        enabled = before["enabled"] if payload.enabled is None else payload.enabled
        options = before["options"] if payload.options is None else payload.options.model_dump()
        function = (asked["function"] or None) if "function" in asked else before["function"]
        if payload.enabled or payload.options is not None or "function" in asked or "kind" in asked:
            has_secret = bool(payload.secret or f.incoming.secret(before))
            await check(f, kind, options, asked.get("function"), secret=has_secret or not enabled)
        secret = payload.secret or None
        await f.incoming.save_source(name, kind=kind, secret=secret, options=options, function=function, enabled=enabled)
        return shown(f, await find(f, name))

    @r.delete("/incoming-webhooks/{name}", tags=["webhooks"], summary="Delete an address and what it received")
    async def remove_source(ctx: HttpContext, name: str):
        await managing(ctx).incoming.delete_source(name)
        return no_content()

    # ── what came ──

    @r.get("/received-webhooks", tags=["webhooks"], summary="What came in, newest first, and how its function did")
    async def received(ctx: HttpContext):
        f, query = managing(ctx), ctx.query_params
        source, result = query.get("source") or None, query.get("result") or None
        return {"data": await f.incoming.received(limit=limit_of(ctx), source=source, result=result, before=number(ctx, "before"))}

    @r.get("/received-webhooks/timeline", tags=["webhooks"], summary="How many came in, and were refused or failed, over the last `hours`")
    async def received_over_time(ctx: HttpContext):
        f = managing(ctx)
        since, step = span_of(ctx)
        return {"step": step, "data": await f.incoming.timeline(ctx.query_params.get("source") or None, since, step)}

    @r.post(
        "/received-webhooks/replay",
        tags=["webhooks"],
        request_model=ReplayReceived,
        summary="Run the function with several messages again: these, or all that failed lately",
    )
    async def replay_received(ctx: HttpContext, payload: ReplayReceived):
        f = managing(ctx)
        count = await f.incoming.replay(payload.ids, payload.source, hours_ago(payload.hours))
        f.worker.wake()
        return accepted({"count": count})

    @r.get("/received-webhooks/{id:int}", tags=["webhooks"], summary="One message as it came, and every run of its function with it")
    async def message(ctx: HttpContext, id: int):
        f = managing(ctx)
        row = await f.incoming.message(id)
        if row is None:
            raise not_found("There is no such message. Only the latest are kept.")
        runs = [await history.details(f, job["id"], "function") for job in await f.jobs.latest(limit=20, received_id=id)]
        return {**{key: value for key, value in row.items() if key != "raw"}, "runs": [run for run in runs if run]}

    @r.post("/received-webhooks/{id:int}/again", tags=["webhooks"], summary="Run its function with it again, as it came or with other data")
    async def run_again(ctx: HttpContext, id: int):
        f, again = managing(ctx), await read_again(ctx)
        row = await f.incoming.message(id)
        if row is None or row["refused"]:
            raise not_found("There is no such message, or it was refused.")
        if row["state"] in ("waiting", "running"):
            raise refuse("It is still waiting or running.", "not_finished", 409)
        source = await find(f, row["source"])
        if not source["function"]:
            raise refuse("Choose a function for this webhook first.", "no_function", 409)
        made = await f.incoming.run_again(id, source, again.data)
        f.worker.wake()
        return accepted({"id": made})
