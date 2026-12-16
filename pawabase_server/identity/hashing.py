"""Password hashing and checking, off the event loop and in a bounded number of worker threads.

bcrypt at the library's cost takes around 400 ms of CPU. Run directly in an ``async`` handler it holds the whole event loop for that
time: nothing else in the process is served, a process can complete only 1 / 0.4 s = 2.5 sign-ins a second whatever the traffic, and
every other request in that process waits behind it. Here the work runs in a thread (bcrypt releases the interpreter lock while it
hashes, so threads do run on separate cores) and the number of threads is capped so that hashing can never take every core away from the
requests that are not hashing.

Nothing about the hash changes: same scheme, same cost, same stored format. This only decides *where* and *how many at once*.

When every worker is busy a caller waits its turn, up to ``auth_hash_wait_seconds``, and then gets :class:`Busy`, which the routes turn
into ``503`` with ``Retry-After``. A flood of sign-ins therefore slows sign-ins and is shed after a bounded wait; it does not pile up
unbounded work or starve the rest of the server.
"""

from __future__ import annotations

import asyncio
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from sillo.exceptions import HTTPException
from sillo.users.protocol import check_password as _check
from sillo.users.protocol import make_password as _make

from pawabase_server.importer import passwords as imported


class Busy(HTTPException):
    """Every hashing worker has been busy for longer than the caller may wait."""

    def __init__(self, retry_after: int = 2) -> None:
        super().__init__(
            status_code=503,
            detail="the server is busy checking passwords; try again in a moment",
            headers={"Retry-After": str(retry_after)},
        )


def cpus() -> int:
    """The CPUs this process may use (the container's limit, not the host's)."""
    try:
        return len(os.sched_getaffinity(0))
    except AttributeError:  # not on every platform
        return os.cpu_count() or 1


class Workers:
    """This process's hashing threads, how many may run at once, and how they are being used."""

    def __init__(self, size: int = 0, wait: float = 10.0, processes: int = 1) -> None:
        # By default hashing may use half the CPUs in all, shared between the server processes (8 processes on 16 CPUs: one each).
        self.size = size if size > 0 else max(1, cpus() // max(1, processes) // 2)
        self.wait = wait
        self._pool = ThreadPoolExecutor(max_workers=self.size, thread_name_prefix="pawabase-hash")
        self._slots: asyncio.Semaphore | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.running = 0
        self.waiting = 0
        self.done = 0
        self.refused = 0
        self.busy_seconds = 0.0

    def _semaphore(self) -> asyncio.Semaphore:
        # Made on first use, inside the loop that will use it (one process, one loop; tests make a new loop each).
        loop = asyncio.get_running_loop()
        if self._slots is None or self._loop is not loop:
            self._slots, self._loop = asyncio.Semaphore(self.size), loop
        return self._slots

    async def run(self, work: Any, *args: Any) -> Any:
        slots = self._semaphore()
        self.waiting += 1
        try:
            await asyncio.wait_for(slots.acquire(), timeout=self.wait)
        except TimeoutError:
            self.refused += 1
            raise Busy() from None
        finally:
            self.waiting -= 1
        self.running += 1
        started = time.perf_counter()
        try:
            return await asyncio.get_running_loop().run_in_executor(self._pool, work, *args)
        finally:
            self.running -= 1
            self.done += 1
            self.busy_seconds += time.perf_counter() - started
            slots.release()

    def stats(self) -> dict[str, Any]:
        return {
            "workers": self.size,
            "running": self.running,
            "waiting": self.waiting,
            "completed": self.done,
            "refused_busy": self.refused,
            "avg_ms": round(1000 * self.busy_seconds / self.done, 1) if self.done else 0.0,
        }

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


_workers: Workers | None = None


def configure(settings: Any) -> Workers:
    """Size this process's hashing workers from the settings. Called once at startup."""
    global _workers
    if _workers is not None:
        _workers.close()
    _workers = Workers(
        int(getattr(settings, "auth_hash_workers", 0)),
        float(getattr(settings, "auth_hash_wait_seconds", 10.0)),
        int(getattr(settings, "process_count", 1) or 1),
    )
    return _workers


def workers() -> Workers:
    global _workers
    if _workers is None:
        _workers = Workers()
    return _workers


def stats() -> dict[str, Any]:
    return workers().stats()


# ── what the routes call ─────────────────────────────────────────────────


def _check_any_format(password: str, stored: str) -> bool:
    # A hash moved in from another platform (``importer/passwords.py``) is checked there; the rest by the framework.
    if stored and stored.startswith(imported.PREFIX):
        return imported.verify(password, stored)
    return _check(password, stored)


async def check(password: str, stored: str) -> bool:
    """Whether *password* is the one *stored* is the hash of."""
    return bool(await workers().run(_check_any_format, password, stored))


def needs_upgrade(stored: str) -> bool:
    """Whether a password that just matched *stored* should be hashed again the Pawabase way (a hash from another
    platform that the framework can't check by itself)."""
    return imported.needs_upgrade(stored or "")


async def make(password: str) -> str:
    """The hash to store for *password*."""
    return str(await workers().run(_make, password))


async def check_any(password: str, stored: list[str]) -> bool:
    """Whether *password* matches any of the *stored* hashes (a password history), in one worker so a long history takes one slot."""

    def search() -> bool:
        return any(_check_any_format(password, one) for one in stored)

    return bool(await workers().run(search))
