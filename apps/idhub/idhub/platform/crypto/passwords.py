"""Password hashing and checking, off the event loop and in a bounded number of threads.

A hash costs hundreds of milliseconds of CPU. Run inside an ``async`` handler it would hold the whole event loop, so the work runs in a
thread pool capped at half the CPUs. When every worker is busy a caller waits up to ``hash_wait_seconds`` and then gets :class:`Busy`
(503 with ``Retry-After``): a flood of sign-ins is shed after a bounded wait instead of starving every other request.

The hash format is Sillo's (``sillo.users.protocol``), the same one the old monolith stored, so existing users move across unchanged.
Hashes imported from Supabase or Appwrite are checked by :mod:`idhub.platform.crypto.imported` and upgraded at the next sign-in.
"""

from __future__ import annotations

import asyncio
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import bcrypt
from sillo.exceptions import HTTPException
from sillo.hashing.utils import UNUSABLE_PASSWORD_PREFIX as UNUSABLE_PREFIX
from sillo.users.protocol import check_password as _check
from sillo.users.protocol import make_password as _make

from idhub.platform.crypto import imported


class Busy(HTTPException):
    def __init__(self, retry_after: int = 2) -> None:
        super().__init__(
            status_code=503,
            detail="the server is busy checking passwords; try again in a moment",
            headers={"Retry-After": str(retry_after)},
        )


def cpus() -> int:
    try:
        return len(os.sched_getaffinity(0))
    except AttributeError:
        return os.cpu_count() or 1


def make(password: str, rounds: int) -> str:
    """Sillo's hash with bcrypt's cost set here (Sillo fixes it at 12, about 0.4 s of CPU); 10 is about four times cheaper."""
    return _make(password, salt=bcrypt.gensalt(rounds=rounds))


class Hasher:
    """This process's hashing threads and how they are used.

    Hashing may use half of the machine's CPUs in all; with several server processes each gets its share, so a flood of sign-ups cannot
    take the cores every other request needs.
    """

    def __init__(self, size: int = 0, wait: float = 3.0, rounds: int = 10) -> None:
        processes = max(1, int(os.environ.get("WEB_CONCURRENCY", "1") or 1))
        self.size = size if size > 0 else max(1, cpus() // 2 // processes)
        self.wait = wait
        self.rounds = rounds
        self._pool = ThreadPoolExecutor(max_workers=self.size, thread_name_prefix="idhub-hash")
        self._slots: asyncio.Semaphore | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.running = self.waiting = self.done = self.refused = 0
        self.busy_seconds = 0.0

    def _semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._slots is None or self._loop is not loop:
            self._slots, self._loop = asyncio.Semaphore(self.size), loop
        return self._slots

    async def _run(self, work: Any, *args: Any) -> Any:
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

    async def make(self, password: str) -> str:
        return str(await self._run(make, password, self.rounds))

    async def check(self, password: str, stored: str) -> bool:
        if not usable(stored):
            return False
        return bool(await self._run(_check_any_format, password, stored))

    async def check_any(self, password: str, stored: list[str]) -> bool:
        """Whether *password* matches any of *stored* (a password history), in one worker slot."""

        def search() -> bool:
            return any(usable(one) and _check_any_format(password, one) for one in stored)

        return bool(await self._run(search))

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


def _check_any_format(password: str, stored: str) -> bool:
    if stored.startswith(imported.PREFIX):
        return imported.verify(password, stored)
    return _check(password, stored)


def usable(stored: str | None) -> bool:
    """Whether *stored* is a password at all (an account made by a link, a code or a provider has none)."""
    return bool(stored) and not str(stored).startswith(UNUSABLE_PREFIX)


def unusable() -> str:
    """The value stored for an account that has no password."""
    return UNUSABLE_PREFIX + os.urandom(16).hex()


def needs_upgrade(stored: str) -> bool:
    return imported.needs_upgrade(stored or "")
