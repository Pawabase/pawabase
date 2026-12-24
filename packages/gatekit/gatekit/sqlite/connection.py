"""Opening a schema's file, the same way for every reader and writer.

Several processes use one file at the same time, so every connection is set up alike: a write-ahead log (readers never wait for a writer), a wait
instead of an error while another process writes, and foreign keys on.

A connection that runs SQL a person wrote is *confined*: it cannot attach another file, change how the database is stored or load code. Without
that, ``ATTACH '/data/sqlite/idhub.db'`` in the SQL editor would read every password hash in the project.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import aiosqlite

from gatekit.sqlite.address import Address, check_schema
from gatekit.sqlite.values import moment

#: How long a writer waits for another process to finish writing, in milliseconds.
BUSY_MS = 10_000
SETTINGS = {
    "busy_timeout": BUSY_MS,
    "journal_mode": "WAL",
    "synchronous": "NORMAL",
    "foreign_keys": "ON",
    "journal_size_limit": 16 * 1024 * 1024,
    "cache_size": -4096,  # 4 MB
    "temp_store": "MEMORY",
    "case_sensitive_like": "ON",  # as Postgres's LIKE; ILIKE compares lowered text
}
#: Settings that are the file's own: only a writer sets them.
_WRITERS = frozenset({"journal_mode", "synchronous", "journal_size_limit"})
#: What a person may ask about the database. Everything else a PRAGMA can do changes the file or the connection.
READABLE_PRAGMAS = frozenset(
    {
        "table_info", "table_xinfo", "table_list", "index_list", "index_info", "index_xinfo", "foreign_key_list", "foreign_key_check",
        "collation_list", "function_list", "compile_options", "page_count", "page_size", "freelist_count", "encoding", "user_version",
        "schema_version", "data_version", "integrity_check", "quick_check",
    }
)  # fmt: skip
#: Pragmas in that list that also set a value when given one.
_SETTABLE = frozenset({"page_size", "encoding", "user_version", "schema_version"})
_REFUSED_ACTIONS = frozenset({sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH})
_REFUSED_FUNCTIONS = frozenset({"load_extension", "readfile", "writefile", "edit", "fts3_tokenizer"})


def _guard(action: int, first: str | None, second: str | None, _database: str | None, _trigger: str | None) -> int:
    if action in _REFUSED_ACTIONS:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_PRAGMA:
        name = (first or "").lower()
        if name not in READABLE_PRAGMAS or (second is not None and name in _SETTABLE):
            return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION and (second or "").lower() in _REFUSED_FUNCTIONS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def confine(connection: sqlite3.Connection) -> None:
    connection.set_authorizer(_guard)


def set_up(connection: sqlite3.Connection, address: Address, attach: tuple[str, ...], read_only: bool, confined: bool) -> None:
    """Settings, shared files and functions. Runs in the connection's own thread."""
    connection.row_factory = sqlite3.Row
    for name, value in SETTINGS.items():
        if not (read_only and name in _WRITERS):
            connection.execute(f"PRAGMA {name}={value}").close()
    for schema in attach:
        if schema != address.schema:
            connection.execute(f'ATTACH DATABASE ? AS "{check_schema(schema)}"', [str(address.file_of(schema))]).close()
            connection.execute(f'PRAGMA "{schema}".journal_mode=WAL').close()
    connection.create_function("now", 0, lambda: moment(datetime.now(UTC)))
    if read_only:
        connection.execute("PRAGMA query_only=ON").close()
    if confined:
        confine(connection)


async def connect(address: Address, *, attach: Iterable[str] = (), read_only: bool = False, confined: bool = False) -> aiosqlite.Connection:
    """An open connection on *address*'s file. A read-only one never makes the file: it must exist."""
    if read_only:
        connection = await aiosqlite.connect(f"file:{quote(str(address.file))}?mode=ro", uri=True, isolation_level=None)
    else:
        Path(address.folder).mkdir(parents=True, exist_ok=True)
        connection = await aiosqlite.connect(address.file, isolation_level=None)
    try:
        await on(connection, set_up, address, tuple(attach), read_only, confined)
    except BaseException:
        await connection.close()
        raise
    return connection


async def on(connection: aiosqlite.Connection, work: Any, *args: Any) -> Any:
    """Run ``work(sqlite3_connection, *args)`` in the connection's thread: one trip, however many statements it makes."""
    return await connection._execute(work, connection._conn, *args)  # noqa: SLF001 - its public methods make a trip per statement
