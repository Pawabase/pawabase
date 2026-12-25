"""What Analytics reads about FLOWRUN, from runs whose numbers are known."""

import itertools
from datetime import UTC, datetime, timedelta

from flowrun.events.models import EventLog
from flowrun.flows.models import FlowRun

ENV = "/flows/v1/manage"
numbers = itertools.count()


async def run(flow, status="succeeded", ms=10.0, trigger="http", error=None):
    return await FlowRun.create(id=f"insight-{next(numbers)}", flow=flow, trigger=trigger, status=status, duration_ms=ms, error=error)


async def test_runs_events_and_failures_are_counted(api):
    for ms in range(1, 101):
        await run("quote", ms=float(ms))
    for _ in range(3):
        await run("send", "failed", trigger="event", error="Not enough money")
    old = await run("quote")
    await FlowRun.filter(id=old.id).update(created_at=datetime.now(UTC) - timedelta(minutes=90))
    for n in range(4):
        await EventLog.create(event_id=f"in-{n}", name="order.paid" if n else "order.made", source="test", occurred_at="2026-01-01T00:00:00Z")
    found = await api.studio.get(f"{ENV}/flow-insights", params={"minutes": 60})
    runs = found["runs"]
    assert (runs["total"], runs["failed"], runs["previous"]) == (103, 3, {"runs": 1, "failed": 0})
    assert sum(p["succeeded"] for p in runs["series"]) == 100 and sum(p["failed"] for p in runs["series"]) == 3
    quote = runs["by_flow"][0]
    assert (quote["flow"], quote["runs"], quote["avg_ms"], quote["p95_ms"], quote["max_ms"]) == ("quote", 100, 50.5, 95.0, 100.0)
    assert [(t["name"], t["runs"], t["failed"]) for t in runs["by_trigger"]] == [("http", 100, 0), ("event", 3, 3)]
    [failure] = runs["failures"]
    assert (failure["flow"], failure["error"], failure["trigger"], failure["count"]) == ("send", "Not enough money", "event", 3)
    assert found["events"]["total"] == 4 and found["events"]["top"][0] == {"name": "order.paid", "count": 3}
    assert found["webhooks"]["total"] == 0
    for minutes in (15, 1440, 20160):
        wider = await api.studio.get(f"{ENV}/flow-insights", params={"minutes": minutes})
        assert sum(p["succeeded"] + p["failed"] for p in wider["runs"]["series"]) == wider["runs"]["total"]
