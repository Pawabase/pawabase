"""The instance's event stream: record changes, definitions and environments, handled once however many processes run."""

import asyncio
import json

from gatekit import consume

from pingr.channels.models import RealtimeChannelConfig
from pingr.messaging.models import RealtimeMessage
from pingr.records.changes import GROUP

ENV = "development"
OPEN = {"enabled": True, "policy": "public"}
ORDERS = {"name": "orders", "fields": [{"name": "total", "type": "integer"}], "realtime": True, "operations": {"list": OPEN, "get": OPEN}}


async def watcher(api):
    return await api.connection("1", channels={"resource:orders": {}})


async def test_a_change_read_from_the_stream_reaches_its_subscribers(api):
    api.tablo.define(ORDERS)
    ada = await watcher(api)
    row = api.tablo.rows["orders"]["1"] = {"id": "1", "total": 5}
    reader = asyncio.create_task(consume(api.redis, GROUP, "p1", api.pingr.changes.handle))
    while not await api.redis.exists("pawabase:events") or not await api.redis.xinfo_groups("pawabase:events"):
        await asyncio.sleep(0.01)
    event = {"id": "e1", "env": ENV, "type": "orders.created", "data": {"resource": "orders", "change": "created", "record": row, "realtime": True, "events": False}}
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
    await api.pingr.environments.state(ENV)  # cached while tablo has no resources
    api.tablo.define(ORDERS)
    await asyncio.sleep(1.1)
    ada = await watcher(api)
    await api.create("orders", "1", total=1)
    assert len(ada.peer.received) == 1


async def test_when_tablo_is_away_nothing_unchecked_is_sent(api):
    api.tablo.define(ORDERS)
    ada = await watcher(api)
    await api.pingr.environments.state(ENV)
    row = {"id": "1", "total": 5}
    api.tablo.down = True
    await api.changed("orders", "created", row)
    assert ada.peer.received == []


async def test_a_definition_change_is_seen_at_once(api):
    api.tablo.define(ORDERS)
    assert [c["pattern"] for c in (await api.pingr.environments.realtime_settings(ENV))["channels"]] == ["resource:orders"]
    api.tablo.define({**ORDERS, "realtime": False})
    await api.pingr.changes.handle({"id": "d", "env": ENV, "type": "resource.updated", "data": {"name": "orders"}})
    assert (await api.pingr.environments.realtime_settings(ENV))["channels"] == []


async def test_deleting_an_environment_removes_its_rows_and_no_others(api):
    for env in (ENV, "production"):
        await api.pingr.in_db(lambda env=env: RealtimeChannelConfig.create(env=env, pattern="a:*"))
        await api.pingr.in_db(lambda env=env: RealtimeMessage.create(env=env, channel="a:1", event="e", seq=1))
    await api.pingr.changes.handle({"id": "x", "env": ENV, "type": "environment.deleted", "data": {"environment": ENV}})
    for model in (RealtimeChannelConfig, RealtimeMessage):
        assert await api.pingr.in_db(lambda model=model: model.all().values_list("env", flat=True)) == ["production"]
