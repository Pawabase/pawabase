"""Postgres access to tablo's definition tables and each environment's resource schema."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
import uuid
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl, urlsplit, urlunsplit

import asyncpg

from gatekit.data.ids import new_ulid
from gatekit.data.schema import data_schema_name, quote

__all__ = ["DataUnavailable", "PostgresData", "data_schema_name"]


class DataUnavailable(Exception):
    """The data database could not be reached or answered."""


def _plain_url(url: str) -> str:
    parts = urlsplit(url)
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key != "schema"]
    return urlunsplit(parts._replace(query="&".join(f"{k}={v}" for k, v in query)))


def _json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _row(record: asyncpg.Record) -> dict[str, Any]:
    out = {}
    for key, value in dict(record).items():
        if hasattr(value, "isoformat"):
            out[key] = value.isoformat()
        elif isinstance(value, uuid.UUID):
            out[key] = str(value)
        elif isinstance(value, str) and value[:1] in "[{":
            out[key] = _json(value)
        else:
            out[key] = value
    return out


def _vector(value: Any) -> str:
    if isinstance(value, str):
        return value
    return "[" + ",".join(str(float(item)) for item in value) + "]"


def _bind(definition: dict[str, Any], name: str, value: Any) -> Any:
    field = next((item for item in (definition.get("fields") or []) if item.get("name") == name), None)
    if field and field.get("type") == "vector" and value is not None:
        return _vector(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return value


def _placeholder(definition: dict[str, Any], name: str, index: int) -> str:
    field = next((item for item in (definition.get("fields") or []) if item.get("name") == name), None)
    if field and field.get("type") == "vector":
        return f"${index}::vector"
    return f"${index}"


def _definition(record: asyncpg.Record) -> dict[str, Any]:
    row = _row(record)
    for key in ("fields", "operations", "relations", "indexes", "tags", "transformer", "rate_limit"):
        if key in row:
            row[key] = _json(row[key])
    if "fields_" in row and "fields" not in row:
        row["fields"] = _json(row.pop("fields_"))
    return row


class _Connection(asyncpg.Connection):
    """A pooled connection that is not reset on every release: the statements written here change nothing that outlives them, and the reset
    is a trip to the database as long as the statement itself. What can change something (:meth:`PostgresData.sql`) cleans up after itself."""

    def get_reset_query(self) -> str:
        return ""


RESET = "SELECT pg_advisory_unlock_all(); CLOSE ALL; UNLISTEN *; RESET ALL"


class PostgresData:
    """One connection pool on the database that holds definitions and resource tables."""

    #: Seconds a table's definition is used before it is read again. A record's step needs its table, key and field types, which change rarely.
    KEEP = 2.0
    _known: tuple[float, dict[str, dict[str, Any]]] = (float("-inf"), {})
    _reading: asyncio.Lock | None = None

    def __init__(self, url: str) -> None:
        self.url = _plain_url(url)
        self._pool: asyncpg.Pool | None = None

    async def _ready(self) -> asyncpg.Pool:
        if self._pool is None:
            try:
                self._pool = await asyncpg.create_pool(
                    self.url, min_size=0, max_size=5, connection_class=_Connection, server_settings={"search_path": data_schema_name()}
                )
            except Exception as exc:  # noqa: BLE001
                raise DataUnavailable(str(exc)) from exc
        return self._pool

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def resources(self) -> list[dict[str, Any]]:
        pool = await self._ready()
        try:
            rows = await pool.fetch("SELECT * FROM meta.pb_resources ORDER BY name")
        except Exception as exc:  # noqa: BLE001
            raise DataUnavailable(str(exc)) from exc
        return [_definition(row) for row in rows]

    async def schemas(self) -> dict[str, list[dict[str, Any]]]:
        pool = await self._ready()
        try:
            rows = await pool.fetch("SELECT name, fields FROM meta.pb_schemas")
        except Exception as exc:  # noqa: BLE001
            raise DataUnavailable(str(exc)) from exc
        return {row["name"]: list(_json(row["fields"]) or []) for row in rows}

    async def known(self, *names: str) -> dict[str, dict[str, Any]]:
        """Every definition by name, at most ``KEEP`` seconds old, and read again at once when one of *names* is not there."""
        if self._reading is None:
            self._reading = asyncio.Lock()
        asked = time.monotonic()

        def usable() -> bool:
            read_at, held = self._known
            return read_at >= asked or (asked - read_at < self.KEEP and all(name in held for name in names))

        if not usable():
            async with self._reading:  # one read, however many are waiting for it
                if not usable():
                    started = time.monotonic()
                    self._known = (started, {row["name"]: row for row in await self.resources()})
        return self._known[1]

    async def resource(self, name: str) -> dict[str, Any] | None:
        return (await self.known(name)).get(name)

    # ── what an engine says differently ──────────────────────────────────

    def _out(self, _definition: dict[str, Any], record: Any) -> dict[str, Any]:
        return _row(record)

    def _bind(self, definition: dict[str, Any], name: str, value: Any) -> Any:
        return _bind(definition, name, value)

    def _placeholder(self, definition: dict[str, Any], name: str, index: int) -> str:
        return _placeholder(definition, name, index)

    async def _plain(self, rows: list[Any]) -> list[dict[str, Any]]:
        """Rows of a statement no single definition describes."""
        return [_row(row) for row in rows]

    async def size_bytes(self) -> int | None:
        found = await self.sql("SELECT pg_database_size(current_database()) AS size")
        return int(found["rows"][0]["size"]) if found["rows"] else None

    def _table(self, resource: dict[str, Any]) -> str:
        return f"{quote(data_schema_name())}.{quote(resource.get('table') or resource['name'])}"

    def _key(self, resource: dict[str, Any]) -> str:
        return resource.get("primary_key") or "id"

    async def _run(self, work):
        """*work* on a connection, for statements that name their tables in full and leave the session as it was."""
        pool = await self._ready()
        try:
            async with pool.acquire() as conn:
                return await work(conn)
        except DataUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001
            raise DataUnavailable(str(exc)) from exc

    async def _run_anything(self, work):
        """*work* on a connection, for a statement someone else wrote: it finds the project's tables by their short names, and whatever it
        set on the session is gone afterwards."""

        async def confined(conn):
            await conn.execute(f"SET search_path TO {quote(data_schema_name())}")
            try:
                return await work(conn)
            finally:
                await conn.execute(RESET)

        return await self._run(confined)

    async def list(
        self,
        
        resource: str,
        *,
        filters: dict[str, Any] | None = None,
        sort: str | None = None,
        limit: int = 50,
        offset: int = 0,
        select: list[str] | None = None,
        count: bool = True,
    ) -> dict[str, Any]:
        """Records of *resource*. ``total`` takes a second query unless this page shows where they end; without *count* it is then ``None``."""
        definition = await self.resource(resource)
        if definition is None:
            raise KeyError(resource)
        table = self._table(definition)
        clauses, params = [], []
        for name, value in (filters or {}).items():
            params.append(value)
            clauses.append(f"{quote(name)} = ${len(params)}")
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        order = ""
        if sort:
            parts = []
            for item in str(sort).split(","):
                item = item.strip()
                if not item:
                    continue
                desc = item.startswith("-")
                parts.append(f"{quote(item[1:] if desc else item)} {'DESC' if desc else 'ASC'}")
            if parts:
                order = " ORDER BY " + ", ".join(parts)
        columns = ", ".join(quote(name) for name in select) if select else "*"
        limit, offset = max(1, int(limit)), max(0, int(offset))

        async def work(conn):
            rows = await conn.fetch(f"SELECT {columns} FROM {table}{where}{order} LIMIT {limit} OFFSET {offset}", *params)
            total = offset + len(rows) if len(rows) < limit and (rows or not offset) else None
            if total is None and count:
                total = int(await conn.fetchval(f"SELECT count(*) FROM {table}{where}", *params) or 0)
            return {"data": [self._out(definition, row) for row in rows], "total": total}

        return await self._run(work)

    async def get(self, resource: str, record_id: Any) -> dict[str, Any] | None:
        definition = await self.resource(resource)
        if definition is None:
            return None
        key = self._key(definition)

        async def work(conn):
            row = await conn.fetchrow(f"SELECT * FROM {self._table(definition)} WHERE {quote(key)} = $1", record_id)
            return self._out(definition, row) if row else None

        return await self._run(work)

    def _fresh(self, definition: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
        out = dict(data)
        key, kind = self._key(definition), definition.get("id_type") or "ulid"
        if out.get(key) in (None, ""):
            if kind == "uuid":
                out[key] = str(uuid.uuid4())
            elif kind != "integer":
                out[key] = new_ulid()
        if definition.get("timestamps", True):
            now = datetime.now(UTC)
            out.setdefault("created_at", now)
            out.setdefault("updated_at", now)
        return out

    async def create(self, resource: str, data: dict[str, Any]) -> dict[str, Any]:
        definition = await self.resource(resource)
        if definition is None:
            raise KeyError(resource)
        row = self._fresh(definition, data)
        columns = list(row)
        values = [self._bind(definition, name, row[name]) for name in columns]
        placeholders = ", ".join(self._placeholder(definition, name, i) for i, name in enumerate(columns, start=1))
        sql = f"INSERT INTO {self._table(definition)} ({', '.join(quote(c) for c in columns)}) VALUES ({placeholders}) RETURNING *"

        async def work(conn):
            return self._out(definition, await conn.fetchrow(sql, *values))

        return await self._run(work)

    async def update(self, resource: str, record_id: Any, data: dict[str, Any]) -> dict[str, Any] | None:
        definition = await self.resource(resource)
        if definition is None:
            return None
        payload = dict(data)
        if definition.get("timestamps", True):
            payload["updated_at"] = datetime.now(UTC)
        if not payload:
            return await self.get(resource, record_id)
        sets = ", ".join(f"{quote(name)} = {self._placeholder(definition, name, i)}" for i, name in enumerate(payload, start=1))
        values = [self._bind(definition, name, payload[name]) for name in payload]
        values.append(record_id)
        sql = f"UPDATE {self._table(definition)} SET {sets} WHERE {quote(self._key(definition))} = ${len(values)} RETURNING *"

        async def work(conn):
            row = await conn.fetchrow(sql, *values)
            return self._out(definition, row) if row else None

        return await self._run(work)

    async def delete(self, resource: str, record_id: Any) -> dict[str, Any] | None:
        definition = await self.resource(resource)
        if definition is None:
            return None

        async def work(conn):
            row = await conn.fetchrow(
                f"DELETE FROM {self._table(definition)} WHERE {quote(self._key(definition))} = $1 RETURNING *",
                record_id,
            )
            return self._out(definition, row) if row else None

        return await self._run(work)

    async def sql(self, statement: str, params: list[Any] | None = None, *, write: bool = False) -> dict[str, Any]:
        params = list(params or [])

        text = statement.lstrip().split(None, 1)[0].upper() if statement.strip() else ""
        returns = "RETURNING" in statement.upper() or text in {"SELECT", "WITH", "SHOW", "VALUES", "EXPLAIN"}

        async def work(conn):
            if write and not returns:
                status = await conn.execute(statement, *params)
                count = int(status.split()[-1]) if status and status.split()[-1].isdigit() else 0
                return {"columns": [], "rows": [], "row_count": count}
            rows = await conn.fetch(statement, *params)
            decoded = await self._plain(rows)
            return {"columns": list(decoded[0]) if decoded else [], "rows": decoded, "row_count": len(decoded)}

        return await self._run_anything(work)

    async def search(
        self,
        
        resource: str,
        *,
        query: str | None = None,
        vector: list[float] | None = None,
        field: str | None = None,
        limit: int = 10,
        filter: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        definition = await self.resource(resource)
        if definition is None:
            raise KeyError(resource)
        fields = list(definition.get("fields") or [])
        vectors = [f for f in fields if f.get("type") == "vector"]
        column = field or (vectors[0]["name"] if vectors else None)
        if vector is not None and column:
            table = self._table(definition)
            clauses, params = [], [_vector(vector)]
            for name, value in (filter or {}).items():
                params.append(value)
                clauses.append(f"{quote(name)} = ${len(params)}")
            where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
            params.append(max(1, int(limit)))
            sql = (
                f"SELECT *, ({quote(column)} <=> $1::vector) AS distance FROM {table}{where} "
                f"ORDER BY {quote(column)} <=> $1::vector LIMIT ${len(params)}"
            )

            async def work(conn):
                rows = [self._out(definition, row) for row in await conn.fetch(sql, *params)]
                out = []
                for row in rows:
                    distance = float(row.pop("distance", 0) or 0)
                    out.append({"record": row, "score": 1 - distance, "distance": distance})
                return out

            return await self._run(work)
        page = await self.list(resource, filters=filter, limit=limit)
        text = (query or "").lower()
        rows = page["data"]
        if text:
            rows = [row for row in rows if text in json.dumps(row, default=str).lower()]
        return [{"record": row, "score": 1 / (1 + i), "distance": i} for i, row in enumerate(rows[:limit])]

    async def transaction(self, operations: list[dict[str, Any]]) -> list[Any]:
        # Read before a connection is taken: a write that held one and then asked for a second would, with enough of them at once, wait forever.
        known = await self.known(*(str(item.get("resource")) for item in operations))

        async def work(conn):
            results = []
            # one statement already happens in full or not at all
            async with conn.transaction() if len(operations) > 1 else contextlib.nullcontext():
                for item in operations:
                    kind, name, record_id, data = item.get("op"), item.get("resource"), item.get("id"), dict(item.get("data") or {})
                    definition = known.get(name)
                    if definition is None:
                        results.append(None)
                        continue
                    table, key = self._table(definition), quote(self._key(definition))
                    if kind == "create":
                        row = self._fresh(definition, data)
                        columns = list(row)
                        values = [self._bind(definition, column, row[column]) for column in columns]
                        placeholders = ", ".join(self._placeholder(definition, column, i) for i, column in enumerate(columns, start=1))
                        found = await conn.fetchrow(
                            f"INSERT INTO {table} ({', '.join(quote(c) for c in columns)}) VALUES ({placeholders}) RETURNING *",
                            *values,
                        )
                        results.append(self._out(definition, found))
                    elif kind == "update":
                        payload = dict(data)
                        if definition.get("timestamps", True):
                            payload["updated_at"] = datetime.now(UTC)
                        sets = ", ".join(f"{quote(column)} = {self._placeholder(definition, column, i)}" for i, column in enumerate(payload, start=1))
                        values = [self._bind(definition, column, payload[column]) for column in payload]
                        values.append(record_id)
                        found = await conn.fetchrow(f"UPDATE {table} SET {sets} WHERE {key} = ${len(values)} RETURNING *", *values)
                        results.append(self._out(definition, found) if found else None)
                    elif kind == "delete":
                        found = await conn.fetchrow(f"DELETE FROM {table} WHERE {key} = $1 RETURNING *", record_id)
                        results.append(self._out(definition, found) if found else None)
                    elif kind == "increment":
                        # The database adds, in one statement: two at the same moment both count. Reading, adding and writing back loses one.
                        sets = [f"{quote(column)} = COALESCE({quote(column)}, 0) + ${i}" for i, column in enumerate(data, start=1)]
                        values = [int(amount) if isinstance(amount, float) and amount.is_integer() else amount for amount in data.values()]
                        if definition.get("timestamps", True):
                            values.append(datetime.now(UTC))
                            sets.append(f"{quote('updated_at')} = ${len(values)}")
                        values.append(record_id)
                        found = await conn.fetchrow(f"UPDATE {table} SET {', '.join(sets)} WHERE {key} = ${len(values)} RETURNING *", *values)
                        results.append(self._out(definition, found) if found else None)
                    else:
                        results.append(None)
            return results

        return await self._run(work)
