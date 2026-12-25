"""What Studio's Logs, Traffic and Analytics pages read, from traffic whose numbers are known. The same on both engines."""

from __future__ import annotations

import asyncio
import datetime as dt
import json

import pytest
from test_service import database  # noqa: F401 - a fixture

from logs.collect import edge, ingest
from logs.collect.live import Hub
from logs.core import Core
from logs.read import observe, search, stats
from logs.settings import Settings
from logs.store import lite, retention, schema
from logs.watch import alerts, detect, outbox

NOW = dt.datetime.now(dt.UTC)


def line(status: int = 200, path: str = "/rest/v1/orders", method: str = "GET", ago: float = 60, ms: float = 5, **more) -> bytes:
    return json.dumps({"RouterName": "tablo@file", "RequestHost": "p.example.com", "RequestPath": path, "RequestMethod": method, "DownstreamStatus": status, "Duration": int(ms * 1e6), "OriginDuration": int(ms * 5e5),
                       "StartUTC": (NOW - dt.timedelta(seconds=ago)).isoformat().replace("+00:00", "Z"), "DownstreamContentSize": 100, "request_X-Forwarded-For": "1.2.3.4", **more}).encode()  # fmt: skip


@pytest.fixture
async def core(database):  # noqa: F811
    core = Core(Settings(database_url=database, private_webhooks=True))
    core.lead = lambda: asyncio.sleep(0)  # the tests do the background work themselves
    await core.start()
    yield core
    await core.close()


async def receive(core: Core, lines: list[bytes], start: int = 0) -> None:
    await edge.receive(core.pool, Hub(), core.settings, "front", 1, start, start + 1, lines)


async def traffic(core: Core) -> None:
    await receive(core, [line() for _ in range(8)] + [line(404, "/rest/v1/nope"), line(500, "/auth/v1/sign-in", "POST", ms=700, **{"request_X-Request-Id": "r-1", "request_X-Forwarded-For": "9.9.9.9"})])


async def test_totals_charts_and_top_lists(core):
    await traffic(core)
    for minutes in (60, 1440, 10080, 43200):
        found = await stats.overview(core.pool, minutes)
        assert found["totals"]["requests"] == 10 and found["totals"]["server_errors"] == 1 and found["totals"]["client_errors"] == 1
        assert sum(p["requests"] for p in found["series"]) == 10
        assert 2 <= found["totals"]["p50_ms"] <= 5 and found["totals"]["p99_ms"] > 500
    assert found["by_status"] == {"2xx": 8, "4xx": 1, "5xx": 1} and found["by_service"][0]["service"] == "tablo"
    alone = await stats.overview(core.pool, 60, "idhub")
    assert alone["totals"]["requests"] == 1
    together = {s["service"]: s for s in (await stats.overview(core.pool, 60, each=True))["by_service"]}
    assert [p["requests"] for p in together["idhub"]["series"]] == [p["requests"] for p in alone["series"]]
    for order in stats.ORDERS:
        assert sum(r["n"] for r in await stats.breakdown(core.pool, 60, "route", order)) == 10
    assert (await stats.breakdown(core.pool, 60, "route", "slowest"))[0]["name"].startswith("idhub POST")
    assert {r["name"]: r["n"] for r in await stats.breakdown(core.pool, 60, "ip")} == {"1.2.3.4": 9, "9.9.9.9": 1}
    assert (await stats.one(core.pool, 60, "ip", "1.2.3.4"))["totals"]["requests"] == 9
    assert [(d["requests"], d["errors"]) for d in await stats.usage(core.pool, 3)][-1][0] in (10, 9, 1) and sum(d["requests"] for d in await stats.usage(core.pool, 3)) == 10


async def test_a_piece_read_twice_counts_once_and_later_ones_add_up(core):
    await receive(core, [line()])
    await receive(core, [line()])
    assert (await stats.overview(core.pool, 60))["totals"]["requests"] == 1
    await receive(core, [line(), line()], start=1)
    assert (await stats.overview(core.pool, 60))["totals"]["requests"] == 3


@pytest.mark.parametrize(("text", "n"), [("", 10), ("status:5xx", 1), ("status:>=400", 2), ("-status:404", 9), ("path:SIGN-IN", 1), ("service:tablo,idhub", 10), ("service:idhub", 1), ("route:/rest/*", 9), ("method:post", 1),
                                         ("duration:>500", 1), ("ip:9.9.9.9", 1), ("user:none", 10), ("nope", 1), ("path:%", 0)])  # fmt: skip
async def test_searching_requests(core, text, n):
    await traffic(core)
    found = await search.requests(core.pool, NOW - dt.timedelta(hours=1), NOW + dt.timedelta(minutes=1), text, 100, facets=True)
    assert len(found["data"]) == n
    if not text:
        assert {f["value"]: f["n"] for f in found["facets"]["status"]} == {"200": 8, "404": 1, "500": 1}


async def test_the_stream_pages_through_everything_once(core):
    await traffic(core)
    events = [{"ts": (NOW - dt.timedelta(seconds=30 + i)).isoformat(), "level": "error" if i == 0 else "info", "message": f"line {i}", "fields": {"i": i}} for i in range(7)]
    assert await ingest.logs(core.pool, core.hub, "tablo", events) == 7
    window = (NOW - dt.timedelta(hours=1), NOW + dt.timedelta(minutes=1))
    seen, before = [], None
    while True:
        page = await search.stream(core.pool, *window, "", 4, before)
        seen += [(i["kind"], i["id"]) for i in page["data"]]
        if not (before := page["next"]):
            break
    assert len(seen) == len(set(seen)) == 17
    volume = await search.volume(core.pool, *window, "")
    assert volume["total"] == 17 and sum(p["error"] for p in volume["series"]) == 2
    assert [i["message"] for i in (await search.stream(core.pool, *window, 'level:error message:"LINE"', 10))["data"]] == ["line 0"]
    assert len((await search.stream(core.pool, *window, "show:tablo", 100))["data"]) == 7


async def test_a_trace_says_who_and_an_error_is_grouped_resolved_and_comes_back(core):
    await traffic(core)
    assert await ingest.traces(core.pool, "idhub", [{"request_id": "r-1", "started_at": NOW.isoformat(), "status": 500, "duration_ms": 9.5, "user": "u1"}]) == 1
    told = await search.trace(core.pool, "r-1")
    assert told["requests"][0]["user_id"] == "u1" and told["services"][0]["data"]["user"] == "u1"
    since = NOW - dt.timedelta(days=1)
    (group,) = await search.errors(core.pool, "open", since, 10)
    assert group["n"] == group["recent"] == 1 and len(group["series"]) == 1 and dt.datetime.fromisoformat(group["series"][0]["t"])
    await core.pool.execute("UPDATE error_groups SET status = 'resolved', resolved_at = $2 WHERE id = $1", group["id"], NOW - dt.timedelta(seconds=50))
    assert await search.errors(core.pool, "open", since, 10) == []
    await receive(core, [line(500, "/auth/v1/sign-in", "POST", ago=1)], start=1)
    (again,) = await search.errors(core.pool, "all", since, 10)
    assert again["n"] == 2 and again["status"] == "open" and again["regressed_at"]


async def test_slow_statements_and_process_numbers(core):
    events = [{"ts": NOW.isoformat(), "level": "info", "message": "SELECT 1", "action": "db.query", "request_id": f"q-{i}", "fields": {"service": "tablo", "duration_ms": ms, "rows": 2}} for i, ms in enumerate((100, 300, 200))]
    await ingest.logs(core.pool, core.hub, "tablo", events)
    counted = [{"ts": NOW.isoformat(), "name": "db_queries", "value": 50}, {"ts": NOW.isoformat(), "name": "db_query_ms", "value": 1000}]
    await ingest.metrics(core.pool, "tablo", counted)
    found = await observe.slow_queries(core.pool, 60, 100, 10)
    (row,) = found["data"]
    assert row["calls"] == 3 and row["avg_ms"] == 200 and row["p95_ms"] == pytest.approx(290) and row["slowest_request"] == "q-1" and row["rows"] == 2
    assert found["total_queries"] == 50 and found["avg_ms"] == 20 and sum(p["slow"] for p in found["series"]) == 3
    await ingest.metrics(core.pool, "tablo", [{"ts": NOW.isoformat(), "name": "up", "value": 1}, {"ts": NOW.isoformat(), "name": "memory_mb", "value": 70}])
    (service,) = (await observe.compute(core.pool, 60))["services"]
    assert service["reporting"] and service["latest"]["memory_mb"] == 70
    assert await observe.catalogue(core.pool) == [{"name": "db_queries", "sources": ["tablo"]}, {"name": "db_query_ms", "sources": ["tablo"]}, {"name": "memory_mb", "sources": ["tablo"]}, {"name": "up", "sources": ["tablo"]}]
    assert (await observe.series(core.pool, "memory_mb", None, 60))["lines"][0]["mean"] == 70


async def test_alerts_fire_and_what_is_unusual_is_noticed(core, monkeypatch):
    await receive(core, [line(401, ago=5) for _ in range(60)])
    add = "INSERT INTO alert_rules (name, metric, threshold, webhook, secret) VALUES ($1, $2, $3, $4, $5)"
    await core.pool.execute(add, "many", "requests", 10.0, "http://127.0.0.1:1/x", "s")
    await core.pool.execute(add, "anything", "any", 0.0, None, None)
    assert await alerts.check(core.pool) == 1 and await alerts.check(core.pool) == 0
    now = dt.datetime.now(dt.UTC)
    assert await detect.once(core.pool, now - dt.timedelta(minutes=1), now) == (1, 0)
    assert await detect.once(core.pool, now, now + dt.timedelta(seconds=1)) == (0, 0)  # still the same one
    events = await core.pool.fetch("SELECT name, state FROM alert_events ORDER BY id")
    assert [(e["name"], e["state"]) for e in events[:2]] == [("many", "firing"), ("anything", "firing")]
    assert await outbox.flush(core.pool, True) == 1  # nobody answers there: it is tried again later
    waiting = await core.pool.fetchrow("SELECT attempts, error, next_at, failed_at FROM deliveries")
    assert waiting["attempts"] == 1 and waiting["error"] and waiting["next_at"] > now and waiting["failed_at"] is None
    sent = []

    async def send(http, url, body, *rest):
        sent.append(json.loads(body))

    monkeypatch.setattr(outbox, "send", send)
    await core.pool.execute("UPDATE deliveries SET next_at = $1", now)
    assert await outbox.flush(core.pool, True) == 1 and await outbox.flush(core.pool, True) == 0
    assert sent[0]["alert"] == "many" and await core.pool.fetchval("SELECT count(*) FROM alert_events WHERE delivered AND name = 'many'") == 1


async def test_old_rows_go_and_the_file_stays_small(core):
    await traffic(core)
    old = NOW - dt.timedelta(days=9)
    await core.pool.execute("INSERT INTO logs (ts, source, message) VALUES ($1, 'x', 'old')", old)
    assert await retention.sweep(core.pool, core.settings) == 1
    if isinstance(core.pool, lite.Pool):
        await ingest.logs(core.pool, core.hub, "x", [{"message": f"{i} " + "x" * 2000, "ts": (NOW - dt.timedelta(seconds=i)).isoformat()} for i in range(3000)])
        await retention.sweep(core.pool, Settings(max_mb=3))
        async with core.pool.acquire() as conn:
            assert await lite.used_mb(conn) <= 3
        left = await core.pool.fetchrow("SELECT count(*) AS n, max(ts) AS last FROM logs")
        assert 0 < left["n"] < 3000 and left["last"] == NOW  # the newest are the ones kept
        assert (await stats.overview(core.pool, 60))["totals"]["requests"] == 10  # the totals do not shrink


async def test_a_failed_write_leaves_nothing_and_the_next_one_works(core):
    with pytest.raises(ZeroDivisionError):
        async with core.pool.acquire() as conn, conn.transaction():
            await conn.execute("INSERT INTO metrics (ts, source, name, value) VALUES ($1, 'a', 'b', 1)", NOW)
            raise ZeroDivisionError
    assert await core.pool.fetchval("SELECT count(*) FROM metrics") == 0
    await asyncio.gather(*(ingest.metrics(core.pool, "a", [{"name": "b", "value": i}]) for i in range(20)))
    assert await core.pool.fetchval("SELECT count(*) FROM metrics") == 20
    assert schema.LAT[0] == "lat1"


async def test_a_route_answered_by_a_flow_is_flowruns_and_a_service_can_be_read_alone(core):
    await receive(core, [line() for _ in range(3)] + [line(path="/rest/v1/checkout", method="POST", ServiceName="flowrun@file") for _ in range(2)] + [line(500, path="/rest/v1/checkout", method="POST", ServiceName="flowrun@file")])
    assert {r["name"]: r["n"] for r in await stats.breakdown(core.pool, 60, "route")} == {"tablo GET /rest/v1/orders": 3, "flowrun POST /rest/v1/checkout": 3}
    mine = await stats.breakdown(core.pool, 60, "route", service="flowrun")
    assert [(r["name"], r["n"], r["share"]) for r in mine] == [("flowrun POST /rest/v1/checkout", 3, 1.0)]
    for window in (60, 1440, 10080, 20160):
        found = await stats.routes_over_time(core.pool, window, "flowrun")
        assert [(r["name"], sum(r["n"]), sum(r["failed"])) for r in found["routes"]] == [("flowrun POST /rest/v1/checkout", 3, 1)]
        assert len(found["times"]) == len(found["routes"][0]["n"])
    assert (await stats.routes_over_time(core.pool, 60, "storage_api"))["routes"] == []
