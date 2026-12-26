"""What happens around a call that never ends. Spin itself is answered for."""

from __future__ import annotations

import asyncio

import httpx

from functions.runtime.manager import Runtime
from functions.runtime.network import blocks_private
from functions.settings import Settings

HEAD = {"code": "", "env": {}, "user": None, "method": "GET", "url": "http://localhost/", "path": "/", "headers": {}}


async def test_a_call_out_of_time_is_refused_and_its_runtime_replaced():
    async def never(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(60)
        raise AssertionError("not reached")

    runtime = Runtime(Settings(timeout=1), transport=httpx.MockTransport(never))
    answer = await runtime.run(HEAD, b"")
    assert (answer.status, answer.failed) == (504, True)
    assert runtime.current.worn.is_set() and runtime.current.calls == 0
    await runtime.stop()


async def test_a_retired_runtime_finishes_its_other_calls():
    done = asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response:
        await done.wait()
        return httpx.Response(200, headers={"x-pawabase-logs": "W10="}, text="done")

    class Alive:
        returncode, pid = None, 0

    runtime = Runtime(Settings(timeout=5), transport=httpx.MockTransport(slow))
    old, ended = runtime.current, asyncio.Event()
    old.process = Alive()

    async def end() -> None:
        ended.set()

    old.end = end
    call = asyncio.create_task(runtime.run(HEAD, b""))
    await asyncio.sleep(0.05)
    retiring = asyncio.create_task(runtime._retire(old))
    await asyncio.sleep(0.2)
    assert not ended.is_set()
    done.set()
    assert (await call).body == b"done"
    await retiring
    assert ended.is_set()


def test_private_addresses_are_refused_unless_the_project_is_at_one():
    outside = {
        url: blocks_private(Settings(project_url=url))
        for url in ("https://shop.pawabase.com", "http://localhost:18090", "http://192.168.1.4", "http://a.localhost")
    }
    assert list(outside.values()) == [True, False, False, False]
