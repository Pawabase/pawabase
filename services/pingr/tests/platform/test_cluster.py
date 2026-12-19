"""Several server processes acting as one server (core/cluster.py), each process played by its own Cluster on a shared fake Redis."""

import asyncio

import fakeredis
import pytest

from pingr.inspection.routes import _merge_channels
from pingr.platform.cluster import Cluster, merge_sum


@pytest.fixture
async def processes():
    server = fakeredis.FakeServer()
    made = []

    async def make(count=2):
        for _ in range(count):
            client = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)
            member = Cluster(client, namespace="test")
            await member.start()
            made.append(member)
        await asyncio.sleep(0.05)  # let the subscriptions settle
        return made

    yield make
    for member in made:
        await member.stop()


async def until(check, timeout=2.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if check():
            return True
        await asyncio.sleep(0.02)
    return check()


async def test_a_lone_process_is_inert_and_answers_alone():
    lone = Cluster()
    assert not lone.active
    lone.on("question", lambda payload: {"answer": 42})
    await lone.start()  # connects to nothing
    assert await lone.gather("question") == [{"answer": 42}]
    lone.announce("anything")  # does nothing, raises nothing
    assert await lone.gather("question", here=False) == []


async def test_an_announcement_reaches_the_other_processes_but_not_the_sender(processes):
    a, b, c = await processes(3)
    heard = {"a": [], "b": [], "c": []}
    for name, member in (("a", a), ("b", b), ("c", c)):
        member.on("envs.forget", lambda payload, name=name: heard[name].append(payload["env"]))
    a.announce("envs.forget", {"env": "production"})
    assert await until(lambda: heard["b"] == ["production"] and heard["c"] == ["production"])
    assert heard["a"] == []


async def test_gather_asks_every_process_and_returns_this_ones_answer_first(processes):
    a, b, c = await processes(3)
    for index, member in enumerate((a, b, c)):
        member.on(
            "realtime.summary",
            lambda payload, index=index: {"connections": index + 1, "process": index},
        )
    answers = await a.gather("realtime.summary")
    assert answers[0]["process"] == 0
    assert sorted(x["process"] for x in answers) == [0, 1, 2]
    assert merge_sum(answers)["connections"] == 6


async def test_gather_does_not_wait_forever_for_a_process_that_stays_silent(processes):
    a, b = await processes(2)
    a.on("slow", lambda payload: "here")

    async def never(payload):
        await asyncio.sleep(10)

    b.on("slow", never)
    started = asyncio.get_running_loop().time()
    answers = await a.gather("slow", timeout=0.3)
    assert answers == ["here"]
    assert asyncio.get_running_loop().time() - started < 2


async def test_a_limit_is_counted_across_processes(processes):
    a, b = await processes(2)
    assert await a.acquire("realtime:env:production", 3)
    assert await b.acquire("realtime:env:production", 3)
    assert await a.acquire("realtime:env:production", 3)
    # The third slot is taken: no process may go over, whichever asks.
    assert not await b.acquire("realtime:env:production", 3)
    assert await a.held("realtime:env:production") == 3
    await b.release("realtime:env:production")
    assert await b.acquire("realtime:env:production", 3)


async def test_a_dead_process_gives_its_slots_back(processes):
    a, b = await processes(2)
    for _ in range(2):
        assert await b.acquire("edge:project:p1", 2)
    assert not await a.acquire("edge:project:p1", 2)
    # b dies without releasing: its heartbeat lapses.
    await b._redis.delete(b._alive(b.member))
    assert await a.acquire("edge:project:p1", 2)
    assert await a.held("edge:project:p1") == 1


def test_reports_merge_the_way_studio_reads_them():
    assert merge_sum(
        [
            {"a": 1, "b": {"c": 2}, "names": ["x"], "draining": False},
            {"a": 2, "b": {"c": 3}, "names": ["y"], "draining": True},
        ]
    ) == {
        "a": 3,
        "b": {"c": 5},
        "names": ["x", "y"],
        "draining": True,
    }
    traffic = {"published": 0, "delivered": 0, "last_at": None}
    channels = _merge_channels(
        [
            [
                {
                    "env": "e",
                    "channel": "orders",
                    "subscribers": 2,
                    "presence": 3,
                    "published": 5,
                    "delivered": 10,
                    "last_at": 100.0,
                }
            ],
            [
                {
                    "env": "e",
                    "channel": "orders",
                    "subscribers": 1,
                    "presence": 3,
                    "published": 0,
                    "delivered": 5,
                    "last_at": 120.0,
                },
                {"env": "e", "channel": "chat", "subscribers": 4, "presence": 0, **traffic},
            ],
        ]
    )
    # Subscribers and traffic add up across processes; presence is replicated; the last activity is the latest seen.
    assert channels == [
        {"env": "e", "channel": "chat", "subscribers": 4, "presence": 0, **traffic},
        {
            "env": "e",
            "channel": "orders",
            "subscribers": 3,
            "presence": 3,
            "published": 5,
            "delivered": 15,
            "last_at": 120.0,
        },
    ]
