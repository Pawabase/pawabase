"""``/functions/v1/manage/function-events``: what happened, what it started, and sending one."""

from __future__ import annotations

from typing import Any

from gatekit import actor
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, accepted

from functions.common.errors import not_found
from functions.common.query import limit_of
from functions.container import managing
from functions.events.names import EVENT_NAME
from functions.jobs.history import view


class NewEvent(BaseModel):
    type: str = Field(pattern=EVENT_NAME, max_length=128)
    data: Any = None


def register(r: Router) -> None:
    @r.get("/function-events", tags=["events"], summary="What happened in the project, and how much each event started")
    async def events(ctx: HttpContext):
        f, query = managing(ctx), ctx.query_params
        started = {"yes": True, "no": False}.get(query.get("started") or "")
        return {"data": await f.events.latest(like=query.get("type") or None, started=started, limit=limit_of(ctx))}

    @r.get("/function-events/{id}", tags=["events"], summary="One event with everything it started")
    async def event(ctx: HttpContext, id: str):
        f = managing(ctx)
        row = await f.events.get(id)
        if row is None:
            raise not_found("There is no such event. Only the latest are kept.")
        return {**row, "work": [view(job) for job in await f.jobs.latest(limit=200, event_id=id)]}

    @r.post("/function-events", tags=["events"], request_model=NewEvent, summary="Send an event")
    async def send(ctx: HttpContext, payload: NewEvent):
        f = managing(ctx)
        made = f.bus.make(payload.type, payload.data, actor=actor(ctx))
        await f.publish(made)
        return accepted({"id": made["id"]})
