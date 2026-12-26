"""Running a function for a piece of queued work."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from functions.calls.run import run
from functions.jobs.outcome import Outcome
from functions.store.database import Row

if TYPE_CHECKING:
    from functions.container import Functions

JSON = {"content-type": "application/json"}


@dataclass
class Given:
    """What the code is given: a request, and what started it."""

    headers: dict[str, str]
    body: bytes
    trigger: dict[str, Any]
    event: dict[str, Any] | None


def given_by(job: Row) -> Given:
    kind = "event" if job["event_id"] else job["started_by"]
    trigger = {"kind": kind, "id": job["id"], "attempt": job["attempts"]}
    return Given(JSON, json.dumps(job["body"]).encode(), trigger, job["body"] if job["event_id"] else None)


def given_by_message(job: Row, message: Row) -> Given:
    """A webhook that came in: the request as its sender made it, and the same thing read, as an event."""
    headers, body, data, id_ = message["headers"], message["raw"], message["data"], message["key"] or str(message["id"])
    if job["body"] is not None:  # run again with other data
        headers = {name: value for name, value in headers.items() if name != "content-length"} | JSON
        body, data, id_ = json.dumps(job["body"]).encode(), job["body"], f"replay-{job['id']}"
    trigger = {"kind": "webhook", "id": job["id"], "attempt": job["attempts"], "name": message["source"]}
    event = {"id": id_, "type": message["type"], "time": message["at"], "source": message["source"], "data": data}
    return Given(headers, body, trigger, event)


async def perform(f: Functions, job: Row) -> Outcome:
    function = await f.definitions.get(job["target"])
    if function is None:
        return Outcome(error="The function was deleted.")
    given = given_by(job)
    if job["received_id"]:
        message = await f.incoming.message(job["received_id"])
        if message is None:
            return Outcome(error="The message is no longer kept.")
        given = given_by_message(job, message)
    answer = await run(
        f,
        function,
        method="POST",
        headers=given.headers,
        body=given.body,
        trigger=given.trigger,
        event=given.event,
        depth=job["depth"],
        patient=True,
    )
    await f.runs.record(function["name"], answer, started_by=job["started_by"], job_id=job["id"])
    if not answer.failed and answer.status < 400:
        return Outcome(answer.status)
    logged = next((text for level, text in reversed(answer.logs) if level == "error"), None)
    error = logged or answer.body[:500].decode("utf-8", "replace") or f"It answered {answer.status}."
    return Outcome(answer.status, error, again=answer.failed or answer.status >= 500)
