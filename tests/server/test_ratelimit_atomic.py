"""The rate limiter's Redis step is one atomic call: exact under concurrency, half the round trips."""

import asyncio

import pytest
from sillo.security import RateLimitConfig, RateLimitMiddleware

from pawabase_server.core.ratelimit import SharedRedisBackend, atomic_bucket

fakeredis = pytest.importorskip("fakeredis")
pytest.importorskip("lupa")


def make(limit=10, window=60):
    client = fakeredis.FakeAsyncRedis()
    backend = SharedRedisBackend(client)
    limiter = atomic_bucket(
        RateLimitMiddleware(RateLimitConfig(limit=limit, window=window, namespace="t", backend=backend, key_func=lambda c: "k"))
    )
    return client, backend, limiter


def test_exactly_the_limit_gets_through_even_when_everyone_arrives_at_once():
    async def run():
        _, backend, limiter = make(limit=10)
        results = await asyncio.gather(*[limiter._strategy.hit(backend, "t:k", 10, 60) for _ in range(60)])
        return sum(1 for r in results if r.allowed)

    assert asyncio.run(run()) == 10


def test_a_request_costs_one_redis_command_round_trip():
    async def run():
        client, backend, limiter = make()
        await limiter._strategy.hit(backend, "t:warm", 10, 60)  # the first call loads the script into Redis
        calls = []
        real = client.execute_command

        async def counting(*a, **k):
            calls.append(a[0])
            return await real(*a, **k)

        client.execute_command = counting
        await limiter._strategy.hit(backend, "t:k", 10, 60)
        return calls

    calls = asyncio.run(run())
    assert len(calls) == 1 and calls[0] in ("EVALSHA", b"EVALSHA", "EVAL", b"EVAL")


def test_denied_requests_say_when_to_retry_and_remaining_counts_down():
    async def run():
        _, backend, _ = make(limit=3, window=60)
        strategy = atomic_bucket(RateLimitMiddleware(RateLimitConfig(limit=3, window=60, namespace="t", backend=backend)))._strategy
        out = [await strategy.hit(backend, "t:z", 3, 60) for _ in range(5)]
        return out

    out = asyncio.run(run())
    assert [r.allowed for r in out] == [True, True, True, False, False]
    assert [r.remaining for r in out[:3]] == [2, 1, 0]
    assert out[3].retry_after >= 1


def test_the_memory_backend_still_uses_sillos_own_strategy():
    limiter = atomic_bucket(RateLimitMiddleware(RateLimitConfig(limit=2, window=60, namespace="m", backend="memory")))

    async def run():
        return [await limiter._strategy.hit(limiter._backend, "m:k", 2, 60) for _ in range(3)]

    assert [r.allowed for r in asyncio.run(run())] == [True, True, False]


def test_buckets_left_in_redis_by_the_old_limiter_are_understood():
    async def run():
        client, backend, _ = make(limit=5)
        import json
        import time
        await client.set("sillo:ratelimit:t:old", json.dumps({"tokens": 1.0, "last": time.time()}))
        strategy = atomic_bucket(RateLimitMiddleware(RateLimitConfig(limit=5, window=60, namespace="t", backend=backend)))._strategy
        return [await strategy.hit(backend, "t:old", 5, 60) for _ in range(2)]

    first, second = asyncio.run(run())
    assert first.allowed and not second.allowed
