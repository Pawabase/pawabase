"""Does what runs without anyone waiting for it: functions started by events, by the clock or by another function, and webhooks.

An event is written down together with the work it starts before Redis is told it was read, so stopping the service at any moment loses
nothing: work that was running is done again. A function may therefore see the same event twice, and gets the event's id to notice it by.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import socket
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING

from gatekit.events import consume

from functions.events.dispatch import dispatch
from functions.jobs.outcome import Outcome
from functions.jobs.perform import perform
from functions.store.database import Row
from functions.triggers.schedule import next_time
from functions.webhooks.outgoing.send import deliver

if TYPE_CHECKING:
    from functions.container import Functions

logger = logging.getLogger("functions")

#: A schedule missed while the service was stopped still runs when it is no later than this.
LATE = 3600
#: The longest the queue is left alone, and how long after it stumbled.
IDLE_SECONDS, STUMBLED_SECONDS = 30.0, 1.0
#: How long what is running may take to end when the service stops.
STOP_SECONDS = 5


@dataclass
class Lane:
    """One kind of work, with room of its own."""

    kind: str
    work: Callable[[Functions, Row], Awaitable[Outcome]]
    #: How many run together, and how many of those for one target.
    places: int
    each: int
    #: Seconds before each further try.
    retries: tuple[int, ...]
    busy: set[asyncio.Task[None]] = field(default_factory=set)


class Worker:
    def __init__(self, f: Functions) -> None:
        self.f = f
        self.lanes = [
            # half the places, so work nobody waits for never keeps people waiting. One that fails five times has a mistake in it
            Lane("function", perform, places=max(1, f.settings.places() // 2), each=1000, retries=(10, 60, 300, 1800)),
            # a receiver may be down for an afternoon
            Lane("webhook", deliver, places=20, each=4, retries=(10, 60, 300, 1800, 7200, 21600, 43200)),
        ]
        self.tasks: list[asyncio.Task[None]] = []
        self._woken = asyncio.Event()

    def wake(self) -> None:
        """There may be something to do now."""
        self._woken.set()

    @property
    def running(self) -> list[asyncio.Task[None]]:
        return [task for lane in self.lanes for task in lane.busy]

    async def start(self) -> None:
        if again := await self.f.jobs.recover():
            logger.info("%s pieces of work were cut short when the service stopped; doing them again", again)
        self.tasks.append(asyncio.create_task(self._loop()))
        if self.f.redis is not None:
            reading = consume(self.f.redis, "functions", socket.gethostname(), partial(dispatch, self.f), parallel=16)
            self.tasks.append(asyncio.create_task(reading))

    async def stop(self) -> None:
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        running = self.running
        if running:
            await asyncio.wait(running, timeout=STOP_SECONDS)  # what is not done by then is done again at the next start
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)

    async def drain(self) -> None:
        """Everything that is due now, to the end. For tests."""
        await self.step()
        while self.running:
            await asyncio.gather(*self.running)
            await self.step()

    async def step(self) -> None:
        """Queue the schedules whose time has come, then start as much queued work as there is room for."""
        for trigger in await self.f.triggers.due():
            at = time.time()
            await self.f.jobs.fire(trigger, late=at - trigger["next_at"] > LATE, next_at=next_time(trigger, at))
        for lane in self.lanes:
            for job in await self.f.jobs.take(lane.kind, lane.places - len(lane.busy), lane.each):
                task = asyncio.create_task(self._do(lane, job))
                lane.busy.add(task)
                task.add_done_callback(partial(self._done, lane))

    def _done(self, lane: Lane, task: asyncio.Task[None]) -> None:
        lane.busy.discard(task)
        self.wake()

    async def _loop(self) -> None:
        while True:
            try:
                await self.step()
                wait = await self._until_next()
            except Exception:
                logger.exception("the queue stumbled; going on")
                wait = STUMBLED_SECONDS
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._woken.wait(), wait)
            self._woken.clear()

    async def _until_next(self) -> float:
        """Seconds until there is something to do."""
        due = await self.f.jobs.next_due()
        wait = IDLE_SECONDS if due is None else min(IDLE_SECONDS, max(0.0, due - time.time()))
        if wait == 0.0:  # something is due that there is no place for: a place that comes free wakes this
            return 0.25 if self.running else 0.05
        return wait

    async def _do(self, lane: Lane, job: Row) -> None:
        started = time.perf_counter()
        try:
            outcome = await lane.work(self.f, job)
        except Exception as exc:
            logger.exception("%s %s failed", job["kind"], job["target"])
            outcome = Outcome(error=f"{type(exc).__name__}: {exc}", again=True)
        state, due = "failed" if outcome.error else "done", None
        if outcome.error and outcome.again and job["attempts"] <= len(lane.retries):
            pause = lane.retries[job["attempts"] - 1] * random.uniform(1.0, 1.2)
            state, due = "waiting", time.time() + max(pause, outcome.after)
        ms = (time.perf_counter() - started) * 1000
        await self.f.jobs.finish(job["id"], state=state, status=outcome.status, error=outcome.error, ms=ms, due=due)
