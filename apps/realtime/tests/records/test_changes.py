"""The instance's event stream: record changes and definitions, handled once however many processes run."""

import asyncio
import json

from gatekit import consume
from realtime.records.changes import GROUP

OPEN = {"enabled": True, "policy": "public"}
ORDERS = {"name": "orders", "fields": [{"name": "total", "type": "integer"}], "realtime": True, "operations": {"list": OPEN, "get": OPEN}}


async def watcher(api):
    return await api.connection("1", channels={"resource:orders": {}})


async def test_a_change_read_from_the_stream_reaches_its_subscribers(api):
    api.tablo.define(ORDERS)
    ada = await watcher(api)
    row = api.tablo.rows["orders"]["1"] = {"id": "1", "total": 5}
    reader = asyncio.create_task(consume(api.redis, GROUP, "p1", api.realtime.changes.handle))
    while not await api.redis.exists("pawabase:events") or not await api.redis.xinfo_groups("pawabase:events"):
        await asyncio.sleep(0.01)
    event = {"id": "e1", "type": "orders.created", "data": {"resource": "orders", "change": "created", "record": row, "realtime": True, "events": False}}
    await api.redis.xadd("pawabase:events", {"event": json.dumps(event)})
    async with asyncio.timeout(5):
        while not ada.peer.received:
            await asyncio.sleep(0.01)
    reader.cancel()
    message = ada.peer.received[0]
    assert message["channel"] == "resource:orders" and message["event"] == "created"
    assert message["payload"] == {"resource": "orders", "change": "created", "record": row}


async def test_an_event_delivered_twice_is_published_once(api):
    api.tablo.define(ORDERS)
    ada = await watcher(api)
    row = api.tablo.rows["orders"]["1"] = {"id": "1", "total": 5}
    for _ in range(2):
        await api.changed("orders", "created", row, id="same")
    assert len(ada.peer.received) == 1


async def test_a_change_not_meant_for_realtime_is_ignored(api):
    api.tablo.define({**ORDERS, "realtime": False})
    ada = await watcher(api)
    await api.create("orders", "1", total=1)
    assert ada.peer.received == []


async def test_a_resource_switched_on_moments_ago_is_delivered_at_once(api):
    await api.realtime.instance.state()  # cached while tablo has no resources
    api.tablo.define(ORDERS)
    await asyncio.sleep(1.1)
    ada = await watcher(api)
    await api.create("orders", "1", total=1)
    assert len(ada.peer.received) == 1


async def test_when_tablo_is_away_nothing_unchecked_is_sent(api):
    api.tablo.define(ORDERS)
    ada = await watcher(api)
    await api.realtime.instance.state()
    row = {"id": "1", "total": 5}
    api.tablo.down = True
    await api.changed("orders", "created", row)
    assert ada.peer.received == []


async def test_a_definition_change_is_seen_at_once(api):
    api.tablo.define(ORDERS)
    assert [c["pattern"] for c in (await api.realtime.instance.realtime_settings())["channels"]] == ["resource:orders"]
    api.tablo.define({**ORDERS, "realtime": False})
    await api.realtime.changes.handle({"id": "d", "type": "resource.updated", "data": {"name": "orders"}})
    assert (await api.realtime.instance.realtime_settings())["channels"] == []
