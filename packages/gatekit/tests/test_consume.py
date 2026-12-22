"""The stream reader hands every event to its handler, together when asked to, and acknowledges what was handled."""

import asyncio

from gatekit import events


class FakeRedis:
    def __init__(self, entries):
        self.entries, self.acked = list(entries), []

    async def xgroup_create(self, *a, **k):
        return True

    async def xautoclaim(self, *a, **k):
        return ("0-0", [], [])

    async def xreadgroup(self, group, consumer, streams, count=None, block=None):
        if not self.entries:
            await asyncio.sleep(0.01)
            return []
        batch, self.entries = self.entries[:count], self.entries[count:]
        return [(events.STREAM, batch)]

    async def xack(self, stream, group, *ids):
        self.acked.extend(ids)


def entry(n):
    return (f"{n}-0", {"data": '{"id": "%d", "type": "t", "source": "s"}' % n})


async def run(redis, handle, **kw):
    task = asyncio.create_task(events.consume(redis, "g", "c", handle, **kw))
    for _ in range(100):
        await asyncio.sleep(0.02)
        if len(redis.acked) >= 3 and not redis.entries:
            break
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_events_are_handled_one_after_another_by_default(monkeypatch):
    monkeypatch.setattr(events, "decode_event", lambda fields: fields)
    running = peak = 0

    async def handle(event):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1

    redis = FakeRedis([entry(1), entry(2), entry(3)])
    await run(redis, handle)
    assert peak == 1 and sorted(redis.acked) == ["1-0", "2-0", "3-0"]


async def test_a_batch_is_handled_together_when_parallel_and_a_failure_stays_unacknowledged(monkeypatch):
    monkeypatch.setattr(events, "decode_event", lambda fields: fields)
    running = peak = 0

    async def handle(event):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.05)
        running -= 1
        if '"id": "2"' in event["data"]:
            raise RuntimeError("boom")

    redis = FakeRedis([entry(1), entry(2), entry(3)])
    await run(redis, handle, parallel=5)
    assert peak == 3
    assert sorted(redis.acked) == ["1-0", "3-0"]  # the one that raised is left to be claimed again
