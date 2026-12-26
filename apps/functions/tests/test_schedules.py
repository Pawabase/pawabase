"""Triggers, and functions that run by the clock."""

from __future__ import annotations

import json
import time

import pytest

from functions.events.dispatch import dispatch
from functions.triggers.schedule import next_time
from tests.helpers import event, jobs, on


async def test_schedules_run_when_due_and_skip_while_the_last_is_going(api):
    await api.make()
    trigger = await on(api, kind="schedule", cron="0 9 * * 1", timezone="Africa/Lagos", data={"report": "weekly"})
    assert trigger["next_at"] > time.time()
    worker = api.service.worker
    await worker.drain()
    assert api.runner.asked == []
    await api.service.db.sql("UPDATE triggers SET next_at = ?", time.time() - 5)
    await worker.drain()
    head, body = api.runner.asked[0]
    assert head["trigger"]["kind"] == "schedule" and json.loads(body) == {"report": "weekly"} and head["event"] is None
    (row,) = (await api.manage("GET", "/triggers")).json()["data"]
    assert row["last_at"] and row["next_at"] > time.time()
    await api.service.jobs.queue(
        {"kind": "function", "target": "hello", "started_by": "schedule", "trigger_id": row["id"], "body": None, "due": time.time() + 99}
    )
    await api.service.db.sql("UPDATE triggers SET next_at = ?", time.time() - 5)
    await worker.drain()
    assert len(api.runner.asked) == 1  # the one before is not over
    await api.service.db.sql("DELETE FROM jobs")
    await api.service.db.sql("UPDATE triggers SET next_at = ?", time.time() - 9000)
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
    await dispatch(api.service, event())
    assert await jobs(api) == []
    await api.manage("DELETE", "/functions/hello")
    assert (await api.manage("GET", "/triggers")).json()["data"] == []
