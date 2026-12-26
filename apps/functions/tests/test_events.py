"""Events, and the functions they start."""

from __future__ import annotations

import json

from functions.events.dispatch import MAX_DEPTH, dispatch
from tests.helpers import event, jobs, on


async def test_an_event_starts_the_functions_that_wait_for_it_once(api):
    await api.make()
    await on(api, kind="event", event="orders.*")
    worker = api.service.worker
    for sent in (event(), event(), event("users.created", "e2")):  # the same one twice, and another
        await dispatch(api.service, sent)
    await worker.drain()
    ((head, body),) = api.runner.asked
    assert (
        head["trigger"]["kind"] == "event"
        and head["event"]["data"]["record"] == {"id": 7}
        and json.loads(body)["id"] == "e1"
        and head["user"] is None
    )
    listed = (await api.manage("GET", "/function-events")).json()["data"]
    assert [(e["type"], e["started"]) for e in listed] == [("users.created", 0), ("orders.created", 1)]
    one = (await api.manage("GET", "/function-events/e1")).json()
    assert [(job["target"], job["state"]) for job in one["work"]] == [("hello", "done")]
    assert [r["started_by"] for r in (await api.manage("GET", "/functions/hello/runs")).json()["data"]] == ["orders.created"]


async def test_changes_tablo_keeps_for_realtime_start_nothing(api):
    await api.make()
    await on(api, kind="event", event="*")
    await dispatch(api.service, event(data={"resource": "orders", "events": False}))
    assert await jobs(api) == []


async def test_a_function_that_sets_itself_off_is_stopped(api):
    await api.make()
    await on(api, kind="event", event="orders.*")
    service, said = api.service, []

    def during(head):
        (call,) = service.calls.running.values()
        said.append(service.calls.caused(call)["x-pawabase-cause"])

    api.runner.during = during
    await dispatch(service, event())
    for n in range(2, 20):
        await service.worker.drain()
        await dispatch(service, event(id=f"e{n}", cause=said[-1], actor=None))
    assert len(api.runner.asked) == MAX_DEPTH + 1
    (newest,) = await service.events.latest(like=None, started=None, limit=1)
    assert newest["actor"] == "function:hello"
    assert (await service.triggers.all())[0]["last_at"]
    assert "set each other off" in (await api.manage("GET", "/function-events")).json()["data"][0]["note"]
