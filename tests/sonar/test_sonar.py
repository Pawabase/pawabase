"""Sonar, the terminal app: how it draws, how it talks to the agent, and both screens driven end to end against a fake backend."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pawabase_sonar.app import FeedScreen, Sonar, TraceScreen
from pawabase_sonar.client import Backend, SonarError
from pawabase_sonar.format import ago, bar, duration, error_line, next_window, window_label

NOW = datetime.now(UTC)
FAILURES = [
    {
        "id": "flow:f1",
        "at": (NOW - timedelta(seconds=20)).isoformat(),
        "service": "flows",
        "env": "acme-shop-staging",
        "project": "acme-shop",
        "title": "flow payment_reconcile",
        "status": "failed",
        "kind": "FlowError",
        "message": "secret 'PAYSTACK_SECRET_KEY' is not set",
        "step": "key (secret.get)",
        "duration_ms": 3.2,
        "trace": "flow:f1",
    },
    {
        "id": "job:j2",
        "at": (NOW - timedelta(minutes=9)).isoformat(),
        "service": "jobs",
        "env": "market-dev",
        "project": "market",
        "title": "ExportJob → orders.csv",
        "status": "failed",
        "kind": "OSError",
        "message": "disk full",
        "step": "attempt 1 of 1",
        "duration_ms": 1.0,
        "trace": "job:j2",
    },
]
TRACE = {
    "id": "flow:f1",
    "request_id": None,
    "started_at": NOW.isoformat(),
    "duration_ms": 12.0,
    "status": "failed",
    "failed": [],
    "envs": ["acme-shop-staging"],
    "projects": ["acme-shop"],
    "nodes": [
        {
            "id": "flow:f1",
            "service": "flows",
            "name": "flow payment_reconcile",
            "status": "failed",
            "env": "acme-shop-staging",
            "start": NOW.isoformat(),
            "offset_ms": 0,
            "duration_ms": 12.0,
            "error": {"kind": "FlowError", "message": "secret missing", "step": "key (secret.get)"},
            "detail": {"trigger": "schedule"},
            "children": [
                {
                    "id": "step:1",
                    "service": "flows",
                    "name": "start (trigger.schedule)",
                    "status": "succeeded",
                    "offset_ms": 0,
                    "duration_ms": 0.2,
                    "error": None,
                    "detail": {},
                    "children": [],
                },
                {
                    "id": "step:2",
                    "service": "flows",
                    "name": "key (secret.get)",
                    "status": "failed",
                    "offset_ms": 1,
                    "duration_ms": 0.1,
                    "error": {"kind": "FlowError", "message": "secret missing"},
                    "detail": {},
                    "children": [],
                },
            ],
        },
    ],
}


def fake_backend(calls: list[str], *, status: int = 200) -> Backend:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.url.path}?{request.url.query.decode()}")
        assert request.headers["authorization"] == "Bearer pbag_read"
        if status != 200:
            return httpx.Response(status, json={"error": "x", "message": "refused"})
        if request.url.path.endswith("/traces/failures"):
            fresh = "after=" in request.url.query.decode()
            return httpx.Response(
                200,
                json={
                    "data": [] if fresh else FAILURES,
                    "counts": {"api": 0, "jobs": 1, "flows": 1, "webhooks": 0, "mail": 0},
                },
            )
        if request.url.path.endswith("/traces/top"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "service": "flows",
                            "env": "acme-shop-staging",
                            "what": "flow payment_reconcile",
                            "count": 27,
                            "project": "acme-shop",
                        }
                    ]
                },
            )
        return httpx.Response(200, json=TRACE)

    return Backend("https://api.test", "pbag_read", transport=httpx.MockTransport(handler))


def test_times_durations_and_windows_read_like_words():
    assert (
        ago((NOW - timedelta(seconds=12)).isoformat(), NOW) == "12s ago"
        and ago((NOW - timedelta(hours=3)).isoformat(), NOW) == "3h ago"
    )
    assert (
        duration(None) == "—"
        and duration(0) == "0ms"
        and duration(0.25) == "250µs"
        and duration(42) == "42ms"
        and duration(1500) == "1.50s"
    )
    assert (
        window_label(60) == "1h"
        and window_label(1440) == "1 day"
        and window_label(10080) == "7 days"
        and next_window(10080) == 15
    )


def test_a_waterfall_bar_places_a_step_in_the_whole_trace():
    assert bar(0, 50, 100, width=10).plain == "█████·····"
    assert bar(90, 1, 100, width=10).plain == "·········█"  # a short step is still one cell
    assert bar(None, 5, 100, width=4).plain == "····"


def test_an_error_line_shows_the_kind_and_cuts_a_long_message():
    line = error_line({"kind": "FlowError", "message": "x" * 200}, width=20)
    assert (
        line.plain.startswith("FlowError: ")
        and line.plain.endswith("…")
        and len(line.plain) == len("FlowError: ") + 20
    )


async def test_the_client_reads_with_the_key_and_says_why_it_was_refused():
    calls: list[str] = []
    backend = fake_backend(calls)
    answer = await backend.failures(
        minutes=60, project="acme-shop", services=["jobs", "flows"], query="disk"
    )
    assert answer["data"][0]["id"] == "flow:f1"
    assert (
        "project=acme-shop" in calls[-1]
        and "service=jobs%2Cflows" in calls[-1]
        and "q=disk" in calls[-1]
        and "after" not in calls[-1]
    )
    await backend.close()
    refused = fake_backend([], status=401)
    with pytest.raises(SonarError, match="key was refused"):
        await refused.failures(minutes=60)
    await refused.close()


async def test_the_feed_and_a_trace_end_to_end():
    calls: list[str] = []
    app = Sonar(fake_backend(calls), minutes=60)
    async with app.run_test(size=(180, 46)) as pilot:
        await pilot.pause(0.5)
        feed = app.screen
        assert isinstance(feed, FeedScreen) and [i["id"] for i in feed.items] == [
            "flow:f1",
            "job:j2",
        ]
        await pilot.press("2")
        await pilot.pause(0.3)
        assert "service=jobs" in calls[-2] or "service=jobs" in calls[-1]
        await pilot.press("0", "slash", *"disk", "enter")
        await pilot.pause(0.3)
        assert any("q=disk" in c for c in calls)
        await pilot.press("c", "enter")
        await pilot.pause(0.5)
        trace = app.screen
        assert isinstance(trace, TraceScreen) and trace.ref == "flow:f1"
        assert set(trace.by_id) == {"flow:f1", "step:1", "step:2"}
        await pilot.press("e")
        await pilot.press("escape")
        await pilot.pause(0.2)
        assert isinstance(app.screen, FeedScreen)
        await pilot.press("t", *"job:j2", "enter")
        await pilot.pause(0.3)
        assert isinstance(app.screen, TraceScreen) and app.screen.ref == "job:j2"
