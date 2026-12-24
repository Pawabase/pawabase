"""Putting rows straight into an environment's tables, through tablo's SQL route: no events, webhooks or flows fire.

Seeds and imported history go in this way. A batch is one JSON parameter that the database itself turns into the columns' types.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from gatekit.data import DataUnavailable
from gatekit.data.sqlite import JSON_TYPES
from gatekit.database import SQLITE

from control.container import Control
from control.control.definitions.client import problem_text
from control.control.services import ServiceError, services_of
from control.platform.ids import new_ulid


class RowError(Exception):
    """The database refused the rows. The message is its reason."""


def quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def columns_of(resource: dict[str, Any]) -> list[str]:
    """Every column the resource's table has, the key first."""
    found = [resource.get("primary_key") or "id", *(f["name"] for f in resource.get("fields") or [])]
    if resource.get("owner_field"):
        found.append(resource["owner_field"])
    if resource.get("timestamps", True):
        found += ["created_at", "updated_at"]
    return list(dict.fromkeys(found))


def _from_json(resource: dict[str, Any], column: str) -> str:
    """A column's value out of one row of ``json_each``. A document stays JSON text, the way the data API stores one."""
    kind = next((f.get("type") for f in resource.get("fields") or [] if f["name"] == column), None)
    path = "'$." + json.dumps(column).replace("'", "''") + "'"
    return f"NULLIF(value -> {path}, 'null')" if kind in JSON_TYPES else f"json_extract(value, {path})"


class Rows:
    def __init__(self, n: Control) -> None:
        self.n = n

    async def sql(self, sql: str, params: list[Any] | None = None, *, write: bool = False) -> dict[str, Any]:
        try:
            if self.n.data is not None:
                return await self.n.data.sql(sql, params or [], write=write)
            return await services_of(self.n).call(
                "POST", "/internal/v1/sql", json={"sql": sql, "params": params or [], "write": write}
            )
        except DataUnavailable as exc:
            raise RowError(str(exc)) from exc
        except ServiceError as exc:
            raise RowError(problem_text(exc)) from exc

    async def select(self, resource: dict[str, Any], *, limit: int) -> list[dict[str, Any]]:
        table, key = quote(resource.get("table") or resource["name"]), quote(resource.get("primary_key") or "id")
        answer = await self.sql(f"SELECT * FROM {table} ORDER BY {key} LIMIT {int(limit)}")
        names = answer.get("columns") or []
        return [row if isinstance(row, dict) else dict(zip(names, row, strict=False)) for row in answer.get("rows") or []]

    async def empty(self, resource: dict[str, Any]) -> bool:
        """Whether the table has no rows. One that isn't made yet counts as empty."""
        try:
            return not await self.select(resource, limit=1)
        except RowError:
            return True

    def complete(self, resource: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
        """A new row as the table needs it: declared defaults, a key and timestamps where the row gives none."""
        known = columns_of(resource)
        defaults = {f["name"]: f["default"] for f in resource.get("fields") or [] if "default" in f}
        out = {k: v for k, v in {**defaults, **row}.items() if k in known}
        key, kind = known[0], resource.get("id_type") or "ulid"
        if out.get(key) is None:
            out.pop(key, None)
            if kind in ("ulid", "uuid"):
                out[key] = new_ulid() if kind == "ulid" else str(uuid.uuid4())
        if resource.get("timestamps", True):
            now = datetime.now(UTC).isoformat()
            out["created_at"] = out.get("created_at") or now
            out["updated_at"] = out.get("updated_at") or now
        return out

    async def insert(self, resource: dict[str, Any], rows: list[dict[str, Any]], *, columns: list[str], skip_existing: bool = False) -> int:
        """Insert rows that all give *columns*. Returns how many went in. All or none, unless *skip_existing* leaves out those already there."""
        if not rows:
            return 0
        table = quote(resource.get("table") or resource["name"])
        names = ", ".join(quote(c) for c in columns)
        conflict = " ON CONFLICT DO NOTHING" if skip_existing else ""
        if self.n.engine == SQLITE:
            given = f"SELECT {', '.join(_from_json(resource, c) for c in columns)} FROM json_each($1) WHERE true"
        else:
            given = f"SELECT {names} FROM jsonb_populate_recordset(NULL::{table}, $1::jsonb)"
        answer = await self.sql(
            f"INSERT INTO {table} ({names}) {given}{conflict} RETURNING {names.split(', ')[0]}",
            [json.dumps([{c: row.get(c) for c in columns} for row in rows], default=str)],
            write=True,
        )
        return len(answer.get("rows") or []) or int(answer.get("row_count") or 0)

    async def restart_serial(self, resource: dict[str, Any]) -> None:
        """After rows went in with their own integer keys: the next generated key comes after them (SQLite sees to that itself)."""
        if self.n.engine == SQLITE:
            return
        table, key = resource.get("table") or resource["name"], resource.get("primary_key") or "id"
        literal = quote(table).replace("'", "''")
        await self.sql(
            f"SELECT setval(pg_get_serial_sequence('{literal}', '{key}'), COALESCE((SELECT MAX({quote(key)}) FROM {quote(table)}), 1))", write=True
        )
