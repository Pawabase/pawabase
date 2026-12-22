"""Studio asks the database for a request's runs, events and jobs, for counts, and for the charts' numbers; nothing is sorted out afterwards."""

import itertools
from datetime import UTC, datetime, timedelta

from flowrun.events.models import EventLog
from flowrun.flows.models import FlowRun
from flowrun.jobs.models import JobRun

ENV = "/flows/v1/manage"
numbers = itertools.count()


async def make(flow, status, request_id=None, when=None):
    run = await FlowRun.create(id=f"run-{next(numbers)}", flow=flow, trigger="http", status=status, request_id=request_id)
    if when is not None:
        await FlowRun.filter(id=run.id).update(created_at=when)
    return run


async def test_lists_keep_to_a_request_a_status_and_a_window(api):
    old = datetime.now(UTC) - timedelta(days=3)
    await make("a", "succeeded", "req-1")
    await make("a", "failed", "req-2")
    await make("b", "failed", "req-2")
    await make("a", "succeeded", None, when=old)
    await EventLog.create(event_id="ev-1", name="thing.happened", source="test", occurred_at="2026-01-01T00:00:00Z", request_id="req-1")
    await EventLog.create(event_id="ev-2", name="thing.happened", source="test", occurred_at="2026-01-01T00:00:00Z", request_id="req-2")
    await JobRun.create(id="job-1", queue="default", job="Thing", request_id="req-1")

    runs = (await api.studio.get(f"{ENV}/flow-runs?request_id=req-2"))["data"]
    assert sorted(run["flow"] for run in runs) == ["a", "b"]
    assert [e["event_id"] for e in (await api.studio.get(f"{ENV}/events?request_id=req-1"))["data"]] == ["ev-1"]
    assert [j["id"] for j in (await api.studio.get(f"{ENV}/jobs?request_id=req-1"))["data"]] == ["job-1"]
    assert (await api.studio.get(f"{ENV}/flow-runs?request_id=nothing"))["data"] == []

    day = (datetime.now(UTC) - timedelta(days=1)).isoformat().replace("+00:00", "Z")
    assert await api.studio.get(f"{ENV}/flow-runs?count=1&since={day}") == {"total": 3}
    assert await api.studio.get(f"{ENV}/flow-runs?count=1&since={day}&status=failed") == {"total": 2}
    assert await api.studio.get(f"{ENV}/flow-runs?count=1") == {"total": 4}


async def test_the_charts_numbers_are_counted_by_the_database(api):
    now = datetime.now(UTC)
    await make("a", "succeeded", when=now - timedelta(minutes=10))
    await make("a", "failed", when=now - timedelta(minutes=5))
    await make("b", "succeeded", when=now - timedelta(days=2))
    since = (now - timedelta(days=3)).isoformat()
    start = (now - timedelta(days=1)).isoformat()
    stats = await api.studio.get(f"{ENV}/flow-stats", params={"since": since, "start": start, "step_seconds": "3600"})
    assert sum(item["runs"] for item in stats["buckets"]) == 3
    assert sum(item["failed"] for item in stats["buckets"]) == 1
    assert stats["top_flows"] == [{"name": "a", "count": 2}]  # only the last day
    assert [f["flow"] for f in stats["failures"]] == ["a"]
