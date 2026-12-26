"""Keeping Spin running beside the service, and handing it calls over this machine's own network.

One Spin serves one component, the runner, for every function: a component each would cost about 30 MB of memory per function. The runner
gets a function's code and values with every call, so a deploy changes nothing here.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import logging
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx

from functions.runtime.protocol import Answer, pack, refused, unpack
from functions.runtime.spin import Spin, write_config
from functions.runtime.turns import Turns
from functions.settings import Settings

logger = logging.getLogger("functions")

FIRST_PORT, PORTS = 47213, 8
#: How long a call waits for a free place before it is refused.
WAIT_SECONDS = 5.0
#: Spin is up in a second or two. The very first time on a new kind of processor it compiles the runner again, which takes longer than
#: anyone waits.
START_SECONDS = 15.0


class Runtime:
    def __init__(self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.transport = transport
        self.places = settings.places()
        self.room = asyncio.Semaphore(self.places)
        self.turns = Turns()
        self.ports = itertools.cycle(range(FIRST_PORT, FIRST_PORT + PORTS))
        #: The Spin that gets the calls. Tests give a transport that answers in its place.
        self.current: Spin | None = Spin(FIRST_PORT, None, self._http(FIRST_PORT)) if transport is not None else None
        self.up = asyncio.Event()
        self.used = time.monotonic()
        self.task: asyncio.Task[None] | None = None
        self.retiring: set[asyncio.Task[None]] = set()

    # ── calls ──

    async def run(self, head: dict[str, Any], body: bytes, *, patient: bool = False) -> Answer:
        """Run one call.

        *head* is what the runner reads: ``code``, ``env``, ``user``, ``method``, ``url``, ``path``, ``headers`` and what started it. A
        *patient* call waits for a free place as long as it takes.
        """
        try:
            async with asyncio.timeout(None if patient else WAIT_SECONDS):
                await self._enter()
        except TimeoutError:
            return refused(503, "busy", "Too many functions are running. Try again in a moment.")
        try:
            await self._wake()
            spin = self.current
            if spin is None:
                return refused(503, "starting", "Functions are starting. Try again in a moment.")
            return await self._call(spin, head, body)
        finally:
            self.used = time.monotonic()
            self.turns.done()
            self.room.release()

    async def _enter(self) -> None:
        """Memory for one more, then a processor for it."""
        await self.room.acquire()
        try:
            await self.turns.take()
        except asyncio.CancelledError:
            self.room.release()
            raise

    async def _call(self, spin: Spin, head: dict[str, Any], body: bytes) -> Answer:
        started = time.perf_counter()

        def spent() -> float:
            return (time.perf_counter() - started) * 1000

        spin.calls += 1
        try:
            request = spin.http.post("/", content=pack(head, body), headers={"accept-encoding": "identity"})
            reply = await asyncio.wait_for(request, self.settings.timeout)
        except (TimeoutError, httpx.TimeoutException):
            spin.worn.set()
            return refused(504, "timed_out", f"The function took longer than {self.settings.timeout} seconds.", spent())
        except httpx.HTTPError:
            return refused(503, "starting", "Functions are starting. Try again in a moment.", spent())
        finally:
            spin.calls -= 1
        stopped = f"The function was stopped. It may have used more than {self.settings.memory_mb} MB of memory."
        return unpack(reply, spent()) or refused(500, "function_stopped", stopped, spent())

    # ── keeping it running ──

    def start(self) -> None:
        if self.task is None or self.task.done():
            self.used = time.monotonic()
            self.task = asyncio.create_task(self._keep())

    async def stop(self) -> None:
        for task in [self.task, *self.retiring]:
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        if self.current is not None:
            await self.current.end()

    async def ready(self) -> bool:
        """Whether a call would be answered. Asleep counts: the call wakes it."""
        return self.task is None or (self.current is not None and await self.current.listening())

    async def _wake(self) -> None:
        self.used = time.monotonic()
        if self.current is None:
            self.start()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.up.wait(), START_SECONDS)

    def _http(self, port: int) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}",
            timeout=self.settings.timeout,
            transport=self.transport,
            limits=httpx.Limits(max_connections=self.places),
        )

    async def _keep(self) -> None:
        """Keep one Spin answering until nobody has called for a while.

        Another takes its place when it ends, or when a call in it ran out of time.
        """
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            write_config(folder, self.settings)
            while True:
                port = next(self.ports)
                spin = await Spin.launch(folder, port, self.settings, self._http(port))
                old, self.current = self.current, spin
                if old is not None:
                    task = asyncio.create_task(self._retire(old))
                    self.retiring.add(task)
                    task.add_done_callback(self.retiring.discard)
                if spin.alive:
                    self.up.set()
                if await self._watch(spin):
                    return
                if not spin.alive:
                    self.up.clear()
                    self.current = None
                    await spin.end()
                    logger.warning("the function runtime ended with %s; starting it again", spin.process.returncode)
                    await asyncio.sleep(1)

    async def _watch(self, spin: Spin) -> bool:
        """Until *spin* has to be replaced. True when it was stopped because nobody called."""
        ended, worn = asyncio.create_task(spin.process.wait()), asyncio.create_task(spin.worn.wait())
        idle = self.settings.sleep_after
        look = min(5, idle) if idle else None
        try:
            while not (await asyncio.wait({ended, worn}, return_when=asyncio.FIRST_COMPLETED, timeout=look))[0]:
                if not spin.calls and time.monotonic() - self.used > idle:
                    self.up.clear()
                    self.current = None  # from here on a call starts another one
                    self.task = None
                    await spin.end()
                    return True
        finally:
            ended.cancel()
            worn.cancel()
        return False

    async def _retire(self, spin: Spin) -> None:
        """End *spin* once the calls it still has are done, or are out of time as well."""
        until = time.monotonic() + self.settings.timeout + 1
        while spin.calls and time.monotonic() < until and spin.alive:
            await asyncio.sleep(0.1)
        await spin.end()
