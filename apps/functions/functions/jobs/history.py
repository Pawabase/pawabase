"""Runs: everything done without anyone waiting for it, whether a schedule, an event, a webhook or a queue started it.

A run is one row of ``jobs`` with every try it took. Running it again makes a new run that names the old one, so what happened stays as it
was.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
from typing import TYPE_CHECKING, Any

from functions.common.clock import hours_ago
from functions.common.errors import not_found, refuse
from functions.jobs.models import MAX_REPLAYED, Again, Replay
from functions.store.database import Row, per_step

if TYPE_CHECKING:
    from functions.container import Functions

ENDED = ("done", "failed", "stopped", "skipped")
#: What a run that is repeated has in common with the first one.
SAME = ("kind", "target", "started_by", "trigger_id", "event_id", "event_type", "depth", "received_id")


def view(job: Row) -> Row:
    """A run as Studio is told of it."""
    return {**job, "by_hand": bool(job["by_hand"]), "due": job["due"] if job["state"] == "waiting" else None}


def no_run() -> Exception:
    return not_found("There is no such run. Only the latest are kept.")


async def details(f: Functions, id_: int, kind: str) -> Row | None:
    """One run: every try with what it logged or was answered, and the runs that repeated it."""
    job = await f.jobs.get(id_, kind)
    if job is None:
        return None
    tries = await (f.outgoing.tries(id_) if kind == "webhook" else f.runs.of_job(id_))
    replays = await f.db.sql("SELECT id, state, created_at FROM jobs WHERE again_of = ? ORDER BY id DESC", id_)
    return {**view(job), "tries": tries, "replays": replays}


async def timeline(f: Functions, kind: str, since: str, step: int, **only: Any) -> list[Row]:
    asked = {column: value for column, value in only.items() if value is not None}
    where = "".join(f" AND {column} = ?" for column in asked)
    return await f.db.sql(
        f"""
        SELECT {per_step("created_at")} AS t, count(*) AS total, sum(state = 'failed') AS failed
        FROM jobs WHERE kind = ? AND created_at >= ?{where} GROUP BY 1 ORDER BY 1
        """,
        *(step, step, kind, since, *asked.values()),
    )


# ── running again ──


def repeat(f: Functions, db: sqlite3.Connection, job: Row, again: Again) -> int:
    """Queue *job* once more.

    As it was it keeps its message id, so whoever got it already can tell. With other data it is a new message.
    """
    body = json.loads(job["body"])
    is_message = job["received_id"] is None and (job["event_id"] or job["kind"] == "webhook")
    if again.changed:
        body = {**body, "id": secrets.token_hex(13), "data": again.data} if is_message else again.data
    return f.jobs.add(db, {**{key: job[key] for key in SAME}, "body": body, "again_of": job["id"], "by_hand": True})


async def run_again(f: Functions, id_: int, kind: str, again: Again) -> int:
    """The id of the new run."""

    def work(db: sqlite3.Connection) -> int | None:
        job = db.execute("SELECT * FROM jobs WHERE id = ? AND kind = ?", (id_, kind)).fetchone()
        if job is None:
            raise no_run()
        return repeat(f, db, dict(job), again) if job["state"] in ENDED else None

    made = await f.db.together(work)
    if made is None:
        raise refuse("It is still waiting or running.", "not_finished", 409)
    f.worker.wake()
    return made


async def replay(f: Functions, kind: str, asked: Replay) -> int:
    """How many were started again."""
    where, args = ["kind = ?"], [kind]
    if asked.ids is not None:
        where += [f"id IN ({', '.join('?' * len(asked.ids))})", "state NOT IN ('waiting', 'running')"]
        args += asked.ids
    else:
        where += ["state = 'failed'", "created_at >= ?", "NOT EXISTS (SELECT 1 FROM jobs n WHERE n.again_of = jobs.id)"]
        args.append(hours_ago(asked.hours))
    for column, value in (("target", asked.target), ("trigger_id", asked.trigger)):
        if value is not None:
            where.append(f"{column} = ?")
            args.append(value)

    def work(db: sqlite3.Connection) -> int:
        jobs = db.execute(f"SELECT * FROM jobs WHERE {' AND '.join(where)} ORDER BY id LIMIT {MAX_REPLAYED}", args).fetchall()
        for job in jobs:
            repeat(f, db, dict(job), Again())
        return len(jobs)

    count = await f.db.together(work)
    f.worker.wake()
    return count


async def change_waiting(f: Functions, id_: int, kind: str, **changes: Any) -> None:
    """Change a run that has not begun: when it is due, or whether it happens at all."""
    if not await f.jobs.change_waiting(id_, kind, **changes):
        if await f.jobs.get(id_, kind) is None:
            raise no_run()
        raise refuse("It is not waiting any more.", "not_waiting", 409)
    f.worker.wake()
