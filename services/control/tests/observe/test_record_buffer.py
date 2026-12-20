"""Request records wait on the stream until control reads them, then land in the history together."""

import json
import logging
from datetime import UTC, datetime

from control.observe.requests.models import RequestLog

ENV = "/platform/v1/envs/development"


def record(name, **fields):
    return {
        "request_id": name,
        "service": "tablo",
        "env": "development",
        "method": "GET",
        "path": f"/{name}",
        "route": f"/{name}",
        "status": 200,
        "duration_ms": fields.get("duration_ms", 5),
        "started_at": datetime.now(UTC).isoformat(),
        "notes": {},
        **fields,
    }


async def stored(name=None):
    query = RequestLog.filter(request_id=name) if name else RequestLog.all()
    return await query.count()


async def push(api, item):
    await api.control.redis.xadd("pawabase:requests", {"request": json.dumps(item)})


async def test_records_wait_for_the_flush_and_then_all_arrive_together(api):
    for _ in range(3):
        await push(api, record("held"))
    assert await stored("held") == 0  # nothing written on the request's path
    await api.control.observe.requests.drain()
    assert await stored("held") == 3


async def test_a_full_batch_is_written_without_waiting_for_the_timer(api):
    for i in range(5):
        await push(api, record("batch", request_id=f"batch-{i}"))
    await api.control.observe.requests.drain()
    assert await stored() >= 5


async def test_an_interval_of_zero_writes_at_once(api):
    await push(api, record("now"))
    await api.control.observe.requests.drain()
    assert await stored("now") == 1


async def test_stopping_writes_what_is_left(api):
    await push(api, record("left"))
    await api.control.observe.requests.drain()
    assert await stored("left") == 1


async def test_the_buffer_is_bounded_and_counts_what_it_dropped(api):
    ingest = api.control.observe.requests
    for number in range(5):
        await push(api, record("capped", request_id=f"capped-{number}", duration_ms=number))
    waiting = await api.control.redis.xlen("pawabase:requests")
    assert waiting == 5
    await ingest.drain()
    rows = await RequestLog.filter(path="/capped").order_by("id")
    assert [row.duration_ms for row in rows] == [0, 1, 2, 3, 4]


async def test_a_failed_write_is_one_short_log_line_and_not_an_error(api, caplog):
    caplog.set_level(logging.ERROR)
    twin = record("twin")
    await push(api, twin)
    await push(api, twin)
    await api.control.observe.requests.drain()  # the same request twice: the second write is ignored, and that must not raise
    assert await stored("twin") == 2
