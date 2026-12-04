"""Several server processes acting as one server (core/cluster.py), each process played by its own Cluster on a shared fake Redis."""

import asyncio

import fakeredis
import pytest

from pawabase_server.core import cluster as cluster_mod
from pawabase_server.core.cluster import Cluster, merge_sum, process_count
from pawabase_server.routes.public.internal import merge_latency, merge_projects
from pawabase_server.routes.realtime.internal import _merge_channels
from pawabase_server.settings import Settings


@pytest.fixture
async def processes():
    server = fakeredis.FakeServer()
    made = []

    async def make(count=2):
        for index in range(count):
            client = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)
            member = Cluster(size=count, index=index, namespace="test", client=client)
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
    lone = Cluster(size=1, redis_url="redis://unused")
    assert not lone.active and lone.primary
    lone.on("question", lambda payload: {"answer": 42})
    await lone.start()  # connects to nothing
    assert await lone.gather("question") == [{"answer": 42}]
    lone.announce("anything")  # does nothing, raises nothing
    assert await lone.gather("question", here=False) == []


async def test_several_processes_without_redis_stay_inert():
    assert not Cluster(size=4).active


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


async def test_environment_changes_are_announced(processes, monkeypatch):
    from pawabase_server.environments import state

    a, b = await processes(2)
    seen = []
    b.on("envs.recheck", lambda payload: seen.append("recheck"))
    b.on("envs.forget", lambda payload: seen.append(payload["env"]))
    monkeypatch.setattr(cluster_mod, "_current", a)
    state.recheck()
    cache = state.EnvironmentCache.__new__(state.EnvironmentCache)
    cache._states, cache._checked, cache._versions, cache._version_states = {}, {}, {}, {}
    cache.forget("staging")
    assert await until(lambda: seen == ["recheck", "staging"])


def test_process_count_needs_redis_and_postgres():
    pg = "postgres://u:p@db/pawabase"
    base = dict(_env_file=None, app_env="testing")
    assert process_count(Settings(**base, server_processes=1)) == 1
    assert process_count(Settings(**base, server_processes=4, database_url=pg)) == 1  # no Redis
    assert (
        process_count(
            Settings(
                **base, server_processes=4, redis_url="redis://r", database_url="sqlite://x.db"
            )
        )
        == 1
    )
    assert (
        process_count(Settings(**base, server_processes=4, redis_url="redis://r", database_url=pg))
        == 4
    )
    assert (
        process_count(Settings(**base, server_processes=0, redis_url="redis://r", database_url=pg))
        >= 1
    )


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
    latency = merge_latency(
        [
            {
                "api": {
                    "requests": 10,
                    "mean_ms": 2.0,
                    "max_ms": 5.0,
                    "histogram": {"<=5": 10},
                    "statuses": {"200": 10},
                }
            },
            {
                "api": {
                    "requests": 30,
                    "mean_ms": 6.0,
                    "max_ms": 9.0,
                    "histogram": {"<=5": 5, "<=10": 25},
                    "statuses": {"200": 30},
                }
            },
        ]
    )["api"]
    assert latency["requests"] == 40 and latency["mean_ms"] == 5.0 and latency["max_ms"] == 9.0
    assert latency["histogram"] == {"<=5": 15, "<=10": 25} and latency["statuses"] == {"200": 40}
    projects = merge_projects(
        [
            {"p": {"version": 1, "connections": {"active": 2, "limit": 5}}},
            {"p": {"version": 1, "connections": {"active": 1, "limit": 5}}},
        ]
    )
    assert projects["p"]["connections"] == {"active": 3, "limit": 5}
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


def test_project_databases_hold_no_idle_connections_in_any_process():
    base = dict(_env_file=None, app_env="testing")
    url = "postgres://u:p@db/env"
    alone = Settings(**base)
    # one process (a worker, the scheduler, the agent, a one-CPU server) still lets a quiet project's connections go
    assert alone.tuned(url, data=True) == url + "?minsize=0&max_inactive_connection_lifetime=60.0"
    assert alone.tuned(url) == url  # the platform's own database keeps the driver's defaults
    shared = Settings(**base, process_count=4)
    assert shared.tuned(url) == url + "?minsize=1&maxsize=2"
    assert (
        shared.tuned(url, data=True)
        == url + "?minsize=0&maxsize=2&max_inactive_connection_lifetime=60.0"
    )
    chosen = Settings(**base, process_count=4, db_pool_min=2)
    assert "minsize=2" in chosen.tuned(url, data=True)


def test_the_platform_database_keeps_one_idle_connection_per_process_by_default():
    from pawabase_server.db.database import database_config

    base = dict(_env_file=None, app_env="testing", database_url="postgres://u:p@db/platform")
    alone = database_config(Settings(**base))
    assert (alone.pool_size, alone.max_overflow) == (1, 4)  # not Sillo's five held open for good
    capped = database_config(Settings(**base, db_pool_min=0, db_pool_max=3))
    assert (capped.pool_size, capped.max_overflow) == (0, 3)


def test_the_connection_budget_is_divided_between_processes_never_multiplied():
    base = dict(_env_file=None, app_env="testing")
    for processes in (1, 4, 8, 16):
        per = Settings(**base, process_count=processes, db_pool_max=32).pool_bounds()
        assert per is not None
        assert per[1] * processes <= 32
    # a budget smaller than the process count still leaves each process one connection
    assert Settings(**base, process_count=8, db_pool_max=4).pool_bounds()[1] == 1
    # unset, the budget grows with the processes: two each
    assert Settings(**base, process_count=8).pool_bounds()[1] == 2
