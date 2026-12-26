"""Runs: everything done without anyone waiting for it, whether a schedule, an event, a webhook or a queue started it.

A run is one row of ``jobs`` with every try it took. Running it again makes a new run that names the old one, so what happened stays as it was."""

from __future__ import annotations

import json
import secrets
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from gatekit import manage
from gatekit.errors import PawabaseError
from pydantic import BaseModel, Field, ValidationError, model_validator
from sillo import HttpContext, Router, accepted

from functions.service import service_of

if TYPE_CHECKING:
    from functions.store import Store

ENDED = ("done", "failed", "stopped", "skipped")
#: At most this many are run again at once.
MANY = 500
#: The bars of a timeline.
BARS = 48


class Again(BaseModel):
    """Run it as it was, or with other *data*."""

    data: Any = None


class Replay(BaseModel):
    """Which ones: by their ids, or every failed one of the last *hours* that was not run again since."""

    ids: list[int] | None = Field(default=None, min_length=1, max_length=MANY)
    failed: bool = False
    hours: int = Field(default=24, ge=1, le=24 * 30)
    target: str | None = None
    trigger: int | None = None

    @model_validator(mode="after")
    def _which(self) -> Replay:
        if (self.ids is None) == (not self.failed):
            raise ValueError("send either ids or failed")
        return self


def number(ctx: HttpContext, name: str) -> int | None:
    said = str(ctx.query_params.get(name) or "")
    return int(said) if said.isdigit() else None


def limit_of(ctx: HttpContext, usual: int = 100) -> int:
    return min(500, max(1, number(ctx, "limit") or usual))


def span_of(ctx: HttpContext) -> tuple[str, int]:
    """From when, and the seconds of one bar: ``?hours=`` of the past, a day unless told."""
    hours = min(24 * 30, max(1, number(ctx, "hours") or 24))
    return (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="milliseconds"), hours * 3600 // BARS


async def asked_again(ctx: HttpContext) -> Again:
    """The body is optional: without one it runs as it was."""
    sent = await ctx.body
    try:
        return Again.model_validate_json(sent) if sent.strip() else Again()
    except ValidationError as exc:
        raise PawabaseError('Send nothing, or {"data": …}.', status=422, code="invalid_body") from exc


def told(job: dict[str, Any]) -> dict[str, Any]:
    return {**job, "by_hand": bool(job["by_hand"]), "due": None if job["state"] != "waiting" else job["due"]}


def missing() -> PawabaseError:
    return PawabaseError("There is no such run. Only the latest are kept.", status=404, code="not_found")


def anew(store: Store, db: sqlite3.Connection, job: dict[str, Any], data: Any = None, *, changed: bool = False) -> int:
    """Queue *job* once more. As it was it keeps its message id, so whoever got it already can tell; with other data it is a new message."""
    body = json.loads(job["body"])
    if changed and job["received_id"] is None and (job["event_id"] or job["kind"] == "webhook"):
        body = {**body, "id": secrets.token_hex(13), "data": data}
    elif changed:
        body = data
    kept = {key: job[key] for key in ("kind", "target", "started_by", "trigger_id", "event_id", "event_type", "depth", "received_id")}
    return store._queue(db, {**kept, "body": body, "again_of": job["id"], "by_hand": True})


async def replay(store: Store, kind: str, asked: Replay) -> int:
    """How many were started again."""
    def work(db: sqlite3.Connection) -> int:
        where, args = ["kind = ?"], [kind]
        if asked.ids is not None:
            where += [f"id IN ({', '.join('?' * len(asked.ids))})", "state NOT IN ('waiting', 'running')"]
            args += asked.ids
        else:
            where += ["state = 'failed'", "created_at >= ?", "NOT EXISTS (SELECT 1 FROM jobs n WHERE n.again_of = jobs.id)"]
            args.append((datetime.now(UTC) - timedelta(hours=asked.hours)).isoformat(timespec="milliseconds"))
        for column, value in (("target", asked.target), ("trigger_id", asked.trigger)):
            if value is not None:
                where.append(f"{column} = ?")
                args.append(value)
        jobs = db.execute(f"SELECT * FROM jobs WHERE {' AND '.join(where)} ORDER BY id LIMIT {MANY}", args).fetchall()
        for job in jobs:
            anew(store, db, dict(job))
        return len(jobs)

    return await store.together(work)


async def whole(store: Store, id_: int, kind: str) -> dict[str, Any] | None:
    """One run: every try with what it logged or was answered, and the runs it was repeated from and as."""
    found = await store.jobs(limit=1, id=id_, kind=kind)
    if not found:
        return None
    if kind == "webhook":
        tries = await store.sql("SELECT at, status, error, answer, ms FROM tries WHERE job_id = ? ORDER BY id", id_)
    else:
        tries = [{**row, "logs": json.loads(row["logs"])} for row in await store.sql("SELECT at, status, failed, logs, ms FROM runs WHERE job_id = ? ORDER BY id", id_)]
    replays = await store.sql("SELECT id, state, created_at FROM jobs WHERE again_of = ? ORDER BY id DESC", id_)
    return {**told(found[0]), "tries": tries, "replays": replays}


async def timeline(store: Store, kind: str, since: str, step: int, **only: Any) -> list[dict[str, Any]]:
    asked = {column: value for column, value in only.items() if value is not None}
    return await store.sql(
        "SELECT CAST(strftime('%s', created_at) AS INTEGER) / ? * ? AS t, count(*) AS total, sum(state = 'failed') AS failed FROM jobs "
        f"WHERE kind = ? AND created_at >= ?{''.join(f' AND {column} = ?' for column in asked)} GROUP BY 1 ORDER BY 1",
        step, step, kind, since, *asked.values(),
    )  # fmt: skip


def register(r: Router, path: str, kind: str, tag: str, by: str) -> None:
    """The routes of one kind of run. *by* is what the query calls its target: ``target`` for functions, ``webhook`` for webhooks."""

    def only(ctx: HttpContext) -> dict[str, Any]:
        return {"target": ctx.query_params.get(by) or None, "trigger_id": number(ctx, "trigger")}

    @r.get(path, tags=[tag], summary="The latest runs, newest first. `before` continues after the last id")
    async def runs(ctx: HttpContext):
        manage(ctx)
        store = service_of(ctx).store
        rows = await store.jobs(limit=limit_of(ctx), before=number(ctx, "before"), kind=kind, state=ctx.query_params.get("state") or None, **only(ctx))
        return {"data": [{key: value for key, value in told(row).items() if key != "body"} for row in rows], "waiting": await store.waiting(kind)}

    @r.get(f"{path}/timeline", tags=[tag], summary="How many ran and failed over the last `hours`")
    async def over_time(ctx: HttpContext):
        manage(ctx)
        since, step = span_of(ctx)
        return {"step": step, "data": await timeline(service_of(ctx).store, kind, since, step, **only(ctx))}

    @r.post(f"{path}/replay", tags=[tag], request_model=Replay, summary="Run several again: those with these ids, or all that failed lately")
    async def many(ctx: HttpContext, payload: Replay):
        manage(ctx)
        f = service_of(ctx)
        count = await replay(f.store, kind, payload)
        f.worker.wake.set()
        return accepted({"count": count})

    @r.get(f"{path}/{{id:int}}", tags=[tag], summary="One run with every try")
    async def one(ctx: HttpContext, id: int):
        manage(ctx)
        if (row := await whole(service_of(ctx).store, id, kind)) is None:
            raise missing()
        if row["received_id"] and row["body"] is None:  # what a webhook brought is kept with the message
            row["body"] = ((await service_of(ctx).webhooks.message(row["received_id"])) or {}).get("data")
        return row

    @r.post(f"{path}/{{id:int}}/again", tags=[tag], summary="Run it again as a new run, as it was or with other data")
    async def again(ctx: HttpContext, id: int):
        manage(ctx)
        f, payload = service_of(ctx), await asked_again(ctx)

        def work(db: sqlite3.Connection) -> int | None:
            job = db.execute("SELECT * FROM jobs WHERE id = ? AND kind = ?", (id, kind)).fetchone()
            if job is None:
                raise missing()
            if job["state"] not in ENDED:
                return None
            return anew(f.store, db, dict(job), payload.data, changed="data" in payload.model_fields_set)

        made = await f.store.together(work)
        if made is None:
            raise PawabaseError("It is still waiting or running.", status=409, code="not_finished")
        f.worker.wake.set()
        return accepted({"id": made})

    async def waiting(ctx: HttpContext, id: int, change: str, *args: Any) -> None:
        f = service_of(ctx)
        if not await f.store.sql(f"UPDATE jobs SET {change} WHERE id = ? AND kind = ? AND state = 'waiting' RETURNING id", *args, id, kind):
            if not await f.store.jobs(limit=1, id=id, kind=kind):
                raise missing()
            raise PawabaseError("It is not waiting any more.", status=409, code="not_waiting")
        f.worker.wake.set()

    @r.post(f"{path}/{{id:int}}/now", tags=[tag], summary="Try a waiting one now instead of later")
    async def now(ctx: HttpContext, id: int):
        manage(ctx)
        await waiting(ctx, id, "due = ?", time.time())
        return accepted({"id": id})

    @r.post(f"{path}/{{id:int}}/stop", tags=[tag], summary="Do not try a waiting one any more")
    async def stop(ctx: HttpContext, id: int):
        manage(ctx)
        await waiting(ctx, id, "state = 'stopped', finished_at = ?", datetime.now(UTC).isoformat(timespec="milliseconds"))
        return accepted({"id": id})
