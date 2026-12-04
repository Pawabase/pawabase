import asyncio

import pytest

from pawabase_server.edge.key_resolver import KeyRejected, KeyResolver


class CountingCache:
    def __init__(self):
        self.data, self.gets = {}, 0

    async def get(self, key):
        self.gets += 1
        return self.data.get(key)

    async def set(self, key, value, ttl=None):
        self.data[key] = value

    async def delete(self, key):
        self.data.pop(key, None)


def make(local_ttl, clock):
    async def lookup(raw, env, *a):
        if raw == "bad":
            raise KeyRejected("nope")
        return {"project": "p", "environment": "e", "role": "anon", "key_id": raw}

    resolver = KeyResolver(lookup, cache=CountingCache(), ttl=30, local_ttl=local_ttl, clock=clock)
    return resolver


def test_a_busy_key_asks_the_shared_cache_once_per_local_ttl(monkeypatch):
    now = [100.0]
    resolver = make(1.0, lambda: now[0])
    seen = []
    monkeypatch.setattr(resolver, "_context", lambda info: seen.append(info) or info)

    async def run():
        for _ in range(50):
            await resolver.resolve("k", env="e")
        first = resolver.cache.gets
        now[0] += 1.5
        await resolver.resolve("k", env="e")
        return first, resolver.cache.gets

    first, after = asyncio.run(run())
    assert first == 1  # the first call found nothing; the other 49 were answered here
    assert after == 2  # once the local answer expired, the shared cache was asked again
    assert resolver.local_hits == 49


def test_local_ttl_zero_asks_every_time(monkeypatch):
    resolver = make(0.0, lambda: 1.0)
    monkeypatch.setattr(resolver, "_context", lambda info: info)

    async def run():
        for _ in range(5):
            await resolver.resolve("k", env="e")

    asyncio.run(run())
    assert resolver.cache.gets == 5 and resolver.local_hits == 0


def test_a_rejected_key_stays_rejected_locally(monkeypatch):
    resolver = make(1.0, lambda: 1.0)
    monkeypatch.setattr(resolver, "_context", lambda info: info)

    async def run():
        for _ in range(3):
            with pytest.raises(KeyRejected):
                await resolver.resolve("bad", env="e")

    asyncio.run(run())
    assert resolver.cache.gets <= 2
