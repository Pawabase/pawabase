"""The instance's resource tables on SQLite: :class:`~gatekit.data.pg.PostgresData`'s methods over ``public.db`` and ``meta.db``."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from typing import Any

import aiosqlite

from gatekit.data.pg import DataUnavailable, PostgresData
from gatekit.errors import PawabaseError
from gatekit.sqlite.address import Address
from gatekit.sqlite.connection import connect, on
from gatekit.sqlite.translate import translate
from gatekit.sqlite.values import bind

JSON_TYPES = frozenset({"json", "array", "object", "ref"})


class NeedsPostgres(PawabaseError):
    """Something only a project on Postgres can do. Studio reads the code and says so where the feature is."""

    status = 501
    code = "needs_postgres"

    def __init__(self, what: str) -> None:
        super().__init__(f"{what} needs a project on Postgres. This project is on SQLite.")


def _value(kind: str | None, value: Any) -> Any:
    if value is None:
        return None
    if kind == "boolean":
        return bool(value)
    if (kind in JSON_TYPES or kind == "vector") and isinstance(value, str):
        with contextlib.suppress(ValueError):
            return json.loads(value)
    return value


def _kinds(definition: dict[str, Any]) -> dict[str, str]:
    return {field["name"]: field.get("type") or "string" for field in definition.get("fields") or [] if field.get("name")}


class _Connection:
    """An open file with the few methods the shared code calls on a Postgres connection. One task at a time holds it."""

    def __init__(self, raw: aiosqlite.Connection) -> None:
        self.raw = raw
        self.lock = asyncio.Lock()

    async def _run(self, sql: str, values: tuple[Any, ...]) -> tuple[int, list[dict[str, Any]]]:
        def work(connection: Any) -> tuple[int, list[dict[str, Any]]]:
            cursor = connection.execute(translate(sql, "public"), [bind(value) for value in values])
            rows = [dict(row) for row in cursor.fetchall()]
            return max(cursor.rowcount, 0), rows

        try:
            return await on(self.raw, work)
        except asyncio.CancelledError:
            self.raw._conn.interrupt()  # noqa: SLF001 - the caller gave up waiting: stop the statement too
            raise

    async def fetch(self, sql: str, *values: Any) -> list[dict[str, Any]]:
        return (await self._run(sql, values))[1]

    async def fetchrow(self, sql: str, *values: Any) -> dict[str, Any] | None:
        rows = await self.fetch(sql, *values)
        return rows[0] if rows else None

    async def fetchval(self, sql: str, *values: Any) -> Any:
        row = await self.fetchrow(sql, *values)
        return next(iter(row.values())) if row else None

    async def execute(self, sql: str, *values: Any) -> str:
        return f"DONE {(await self._run(sql, values))[0]}"

    @contextlib.asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        await self.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            await asyncio.shield(self.execute("ROLLBACK"))
            raise
        await self.execute("COMMIT")


class SqliteData(PostgresData):
    """Statements a function wrote run here too, so the connections are confined to the project's own tables."""

    def __init__(self, url: str) -> None:
        self.address = Address.parse(url)
        self._open: dict[tuple[str, bool], _Connection] = {}
        self._opening = asyncio.Lock()

    async def _connection(self, schema: str, *, read_only: bool) -> _Connection:
        key = (schema, read_only)
        async with self._opening:
            if key not in self._open:
                try:
                    raw = await connect(self.address.of(schema), read_only=read_only, confined=True)
                except Exception as exc:  # noqa: BLE001
                    raise DataUnavailable(str(exc)) from exc
                self._open[key] = _Connection(raw)
        return self._open[key]

    async def close(self) -> None:
        for connection in self._open.values():
            await connection.raw.close()
        self._open.clear()

    async def _definitions(self, sql: str) -> list[dict[str, Any]]:
        connection = await self._connection("meta", read_only=True)
        try:
            return await connection.fetch(sql)
        except Exception as exc:  # noqa: BLE001
            raise DataUnavailable(str(exc)) from exc

    async def resources(self) -> list[dict[str, Any]]:
        rows = await self._definitions("SELECT * FROM pb_resources ORDER BY name")
        return [_definition(row) for row in rows]

    async def schemas(self) -> dict[str, list[dict[str, Any]]]:
        rows = await self._definitions("SELECT name, fields FROM pb_schemas")
        return {row["name"]: list(_value("json", row["fields"]) or []) for row in rows}

    async def _with(self, work: Any, *, read_only: bool) -> Any:
        connection = await self._connection("public", read_only=read_only)
        try:
            async with connection.lock:
                return await work(connection)
        except (DataUnavailable, PawabaseError):
            raise
        except Exception as exc:  # noqa: BLE001
            raise DataUnavailable(str(exc)) from exc

    async def _run(self, work: Any) -> Any:
        return await self._with(work, read_only=False)

    _run_anything = _run

    # ── what SQLite says differently ─────────────────────────────────────

    def _out(self, definition: dict[str, Any], record: Any) -> dict[str, Any]:
        kinds = _kinds(definition)
        return {name: _value(kinds.get(name), value) for name, value in dict(record).items()}

    def _bind(self, definition: dict[str, Any], name: str, value: Any) -> Any:
        return json.dumps(value, default=str) if isinstance(value, (dict, list)) else bind(value)

    def _placeholder(self, definition: dict[str, Any], name: str, index: int) -> str:
        return f"${index}"

    async def _plain(self, rows: list[Any]) -> list[dict[str, Any]]:
        """A column is decoded when every resource that has one of that name agrees what it holds."""
        kinds: dict[str, str | None] = {}
        for definition in (await self.known()).values():
            for name, kind in _kinds(definition).items():
                kinds[name] = kind if kinds.get(name, kind) == kind else None
        return [{name: _value(kinds.get(name), value) for name, value in row.items()} for row in rows]

    async def size_bytes(self) -> int | None:
        """The space the project's own tables take."""
        try:
            return self.address.file_of("public").stat().st_size
        except OSError:
            return None

    async def sql(self, statement: str, params: list[Any] | None = None, *, write: bool = False) -> dict[str, Any]:
        if write:
            return await super().sql(statement, params, write=True)

        async def work(connection: _Connection) -> dict[str, Any]:
            rows = await self._plain(await connection.fetch(statement, *(params or [])))
            return {"columns": list(rows[0]) if rows else [], "rows": rows, "row_count": len(rows)}

        return await self._with(work, read_only=True)

    async def search(self, resource: str, *, vector: list[float] | None = None, **asked: Any) -> list[dict[str, Any]]:
        if vector is not None:
            raise NeedsPostgres("Search by meaning")
        return await super().search(resource, **asked)


def _definition(row: dict[str, Any]) -> dict[str, Any]:
    decoded = {name: _value("json", value) if isinstance(value, str) and value[:1] in "[{" else value for name, value in row.items()}
    for name in ("timestamps", "events", "realtime", "capture"):
        if isinstance(decoded.get(name), int):
            decoded[name] = bool(decoded[name])
    return decoded
