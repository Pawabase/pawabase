"""Two pingr processes on one Redis: messages and presence cross, stored messages are stored once, and a dead process leaves presence."""

import asyncio

import fakeredis
import pytest
from redis import asyncio as aioredis
from sillo_wire import Envelope

from pingr.connections.connection import Connection
from pingr.hub import Realtime
from pingr.platform.cluster import Cluster
from pingr.settings import Settings
from tests.conftest import Peer
from tests.helpers import FakePlatform


class Socket(Peer):
    """A hub peer: queued envelopes land in ``received``."""

    closed = False
    identity = None

    def start(self) -> None:
        return None

    def offer(self, envelope: Envelope) -> bool:
        return super().offer(envelope)


@pytest.fixture
async def process(monkeypatch):
    server = fakeredis.FakeServer()
    monkeypatch.setattr(aioredis, "from_url", lambda url, **kw: fakeredis.aioredis.FakeRedis(server=server, **kw))
    made = []

    async def make(**settings):
        client = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)
        options = {"redis_url": "redis://fake", "heartbeat_interval": 0.05, "presence_ttl": 0.4, **settings}
        realtime = Realtime(Settings(**options), platform=FakePlatform(), cluster=Cluster(client))
        await realtime.start()
        made.append(realtime)
        return realtime

    yield make
    for realtime in made:
        await realtime.stop()


async def until(check, timeout=5.0):
    async with asyncio.timeout(timeout):
        while not check():
            await asyncio.sleep(0.02)


async def join(realtime, name, channel="public:lobby"):
    connection = Connection(peer=Socket(name), env="dev", user_id=name, role="anon", auth={"authenticated": True})
    realtime.register(connection)
    await realtime.join(connection, channel)
    return connection


async def test_a_publication_reaches_subscribers_of_both_processes_once(process):
    a, b = await process(), await process()
    ada, bob = await join(a, "ada"), await join(b, "bob")
    await a.publish("dev", "public:lobby", "chat", {"n": 1})
    await until(lambda: ada.peer.received and bob.peer.received)
    await asyncio.sleep(0.2)
    assert [m["payload"] for m in ada.peer.received] == [{"n": 1}] == [m["payload"] for m in bob.peer.received]


async def test_presence_is_the_same_everywhere_and_a_late_process_learns_it(process):
    a, b = await process(), await process()
    ada = await join(a, "ada")
    await a.track(ada, "public:lobby", {"name": "Ada"})
    await until(lambda: b.presence_members("dev", "public:lobby"))
    late = await process()
    await until(lambda: late.presence_members("dev", "public:lobby"))
    assert late.presence_members("dev", "public:lobby") == a.presence_members("dev", "public:lobby")


async def test_people_connected_to_a_process_that_dies_leave_presence(process):
    a, b = await process(), await process()
    ada, bob = await join(a, "ada"), await join(b, "bob")
    await a.track(ada, "public:lobby", {})
    await b.track(bob, "public:lobby", {})
    await until(lambda: len(b.presence_members("dev", "public:lobby")) == 2)
    a.fanout._beat.cancel()  # a dies without a word
    await asyncio.sleep(0.6)
    bob.peer.received.clear()
    assert (await b.sweep())["presence_expired"] == 1
    assert [m["user_id"] for m in b.presence_members("dev", "public:lobby")] == ["bob"]
    assert bob.peer.received[-1]["leaves"][0]["user_id"] == "ada"


async def test_a_persons_connections_are_counted_across_processes(process):
    a, b = await process(max_connections_per_identity=1), await process(max_connections_per_identity=1)
    await a.admit(Connection(peer=Socket("x"), env="dev", user_id="7", role="anon", auth={}))
    with pytest.raises(Exception, match="too many connections"):
        await b.admit(Connection(peer=Socket("y"), env="dev", user_id="7", role="anon", auth={}))


async def test_changed_rules_are_forgotten_in_every_process(process):
    a, b = await process(), await process()
    await b.config("dev")
    a.forget_rules("dev")
    await until(lambda: b.store.version("dev") is None)
