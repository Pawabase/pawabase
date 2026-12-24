"""Hearing about schema changes from the database, instead of looking for them.

An event trigger in the database (``pb_ddl_notify``, made in ``deploy/db/init.sh``) sends a ``pb_schema`` notification after every
``CREATE``, ``ALTER`` and ``DROP``, whoever ran it (a migration, the SQL editor, another tool). Each tablo process listens on one connection,
waits a moment for a burst to finish, and then tells :mod:`tablo.structure.drift` which tables to read again. Nothing polls.

When the connection is lost and made again, anything may have changed meanwhile, so everything is read again.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from typing import Any

import asyncpg
from gatekit.sqlite import Address, is_sqlite
from gatekit.sqlite.connection import connect, on

from tablo.structure import drift

logger = logging.getLogger("pawabase.schema_watch")
CHANNEL = "pb_schema"
#: How long to wait for more changes before acting on them (a migration is many statements).
QUIET = 0.5
RETRY = (1.0, 2.0, 5.0, 10.0, 30.0)


def tables_of(payload: str) -> set[str] | None:
    """The bare table names a notification names, or ``None`` when no table is named (an index on its own) or it can't be read."""
    try:
        objects = json.loads(payload)["objects"]
        names = {identity.rsplit(".", 1)[-1].strip('"') for kind, identity in objects if kind == "table"}
        # a dropped table takes its row type, indexes and constraints with it; those alone (a new index) say nothing about which table
        return names or None
    except (ValueError, KeyError, TypeError):
        return None


class Watch:
    def __init__(self, url: str) -> None:
        self.url = url
        self.changed: set[str] = set()
        self.everything = False
        self.wake = asyncio.Event()
        self.task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self.task = asyncio.create_task(self.run())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            with contextlib.suppress(BaseException):
                await self.task

    def heard(self, _connection: Any, _pid: int, _channel: str, payload: str) -> None:
        tables = tables_of(payload)
        if tables is None:
            self.everything = True
        else:
            self.changed |= tables
        self.wake.set()

    async def settle(self) -> None:
        """Wait for a notification, let a burst finish, then pass on what changed."""
        await self.wake.wait()
        await asyncio.sleep(QUIET)
        self.wake.clear()
        changed, everything = self.changed, self.everything
        self.changed, self.everything = set(), False
        if everything:
            drift.forget()
        elif changed:
            drift.touch(changed)

    async def run(self) -> None:
        attempt = 0
        while True:
            try:
                connection = await asyncpg.connect(self.url)
            except Exception as error:  # noqa: BLE001 - try again
                logger.warning("schema watch: cannot connect: %s", error)
                await asyncio.sleep(RETRY[min(attempt, len(RETRY) - 1)])
                attempt += 1
                continue
            attempt = 0
            try:
                await connection.add_listener(CHANNEL, self.heard)
                drift.forget()  # whatever happened while no one was listening
                while not connection.is_closed():
                    with contextlib.suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(self.settle(), timeout=30)
            except asyncio.CancelledError:
                await connection.close()
                raise
            except Exception as error:  # noqa: BLE001 - listen again
                logger.warning("schema watch: lost the connection: %s", error)
            finally:
                with contextlib.suppress(Exception):
                    await connection.close()
            await asyncio.sleep(RETRY[0])


class FileWatch(Watch):
    """The same for a project on SQLite, which cannot send a message: the file counts its own schema changes, and reading that one number says
    whether to look again. It names no table, so every table is read again."""

    EVERY = 2.0

    async def run(self) -> None:
        connection = None
        last: int | None = None
        try:
            while True:
                try:
                    if connection is None:
                        connection = await connect(Address.parse(self.url).of("public"), read_only=True)
                    version = await on(connection, lambda db: db.execute("PRAGMA schema_version").fetchone()[0])
                    if version != last:
                        drift.forget()
                        last = version
                except Exception as error:  # noqa: BLE001 - the file is not made yet, or is being replaced: try again
                    logger.debug("schema watch: cannot read the file: %s", error)
                    if connection is not None:
                        await connection.close()
                        connection = None
                await asyncio.sleep(self.EVERY)
        finally:
            if connection is not None:
                await connection.close()


def watch_for(url: str) -> Watch:
    return FileWatch(url) if is_sqlite(url) else Watch(url)
