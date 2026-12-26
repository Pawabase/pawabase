"""``/functions/v1/manage/triggers``: what starts functions, and running a schedule by hand."""

from __future__ import annotations

import time

from sillo import HttpContext, Router, accepted, created, no_content

from functions.common.errors import no_function, not_found, refuse
from functions.container import Functions, managing
from functions.jobs.models import read_again
from functions.store.database import Row
from functions.triggers.models import ChangeTrigger, NewTrigger
from functions.triggers.schedule import next_time, upcoming


async def find(f: Functions, id_: int) -> Row:
    trigger = await f.triggers.get(id_)
    if trigger is None:
        raise not_found("There is no such trigger.")
    return trigger


def changed(before: Row, payload: ChangeTrigger) -> Row:
    """*before* with what was sent, checked as a new one would be."""
    asked = payload.model_dump(exclude_unset=True)
    if asked.get("cron"):
        asked["every"] = None
    elif asked.get("every"):
        asked["cron"] = None
    wanted = {key: value for key, value in {**before, **asked}.items() if key in NewTrigger.model_fields}
    try:
        return {**before, **NewTrigger(**wanted).model_dump()}
    except ValueError as exc:
        raise refuse(str(exc.errors()[0]["msg"]).removeprefix("Value error, "), "invalid_trigger") from exc


def planned(trigger: Row) -> Row:
    """*trigger* with the time it runs next, when it is a schedule."""
    return {**trigger, "next_at": next_time(trigger, time.time()) if trigger["kind"] == "schedule" else None}


def register(r: Router) -> None:
    @r.get("/triggers", tags=["triggers"], summary="What starts functions: events and schedules")
    async def triggers(ctx: HttpContext):
        return {"data": await managing(ctx).triggers.all(ctx.query_params.get("function") or None)}

    @r.get("/triggers/{id:int}", tags=["triggers"], summary="One trigger, with the next times of a schedule")
    async def trigger(ctx: HttpContext, id: int):
        row = await find(managing(ctx), id)
        return {**row, "upcoming": upcoming(row)}

    @r.post(
        "/functions/{name}/triggers",
        tags=["triggers"],
        request_model=NewTrigger,
        summary="Start a function when something happens, or by the clock",
    )
    async def add(ctx: HttpContext, name: str, payload: NewTrigger):
        f = managing(ctx)
        if await f.definitions.get(name) is None:
            raise no_function(name)
        id_ = await f.triggers.add(planned({"function": name, **payload.model_dump()}))
        f.worker.wake()
        return created(await find(f, id_))

    @r.patch("/triggers/{id:int}", tags=["triggers"], request_model=ChangeTrigger, summary="Change a trigger, or turn it off")
    async def change(ctx: HttpContext, id: int, payload: ChangeTrigger):
        f = managing(ctx)
        await f.triggers.replace(id, planned(changed(await find(f, id), payload)))
        f.worker.wake()
        return await find(f, id)

    @r.delete("/triggers/{id:int}", tags=["triggers"], summary="Remove a trigger")
    async def remove(ctx: HttpContext, id: int):
        await managing(ctx).triggers.delete(id)
        return no_content()

    @r.post("/triggers/{id:int}/run", tags=["triggers"], summary="Run a schedule now, with its own data or other data")
    async def run_now(ctx: HttpContext, id: int):
        f, again = managing(ctx), await read_again(ctx)
        row = await find(f, id)
        if row["kind"] != "schedule":
            raise refuse("Only a schedule can be run by hand. Send its event instead.", "not_a_schedule", 409)
        body = again.data if again.changed else row["data"]
        job = {"kind": "function", "target": row["function"], "started_by": "schedule", "trigger_id": id, "by_hand": True, "body": body}
        return accepted({"id": await f.enqueue(job)})
