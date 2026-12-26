"""Studio's side of what runs on its own: triggers and schedules, events and the work they start."""

from __future__ import annotations

import time
from typing import Any, Literal
from zoneinfo import ZoneInfo

from croniter import croniter
from gatekit import actor, manage
from gatekit.errors import PawabaseError
from pydantic import BaseModel, Field, model_validator
from sillo import HttpContext, Router, accepted, created, no_content

from functions.service import Functions, service_of
from functions.work import next_time

PATTERN = r"^[a-z*][a-zA-Z0-9_*.-]{0,127}$"


class NewTrigger(BaseModel):
    kind: Literal["event", "schedule"]
    #: The events that start it: ``orders.created``, or ``orders.*``.
    event: str | None = Field(default=None, pattern=PATTERN)
    #: When it runs: ``0 9 * * 1`` in *timezone*, or *every* so many seconds.
    cron: str | None = Field(default=None, max_length=100)
    every: int | None = Field(default=None, ge=60, le=31 * 24 * 3600)
    timezone: str = "UTC"
    #: What a scheduled run is given.
    data: Any = None
    enabled: bool = True

    @model_validator(mode="after")
    def _whole(self) -> NewTrigger:
        if self.kind == "event":
            if not self.event:
                raise ValueError("say which event starts it")
            return self
        if (self.cron is None) == (self.every is None):
            raise ValueError("send either cron or every")
        if self.cron is not None and (len(self.cron.split()) != 5 or not croniter.is_valid(self.cron)):
            raise ValueError("that is not a cron expression: five parts, such as 0 9 * * 1")
        try:
            ZoneInfo(self.timezone)
        except (KeyError, ValueError, OSError) as exc:
            raise ValueError(f"there is no time zone called {self.timezone}") from exc
        return self


class ChangeTrigger(BaseModel):
    event: str | None = Field(default=None, pattern=PATTERN)
    cron: str | None = None
    every: int | None = None
    timezone: str | None = None
    data: Any = None
    enabled: bool | None = None


class NewEvent(BaseModel):
    type: str = Field(pattern=r"^[a-z][a-zA-Z0-9_-]*(\.[a-zA-Z0-9_-]+)*$", max_length=128)
    data: Any = None


def limit_of(ctx: HttpContext, usual: int = 100) -> int:
    asked = str(ctx.query_params.get("limit") or "")
    return min(500, max(1, int(asked))) if asked.isdigit() else usual


def told(job: dict[str, Any]) -> dict[str, Any]:
    return {**job, "due": None if job["state"] != "waiting" else job["due"]}


def register(r: Router) -> None:
    async def trigger_of(f: Functions, id_: int) -> dict[str, Any]:
        row = next((t for t in await f.store.triggers() if t["id"] == id_), None)
        if row is None:
            raise PawabaseError("There is no such trigger.", status=404, code="not_found")
        return row

    # ── triggers ──

    @r.get("/triggers", tags=["triggers"], summary="What starts functions: events and schedules")
    async def triggers(ctx: HttpContext):
        manage(ctx)
        return {"data": await service_of(ctx).store.triggers(ctx.query_params.get("function") or None)}

    @r.post("/functions/{name}/triggers", tags=["triggers"], request_model=NewTrigger, summary="Start a function when something happens, or by the clock")
    async def add(ctx: HttpContext, name: str, payload: NewTrigger):
        manage(ctx)
        f = service_of(ctx)
        if await f.store.function(name) is None:
            raise PawabaseError(f"There is no function called {name}.", status=404, code="not_found")
        row = {"function": name, **payload.model_dump()}
        row["next_at"] = next_time(row, time.time()) if payload.kind == "schedule" else None
        id_ = await f.store.save_trigger(row)
        f.worker.wake.set()
        return created(await trigger_of(f, id_))

    @r.patch("/triggers/{id:int}", tags=["triggers"], request_model=ChangeTrigger, summary="Change a trigger, or turn it off")
    async def change(ctx: HttpContext, id: int, payload: ChangeTrigger):
        manage(ctx)
        f = service_of(ctx)
        before = await trigger_of(f, id)
        asked = payload.model_dump(exclude_unset=True)
        if asked.get("cron"):
            asked["every"] = None
        elif asked.get("every"):
            asked["cron"] = None
        try:
            row = {**before, **NewTrigger(**{key: value for key, value in {**before, **asked}.items() if key in NewTrigger.model_fields}).model_dump()}
        except ValueError as exc:
            raise PawabaseError(str(exc.errors()[0]["msg"]).removeprefix("Value error, "), status=422, code="invalid_trigger") from exc
        row["next_at"] = next_time(row, time.time()) if row["kind"] == "schedule" else None
        await f.store.save_trigger(row, id)
        f.worker.wake.set()
        return await trigger_of(f, id)

    @r.delete("/triggers/{id:int}", tags=["triggers"], summary="Remove a trigger")
    async def remove(ctx: HttpContext, id: int):
        manage(ctx)
        await service_of(ctx).store.delete_trigger(id)
        return no_content()

    @r.post("/triggers/{id:int}/run", tags=["triggers"], summary="Run a schedule now")
    async def run_now(ctx: HttpContext, id: int):
        manage(ctx)
        f = service_of(ctx)
        row = await trigger_of(f, id)
        if row["kind"] != "schedule":
            raise PawabaseError("Only a schedule can be run by hand. Send its event instead.", status=409, code="not_a_schedule")
        return accepted({"id": await f.enqueue({"kind": "function", "target": row["function"], "started_by": "schedule", "body": row["data"]})})

    # ── events, and what they started ──

    @r.get("/function-events", tags=["events"], summary="What happened in the project, and how much each event started")
    async def events(ctx: HttpContext):
        manage(ctx)
        query = ctx.query_params
        started = {"yes": True, "no": False}.get(query.get("started") or "")
        return {"data": await service_of(ctx).store.events(like=query.get("type") or None, started=started, limit=limit_of(ctx))}

    @r.get("/function-events/{id}", tags=["events"], summary="One event with everything it started")
    async def event(ctx: HttpContext, id: str):
        manage(ctx)
        f = service_of(ctx)
        row = await f.store.event(id)
        if row is None:
            raise PawabaseError("There is no such event. Only the latest are kept.", status=404, code="not_found")
        return {**row, "work": [told(job) for job in await f.store.jobs(limit=200, event_id=id)]}

    @r.post("/function-events", tags=["events"], request_model=NewEvent, summary="Send an event")
    async def send(ctx: HttpContext, payload: NewEvent):
        manage(ctx)
        f = service_of(ctx)
        made = f.events.make(payload.type, payload.data, actor=actor(ctx))
        await f.publish(made)
        return accepted({"id": made["id"]})

    @r.get("/function-jobs", tags=["events"], summary="Work that runs on its own: waiting, running, done and failed")
    async def jobs(ctx: HttpContext):
        manage(ctx)
        query, store = ctx.query_params, service_of(ctx).store
        only = {name: query.get(name) or None for name in ("state", "kind", "target")}
        return {"data": [told(job) for job in await store.jobs(limit=limit_of(ctx), **only)], "waiting": await store.waiting()}

    @r.post("/function-jobs/{id:int}/again", tags=["events"], summary="Do finished or failed work again")
    async def again(ctx: HttpContext, id: int):
        manage(ctx)
        f = service_of(ctx)
        if not await f.store.again(id):
            raise PawabaseError("It is still waiting or running.", status=409, code="not_finished")
        f.worker.wake.set()
        return accepted({"id": id})
