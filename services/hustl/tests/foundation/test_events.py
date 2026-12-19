"""The platform event bus over the instance's Redis stream."""

import asyncio

import fakeredis
from gatekit.events import EventBus, consume


async def test_publish_only_buses_do_not_consume():
    """The backlog is a work queue: every started transport drains it. A
    service that only publishes (the API with a separate worker, Accounts)
    must not take events off it, or they are lost to a process with no
    handlers."""
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    received: list[str] = []
    publishers = [EventBus(name, redis) for name in ("api", "akountz", "scheduler")]
    stop = asyncio.Event()

    async def handle(event):
        received.append(event["type"])

    task = asyncio.create_task(consume(redis, "worker", "worker-1", handle))
    try:
        await asyncio.sleep(0.05)
        for i in range(12):
            await publishers[i % 3].emit("e", f"e.{i}", {})
        for _ in range(100):
            if len(received) == 12:
                break
            await asyncio.sleep(0.05)
    finally:
        task.cancel()
        stop.set()
        await asyncio.gather(task, return_exceptions=True)
        await redis.aclose()
    assert sorted(received) == sorted(f"e.{i}" for i in range(12))


async def test_handlers_added_after_start_still_consume():
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    bus = EventBus("api", redis)
    received: list[str] = []

    async def handle(event):
        received.append(event["type"])

    task = asyncio.create_task(consume(redis, "api", "api-1", handle))
    try:
        await asyncio.sleep(0.05)
        await bus.emit("e", "late.subscriber", {})
        for _ in range(100):
            if received:
                break
            await asyncio.sleep(0.05)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await redis.aclose()
    assert received == ["late.subscriber"]
