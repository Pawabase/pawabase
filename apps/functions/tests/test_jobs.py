"""Queued work: trying again, by hand or by itself, and going on after a stop."""

from __future__ import annotations

import time

from functions.events.dispatch import dispatch
from tests.helpers import event, jobs, on


async def test_a_failing_function_is_tried_again_then_given_up_and_can_be_run_by_hand(api):
    await api.make()
    await on(api, kind="event", event="orders.created")
    api.runner.status, api.runner.logs = 500, [["error", "Error: no such customer"]]
    api.runner.headers = [("x-pawabase-failed", "1")]
    worker = api.service.worker
    await dispatch(api.service, event())
    await worker.drain()
    (job,) = await jobs(api)
    assert (job["state"], job["attempts"], job["error"]) == ("waiting", 1, "Error: no such customer") and 9 < job["due"] - time.time() < 13
    for _ in range(4):
        await api.service.db.sql("UPDATE jobs SET due = 0")
        await worker.drain()
    assert [(j["state"], j["attempts"]) for j in await jobs(api)] == [("failed", 5)] and len(api.runner.asked) == 5
    api.runner.status, api.runner.headers = 200, []
    assert (await api.manage("POST", f"/function-jobs/{job['id']}/again")).status_code == 202
    await worker.drain()
    (done,), (failed,) = await jobs(api, state="done"), await jobs(api, state="failed")  # a run of its own: what failed stays as it was
    assert done["again_of"] == failed["id"] == job["id"] and done["by_hand"]
    whole = (await api.manage("GET", f"/function-jobs/{failed['id']}")).json()
    assert [t["status"] for t in whole["tries"]] == [500] * 5 and whole["tries"][0]["logs"] and whole["replays"][0]["id"] == done["id"]
    assert (await api.manage("POST", "/function-jobs/replay", json={"failed": True})).json() == {"count": 0}  # it was run again already
    assert (await api.manage("POST", "/function-jobs/replay", json={"ids": [failed["id"], done["id"]]})).json() == {"count": 2}
    bars = (await api.manage("GET", "/function-jobs/timeline")).json()["data"]
    assert sum(b["total"] for b in bars) == 4 and sum(b["failed"] for b in bars) == 1


async def test_a_run_can_be_given_other_data_and_a_waiting_one_tried_now_or_stopped(api):
    await api.make()
    await on(api, kind="event", event="orders.created")
    worker = api.service.worker
    api.runner.status = 500
    await dispatch(api.service, event())
    await worker.drain()
    (job,) = await jobs(api)
    path = f"/function-jobs/{job['id']}"
    assert (await api.manage("POST", f"{path}/again")).status_code == 409  # still to be tried
    assert (await api.manage("POST", f"{path}/now")).status_code == 202
    await worker.drain()
    assert len(api.runner.asked) == 2 and (await api.manage("POST", f"{path}/stop")).status_code == 202
    assert (await jobs(api))[0]["state"] == "stopped" and (await api.manage("POST", f"{path}/now")).status_code == 409
    api.runner.status = 200
    assert (await api.manage("POST", f"{path}/again", json={"data": {"id": 7}})).status_code == 202
    await worker.drain()
    first, last = api.runner.asked[0][0]["event"], api.runner.asked[-1][0]["event"]
    assert last["data"] == {"id": 7} and last["type"] == first["type"] and last["id"] != first["id"]


async def test_work_cut_short_by_a_stop_is_done_again(api):
    await api.make()
    await on(api, kind="event", event="orders.created")
    await dispatch(api.service, event())
    assert len(await api.service.jobs.take("function", 5)) == 1  # it began, and the service went away
    assert await api.service.jobs.recover() == 1
    await api.service.worker.drain()
    assert (await jobs(api))[0]["state"] == "done"
