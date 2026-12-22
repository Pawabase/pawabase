"""One process of several does the background work.

A service started with several workers (``WEB_CONCURRENCY``) runs the same code in each. Work that must happen once, such as the
scheduler, queue sweeps or change capture, asks :func:`elected`: the first process to take the lock says yes for as long as it lives, the
others say no. The lock is released by the system when that process dies, so the next one to ask takes over.
"""

from __future__ import annotations

import fcntl
import multiprocessing
import os
import sys
import tempfile
from typing import IO

_held: dict[str, IO[str]] = {}


def elected(name: str) -> bool:
    """True in the one process that holds the lock *name* on this machine (asking again in that process says true again)."""
    if name in _held:
        return True
    handle = open(os.path.join(tempfile.gettempdir(), f"pawabase-{name}.leader"), "a+")  # noqa: SIM115 - held for the process's life
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return False
    _held[name] = handle
    return True


def serving() -> bool:
    """True in a process that serves the module's own ``app`` (uvicorn, or one of its workers), not in a tool or a child that imports it."""
    return "uvicorn" in os.path.basename(sys.argv[0]) or multiprocessing.parent_process() is not None


class _Boot:
    def __init__(self, handle: IO[str], *, locked: bool = True) -> None:
        self._handle = handle
        self._locked = locked

    def until_started(self, app) -> None:
        """Let the next worker begin when *app* has finished its startup (what runs last is registered last)."""

        async def release() -> None:
            self._release()

        if self._locked:
            app.on_startup(release)
        else:
            self._handle.close()

    def _release(self) -> None:
        try:
            fcntl.flock(self._handle, fcntl.LOCK_UN)
        finally:
            self._handle.close()


def boot(name: str) -> _Boot:
    """Take turns starting: workers of one service create tables and settings at startup, and doing that together collides.

    Call before ``create_app()`` at the end of the module and ``until_started(app)`` after it. Waits for the worker before it.
    """
    handle = open(os.path.join(tempfile.gettempdir(), f"pawabase-{name}.boot"), "a+")  # noqa: SIM115 - held until startup ends
    if serving():
        fcntl.flock(handle, fcntl.LOCK_EX)
    return _Boot(handle, locked=serving())
