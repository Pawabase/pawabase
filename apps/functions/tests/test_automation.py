"""Events, schedules, the queue and webhooks."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from functions.work import MAX_DEPTH, next_time


def event(type_="orders.created", id="e1", **more):
    return {"id": id, "type": type_, "source": "tablo", "time": "2026-01-01T00:00:00+00:00", "actor": "ada@example.com", "subject": "7", "data": {"resource": "orders", "record": {"id": 7}}, **more}


async def on(api, name="hello", **trigger):
    reply = await api.manage("POST", f"/functions/{name}/triggers", json=trigger)
    assert reply.status_code == 201, reply.text
    return reply.json()


async def jobs(api, **query):
    return (await api.manage("GET", "/function-jobs", params=query)).json()["data"]


async def test_an_event_starts_the_functions_that_wait_for_it_once(api):
    await api.make()
    await on(api, kind="event", event="orders.*")
    worker = api.service.worker
    for sent in (event(), event(), event("users.created", "e2")):  # the same one twice, and another
        await worker.handle(sent)
    await worker.drain()
    ((head, body),) = api.runner.asked
    assert head["trigger"]["kind"] == "event" and head["event"]["data"]["record"] == {"id": 7} and json.loads(body)["id"] == "e1" and head["user"] is None
    listed = (await api.manage("GET", "/function-events")).json()["data"]
    assert [(e["type"], e["started"]) for e in listed] == [("users.created", 0), ("orders.created", 1)]
    one = (await api.manage("GET", "/function-events/e1")).json()
    assert [(job["target"], job["state"]) for job in one["work"]] == [("hello", "done")]
    assert [r["started_by"] for r in (await api.manage("GET", "/functions/hello/runs")).json()["data"]] == ["orders.created"]


async def test_changes_tablo_keeps_for_realtime_start_nothing(api):
    await api.make()
    await on(api, kind="event", event="*")
    await api.service.worker.handle(event(data={"resource": "orders", "events": False}))
    assert await jobs(api) == []


async def test_a_failing_function_is_tried_again_then_given_up_and_can_be_run_by_hand(api):
    await api.make()
    await on(api, kind="event", event="orders.created")
    api.runner.status, api.runner.logs = 500, [["error", "Error: no such customer"]]
    api.runner.headers = [("x-pawabase-failed", "1")]
    worker, store = api.service.worker, api.service.store
    await worker.handle(event())
    await worker.drain()
    (job,) = await jobs(api)
    assert (job["state"], job["attempts"], job["error"]) == ("waiting", 1, "Error: no such customer") and 9 < job["due"] - time.time() < 13
    for _ in range(4):
        await store.sql("UPDATE jobs SET due = 0")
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
    await worker.handle(event())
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
    await api.service.worker.handle(event())
    assert len(await api.service.store.take("function", 5)) == 1  # it began, and the service went away
    assert await api.service.store.recover() == 1
    await api.service.worker.drain()
    assert (await jobs(api))[0]["state"] == "done"


async def test_schedules_run_when_due_and_skip_while_the_last_is_going(api):
    await api.make()
    trigger = await on(api, kind="schedule", cron="0 9 * * 1", timezone="Africa/Lagos", data={"report": "weekly"})
    assert trigger["next_at"] > time.time()
    store, worker = api.service.store, api.service.worker
    await worker.drain()
    assert api.runner.asked == []
    await store.sql("UPDATE triggers SET next_at = ?", time.time() - 5)
    await worker.drain()
    head, body = api.runner.asked[0]
    assert head["trigger"]["kind"] == "schedule" and json.loads(body) == {"report": "weekly"} and head["event"] is None
    (row,) = (await api.manage("GET", "/triggers")).json()["data"]
    assert row["last_at"] and row["next_at"] > time.time()
    await store.queue({"kind": "function", "target": "hello", "started_by": "schedule", "trigger_id": row["id"], "body": None, "due": time.time() + 99})
    await store.sql("UPDATE triggers SET next_at = ?", time.time() - 5)
    await worker.drain()
    assert len(api.runner.asked) == 1  # the one before is not over
    await store.sql("DELETE FROM jobs")
    await store.sql("UPDATE triggers SET next_at = ?", time.time() - 9000)
    await worker.drain()
    assert len(api.runner.asked) == 1  # hours late: left for the next time
    (missed,) = await jobs(api, trigger=row["id"])
    assert missed["state"] == "skipped" and "not running" in missed["error"]
    assert (await api.manage("POST", f"/triggers/{row['id']}/run", json={"data": {"report": "daily"}})).status_code == 202
    await worker.drain()
    assert json.loads(api.runner.asked[-1][1]) == {"report": "daily"} and (await jobs(api, trigger=row["id"]))[0]["by_hand"]
    upcoming = (await api.manage("GET", f"/triggers/{row['id']}")).json()["upcoming"]
    assert len(upcoming) == 5 and upcoming[1] - upcoming[0] == 7 * 86400


def test_a_cron_time_is_in_its_own_zone():
    nine_in_lagos = next_time({"cron": "0 9 * * *", "timezone": "Africa/Lagos"}, 1767225600.0)  # 2026-01-01 00:00 UTC
    assert time.gmtime(nine_in_lagos)[:5] == (2026, 1, 1, 8, 0)


@pytest.mark.parametrize("wrong", [{"kind": "event"}, {"kind": "event", "event": "Orders!"}, {"kind": "schedule"}, {"kind": "schedule", "cron": "often"},
                                   {"kind": "schedule", "every": 5}, {"kind": "schedule", "every": 60, "cron": "* * * * *"}, {"kind": "schedule", "every": 60, "timezone": "Mars"}])  # fmt: skip
async def test_triggers_that_make_no_sense_are_refused(api, wrong):
    await api.make()
    assert (await api.manage("POST", "/functions/hello/triggers", json=wrong)).status_code == 422


async def test_a_trigger_can_be_changed_and_turned_off(api):
    await api.make()
    one = await on(api, kind="schedule", every=60)
    changed = (await api.manage("PATCH", f"/triggers/{one['id']}", json={"cron": "0 9 * * *"})).json()
    assert (changed["cron"], changed["every"]) == ("0 9 * * *", None)
    assert (await api.manage("PATCH", f"/triggers/{one['id']}", json={"cron": "nope"})).status_code == 422
    other = await on(api, kind="event", event="orders.created")
    await api.manage("PATCH", f"/triggers/{other['id']}", json={"enabled": False})
    await api.service.worker.handle(event())
    assert await jobs(api) == []
    await api.manage("DELETE", "/functions/hello")
    assert (await api.manage("GET", "/triggers")).json()["data"] == []


async def test_a_function_that_sets_itself_off_is_stopped(api):
    await api.make()
    await on(api, kind="event", event="orders.*")
    service, said = api.service, []

    def during(head):
        (call,) = service.calls.running.values()
        said.append(service.calls.caused(call)["x-pawabase-cause"])

    api.runner.during = during
    await service.worker.handle(event())
    for n in range(2, 20):
        await service.worker.drain()
        await service.worker.handle(event(id=f"e{n}", cause=said[-1], actor=None))
    assert len(api.runner.asked) == MAX_DEPTH + 1
    (newest,) = await service.store.events(like=None, started=None, limit=1)
    assert newest["actor"] == "function:hello"
    assert (await service.store.triggers())[0]["last_at"]
    assert "set each other off" in (await api.manage("GET", "/function-events")).json()["data"][0]["note"]


async def test_only_a_secret_key_sees_any_of_it(api):
    for method, path in (("GET", "/triggers"), ("GET", "/function-events"), ("POST", "/function-events"), ("GET", "/function-jobs")):
        assert (await api.http.request(method, f"/functions/v1/manage{path}", headers=api.idhub.headers(), json={"type": "a.b"})).status_code == 401, path


async def test_the_summary_counts_runs_work_and_deliveries(api):
    await api.make()
    store, since = api.service.store, (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    await on(api, kind="schedule", cron="0 9 * * *")
    (trigger,) = await store.triggers()
    for failed in (False, True):
        await store.record("hello", "GET", "/", 500 if failed else 200, failed, 5, [])
        id_ = await store.queue({"kind": "function", "target": "hello", "started_by": "schedule", "trigger_id": trigger["id"], "body": {}})
        await store.finish(id_, state="failed" if failed else "done", status=None, error=None, ms=1)
    await store.queue({"kind": "function", "target": "hello", "started_by": "queue", "body": {}, "due": time.time() + 900})
    assert (await api.http.get("/internal/v1/summary")).status_code in (401, 403)
    told = (await api.http.get("/internal/v1/summary", params={"since": since, "step": "300"}, headers=api.idhub.headers(secret=True))).json()
    assert (told["runs"]["total"], told["runs"]["failed"], told["top"], len(told["failures"])) == (2, 1, [{"name": "hello", "count": 2}], 1)
    assert told["work"] == {"finished": 2, "failed": 1, "waiting": 1} and told["failing_schedules"] == ["hello"]
    assert told["counts"] == {"functions": 1, "webhooks": 0, "incoming": 0, "schedules": 1, "events": 0} and told["deliveries"] == {"finished": 0, "failed": 0}


async def test_a_copy_puts_back_the_functions_values_schedules_and_webhooks_of_that_moment(api):
    await api.make()
    await on(api, kind="schedule", cron="0 9 * * *")
    await api.manage("PUT", "/function-values/SECRET", json={"value": "sk_first"})
    key = api.idhub.headers(secret=True)
    assert (await api.http.get("/internal/v1/copy")).status_code in (401, 403)
    copy = (await api.http.get("/internal/v1/copy", headers=key)).json()
    assert "sk_first" not in json.dumps(copy)
    await api.manage("DELETE", "/functions/hello")
    await api.make("later")
    await api.manage("PUT", "/function-values/SECRET", json={"value": "two"})
    assert (await api.http.put("/internal/v1/copy", headers=key, json={**copy, "vals": [{**row, "new_column": 1} for row in copy["vals"]]})).status_code == 200
    (one,) = (await api.manage("GET", "/functions")).json()["data"]
    assert (one["name"], one["schedules"]) == ("hello", 1) and await api.service.store.values() == {"SECRET": "sk_first"}
