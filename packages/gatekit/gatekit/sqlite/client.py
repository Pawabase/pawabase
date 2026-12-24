"""SQLite under Tortoise, for services that share files between processes.

Tortoise's own client assumes it is alone with its file. Here several processes write to the same one, so:

* a transaction takes the write lock when it begins (``BEGIN IMMEDIATE``). A transaction that reads first and writes later would otherwise be
  refused at the write, with no way to wait;
* a transaction that cannot begin gives its lock back, so one busy moment does not stop the process for good;
* a statement is one trip to the connection's thread, and reports the rows *it* changed, not the ones its triggers did.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Sequence
from typing import Any

from tortoise.backends.base.client import NestedTransactionContext, TransactionContext
from tortoise.backends.base.config_generator import DB_LOOKUP
from tortoise.backends.sqlite.client import SqliteClient, SqliteTransactionContext, SqliteTransactionWrapper, translate_exceptions
from tortoise.backends.sqlite.schema_generator import SqliteSchemaGenerator
from tortoise.connection import get_connections
from tortoise.exceptions import TransactionManagementError

from gatekit.sqlite.address import Address, check_schema
from gatekit.sqlite.connection import connect, on
from gatekit.sqlite.translate import translate
from gatekit.sqlite.values import bind_all

#: ``CREATE [UNIQUE] INDEX [IF NOT EXISTS] "name" ON "schema"."table"``.
_INDEX = re.compile(r'(INDEX (?:IF NOT EXISTS )?)("[^"]+") ON "[^"]+"\.("[^"]+")')


class SchemaGenerator(SqliteSchemaGenerator):
    """Tables of an attached schema are made in its file."""

    def _foreign(self, schema: str | None) -> str | None:
        return schema if schema and schema != self.client.schema else None

    def _qualify_table_name(self, table_name: str, schema: str | None = None) -> str:
        foreign = self._foreign(schema)
        return f"{self.quote(foreign)}.{self.quote(table_name)}" if foreign else self.quote(table_name)

    def _on_schema(self, sql: str, schema: str | None) -> str:
        """SQLite names the schema on the index, not on the table: ``CREATE INDEX "meta"."x" ON "t"``."""
        if (foreign := self._foreign(schema)) is None:
            return sql
        return _INDEX.sub(rf'\1"{foreign}".\2 ON \3', sql, count=1)

    def _get_index_sql(self, model: Any, field_names: Sequence[str], safe: bool, *args: Any, **kwargs: Any) -> str:
        sql = super()._get_index_sql(model, field_names, safe, *args, **kwargs)
        return self._on_schema(sql, model._meta.schema)

    def _get_unique_index_sql(self, exists: str, table_name: str, field_names: Sequence[str], schema: str | None = None) -> str:
        return self._on_schema(super()._get_unique_index_sql(exists, table_name, field_names, schema), schema)


class _Statements:
    """The statements of a connection and of a transaction on it, which differ only in who holds the lock."""

    schema: str

    async def _run(self, sql: str, values: Sequence[Any] | None) -> tuple[int, list[sqlite3.Row], int]:
        async with self.acquire_connection() as connection:
            self.log.debug("%s: %s", sql, values)
            return await on(connection, _statement, translate(sql, self.schema), bind_all(values))

    @translate_exceptions
    async def execute_insert(self, query: str, values: list | None = None) -> int:
        return (await self._run(query, values))[2]

    @translate_exceptions
    async def execute_query(self, query: str, values: list | None = None) -> tuple[int, list[sqlite3.Row]]:
        count, rows, _ = await self._run(query, values)
        return count, rows

    @translate_exceptions
    async def execute_query_dict(self, query: str, values: list | None = None) -> list[dict]:
        return [dict(row) for row in (await self._run(query, values))[1]]

    @translate_exceptions
    async def execute_script(self, query: str) -> None:
        async with self.acquire_connection() as connection:
            self.log.debug(query)
            await on(connection, _script, translate(query, self.schema))


class Client(_Statements, SqliteClient):
    schema_generator = SchemaGenerator

    def __init__(self, file_path: str, schema: str = "public", attach: str = "", confined: str = "", read_only: str = "", **kwargs: Any) -> None:
        # Pool sizes and the like mean nothing here: one connection, in one thread, serves the process.
        super().__init__(file_path, **{k: v for k, v in kwargs.items() if k in ("connection_name", "fetch_inserted")})
        self.schema = check_schema(schema)
        self.address = Address.parse(f"sqlite://{file_path}?schema={schema}")
        self.attach = tuple(name for name in attach.split(",") if name)
        self.confined = confined == "1"
        self.read_only = read_only == "1"

    async def create_connection(self, with_db: bool) -> None:
        if self._connection is None:
            self._connection = await connect(self.address, attach=self.attach, read_only=self.read_only, confined=self.confined)

    async def db_delete(self) -> None:
        await self.close()
        self.address.file.unlink(missing_ok=True)

    def interrupt(self) -> None:
        """Stop the statement that is running, from outside the connection's thread."""
        if self._connection is not None:
            self._connection._conn.interrupt()  # noqa: SLF001 - aiosqlite's own would wait for the statement to end

    def _in_transaction(self) -> TransactionContext:
        return Context(Transaction(self), self._lock)

    @translate_exceptions
    async def execute_many(self, query: str, values: list[list]) -> None:
        async with self.acquire_connection() as connection:
            await on(connection, _many, translate(query, self.schema), [bind_all(row) for row in values], True)


class Transaction(_Statements, SqliteTransactionWrapper):
    schema_generator = SchemaGenerator

    def __init__(self, connection: Any) -> None:
        super().__init__(connection)
        self.schema = connection.schema

    def _in_transaction(self) -> TransactionContext:
        return NestedTransactionContext(Transaction(self))

    @translate_exceptions
    async def execute_many(self, query: str, values: list[list]) -> None:
        async with self.acquire_connection() as connection:
            await on(connection, _many, translate(query, self.schema), [bind_all(row) for row in values], False)

    async def begin(self) -> None:
        try:
            await self._connection.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            raise TransactionManagementError(exc) from exc


class Context(SqliteTransactionContext):
    __slots__ = ()

    async def __aenter__(self) -> Any:
        await self._trxlock.acquire()
        self.token = None
        try:
            await self.ensure_connection()
            self.token = get_connections().set(self.connection_name, self.connection)
            await self.connection.begin()
        except BaseException:
            if self.token is not None:
                get_connections().reset(self.token)
            self._trxlock.release()
            raise
        return self.connection


def _statement(connection: sqlite3.Connection, sql: str, values: list[Any]) -> tuple[int, list[sqlite3.Row], int]:
    cursor = connection.execute(sql, values)
    try:
        rows = cursor.fetchall()
        return (cursor.rowcount if cursor.rowcount >= 0 else len(rows)), rows, cursor.lastrowid or 0
    finally:
        cursor.close()


def _script(connection: sqlite3.Connection, sql: str) -> None:
    """Every statement of a script. ``executescript`` would commit a transaction that is open."""
    pending = ""
    for piece in sql.split(";"):
        pending += piece + ";"
        if sqlite3.complete_statement(pending):
            if pending.strip(" \n\t;"):
                connection.execute(pending).close()
            pending = ""
    if pending.strip(" \n\t;"):
        connection.execute(pending).close()


def _many(connection: sqlite3.Connection, sql: str, rows: list[list[Any]], own_transaction: bool) -> None:
    if not own_transaction:
        connection.executemany(sql, rows).close()
        return
    connection.execute("BEGIN IMMEDIATE").close()
    try:
        connection.executemany(sql, rows).close()
    except BaseException:
        connection.execute("ROLLBACK").close()
        raise
    connection.execute("COMMIT").close()


def get_client_class(_info: dict[str, Any]) -> type[Client]:
    """What Tortoise asks a backend module for."""
    return Client


#: Tortoise finds a backend by the address's scheme. Importing this module makes ``sqlite:`` mean the client above.
DB_LOOKUP["sqlite"]["engine"] = __name__
