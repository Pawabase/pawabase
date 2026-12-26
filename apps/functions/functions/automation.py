"""Studio's side of what runs on its own: triggers and schedules, events and the work they start, and webhooks."""

from __future__ import annotations

import re
import secrets
import time
from typing import Any, Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from croniter import croniter
from gatekit import actor, manage
from gatekit.errors import PawabaseError
from pydantic import BaseModel, Field, model_validator
from sillo import HttpContext, Router, accepted, created, no_content

from functions.service import Functions, service_of
from functions.work import next_time

PATTERN = r"^[a-z*][a-zA-Z0-9_*.-]{0,127}$"
NAME = r"^[a-z0-9][a-z0-9-]{0,62}$"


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


class NewWebhook(BaseModel):
    name: str = Field(pattern=NAME)
    url: str = Field(max_length=2000)
    events: list[str] = Field(min_length=1, max_length=50)
    enabled: bool = True


class ChangeWebhook(BaseModel):
    url: str | None = Field(default=None, max_length=2000)
    events: list[str] | None = Field(default=None, min_length=1, max_length=50)
    enabled: bool | None = None


class NewEvent(BaseModel):
    type: str = Field(pattern=r"^[a-z][a-zA-Z0-9_-]*(\.[a-zA-Z0-9_-]+)*$", max_length=128)
    data: Any = None


def limit_of(ctx: HttpContext, usual: int = 100) -> int:
    asked = str(ctx.query_params.get("limit") or "")
    return min(500, max(1, int(asked))) if asked.isdigit() else usual


def checked(url: str, events: list[str]) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise PawabaseError("The address has to begin with https:// or http://.", status=422, code="invalid_url")
    if wrong := next((event for event in events if not re.match(PATTERN, event)), None):
        raise PawabaseError(f'"{wrong}" is not an event. They look like orders.created or orders.*.', status=422, code="invalid_event")


def told(job: dict[str, Any]) -> dict[str, Any]:
    return {**job, "due": None if job["state"] != "waiting" else job["due"]}


def register(r: Router) -> None:
    async def trigger_of(f: Functions, id_: int) -> dict[str, Any]:
        row = next((t for t in await f.store.triggers() if t["id"] == id_), None)
        if row is None:
            raise PawabaseError("There is no such trigger.", status=404, code="not_found")
        return row

    async def webhook_of(f: Functions, name: str) -> dict[str, Any]:
        row = next((w for w in await f.store.webhooks() if w["name"] == name), None)
        if row is None:
            raise PawabaseError(f"There is no webhook called {name}.", status=404, code="not_found")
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

    # ── webhooks ──

    @r.get("/function-webhooks", tags=["webhooks"], summary="Addresses that are told about events")
    async def webhooks(ctx: HttpContext):
        manage(ctx)
        return {"data": [{key: value for key, value in row.items() if key != "sealed"} for row in await service_of(ctx).store.webhooks()]}

    @r.post("/function-webhooks", tags=["webhooks"], request_model=NewWebhook, summary="Tell an address about events. The signing secret is only shown here")
    async def new_webhook(ctx: HttpContext, payload: NewWebhook):
        manage(ctx)
        f = service_of(ctx)
        checked(payload.url, payload.events)
        if any(row["name"] == payload.name for row in await f.store.webhooks()):
            raise PawabaseError(f"The name {payload.name} is taken.", status=409, code="taken")
        secret = "whsec_" + secrets.token_urlsafe(32)
        await f.store.save_webhook(payload.name, payload.url, payload.events, f.store.seal(secret), payload.enabled)
        return created({**payload.model_dump(), "secret": secret})

    @r.patch("/function-webhooks/{name}", tags=["webhooks"], request_model=ChangeWebhook, summary="Change a webhook, or turn it off")
    async def change_webhook(ctx: HttpContext, name: str, payload: ChangeWebhook):
        manage(ctx)
        f = service_of(ctx)
        row = {**await webhook_of(f, name), **payload.model_dump(exclude_none=True)}
        checked(row["url"], row["events"])
        await f.store.save_webhook(name, row["url"], row["events"], row["sealed"], row["enabled"])
        return {key: row[key] for key in ("name", "url", "events", "enabled")}

    @r.post("/function-webhooks/{name}/secret", tags=["webhooks"], summary="Make a new signing secret. The old one stops working")
    async def new_secret(ctx: HttpContext, name: str):
        manage(ctx)
        f = service_of(ctx)
        row, secret = await webhook_of(f, name), "whsec_" + secrets.token_urlsafe(32)
        await f.store.save_webhook(name, row["url"], row["events"], f.store.seal(secret), row["enabled"])
        return {"secret": secret}

    @r.post("/function-webhooks/{name}/test", tags=["webhooks"], summary="Send it a test event")
    async def test_webhook(ctx: HttpContext, name: str):
        manage(ctx)
        f = service_of(ctx)
        await webhook_of(f, name)
        body = {"id": secrets.token_hex(13), "type": "webhook.test", "data": {"hello": "world"}}
        return accepted({"id": await f.enqueue({"kind": "webhook", "target": name, "started_by": "webhook.test", "event_type": "webhook.test", "body": body})})

    @r.delete("/function-webhooks/{name}", tags=["webhooks"], summary="Delete a webhook and its history")
    async def remove_webhook(ctx: HttpContext, name: str):
        manage(ctx)
        await service_of(ctx).store.delete_webhook(name)
        return no_content()
