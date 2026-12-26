"""Who may start next. Starting a function is all processor work, so more of them at once than there are processors only makes each one slower.

A function that waits for an answer from outside uses no processor, though, and must not hold the others up. So once every processor has a function,
the next one starts when one ends or when the processors turn out to have time left, which is looked at every few milliseconds.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path

LOOK_SECONDS = 0.02
CGROUP = Path("/sys/fs/cgroup")


def processors() -> float:
    """How many processors this container may use: ``0.5`` is half of one."""
    here = float(len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1)
    try:
        quota, period = (CGROUP / "cpu.max").read_text().split()
        return here if quota == "max" else min(here, int(quota) / int(period))
    except (OSError, ValueError):
        return here


def used() -> float | None:
    """Seconds of processor time this container has used, or ``None`` where that cannot be read."""
    try:
        return int((CGROUP / "cpu.stat").read_text().split(maxsplit=2)[1]) / 1e6
    except (OSError, ValueError, IndexError):
        return None


class Turns:
    def __init__(self, count: float | None = None, meter: Callable[[], float | None] = used) -> None:
        self.count = count or processors()
        self.meter = meter
        self.running = 0
        self.waiting: deque[asyncio.Future[None]] = deque()
        self.looking: asyncio.Task[None] | None = None

    @property
    def full(self) -> bool:
        return self.running >= max(1, round(self.count))

    async def take(self) -> None:
        """Wait for a turn. Give it back with :meth:`done`."""
        if not self.full and not self.waiting:
            self.running += 1
            return
        turn = asyncio.get_running_loop().create_future()
        self.waiting.append(turn)
        if self.looking is None or self.looking.done():
            self.looking = asyncio.create_task(self._look())
        try:
            await turn
        except asyncio.CancelledError:
            if turn.done() and not turn.cancelled():
                self.done()  # its turn had come just then
            raise

    def done(self) -> None:
        self.running -= 1
        if not self.full:
            self._next()

    def _next(self) -> None:
        while self.waiting:
            turn = self.waiting.popleft()
            if not turn.done():
                self.running += 1
                turn.set_result(None)
                return

    async def _look(self) -> None:
        """While some wait: let as many more start as there are processors with nothing to do."""
        at, before, looks = time.monotonic(), self.meter(), 0
        while self.waiting:
            await asyncio.sleep(LOOK_SECONDS)
            now, after, looks = time.monotonic(), self.meter(), looks + 1
            if before is None or after is None:
                more = int(looks % 5 == 0)  # the use cannot be read here: one more now and then
            else:
                more = round(self.count - (after - before) / (now - at) + 0.3)
            for _ in range(more):
                self._next()
            at, before = now, after
