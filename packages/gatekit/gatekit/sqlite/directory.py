"""What a gate reads from a project on SQLite: the same facts :class:`gatekit.direct.Directory` reads from Postgres.

SQLite has no views across files, so what idhub publishes in ``meta`` on Postgres (the public halves of the signing keys, what a key allows, the
access rules) is read here from idhub's own file, naming only those columns. The connections are read-only.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import aiosqlite

from gatekit.sqlite.address import Address
from gatekit.sqlite.connection import connect, on
from gatekit.sqlite.values import parse_moment


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, (str, bytes)) else value


class SqliteDirectory:
    def __init__(self, database_url: str) -> None:
        self.address = Address.parse(database_url)
        self._open: dict[str, aiosqlite.Connection] = {}
        self._lock = asyncio.Lock()

    async def _fetch(self, schema: str, sql: str, *values: Any) -> list[dict[str, Any]]:
        async with self._lock:
            if schema not in self._open:  # raises until its service has made the file; the caller asks idhub meanwhile
                self._open[schema] = await connect(Address(self.address.folder, schema), read_only=True)
        return await on(self._open[schema], lambda connection: [dict(row) for row in connection.execute(sql, values).fetchall()])

    async def close(self) -> None:
        for connection in self._open.values():
            await connection.close()
        self._open.clear()

    async def policies(self) -> list[dict[str, Any]]:
        rows = await self._fetch("meta", "SELECT name, description, condition FROM pb_policies")
        return [row | {"condition": _json(row["condition"])} for row in rows]

    async def public_key(self, kid: str) -> dict[str, Any] | None:
        rows = await self._fetch("idhub", "SELECT public_jwk FROM signing_keys WHERE kid = ? AND retired_at IS NULL", kid)
        return _json(rows[0]["public_jwk"]) if rows else None

    async def api_key(self, key_hash: str) -> dict[str, Any] | None:
        rows = await self._fetch(
            "idhub", "SELECT id, role, scopes, allowed_ips, allowed_routes, expires_at, revoked_at FROM api_keys WHERE key_hash = ?", key_hash
        )
        if not rows:
            return None
        key = rows[0] | {name: parse_moment(rows[0][name]) for name in ("expires_at", "revoked_at")}
        found = await self._fetch(
            "idhub",
            "SELECT settings -> 'cors_origins' AS cors_origins, settings -> 'ip_allowlist' AS ip_allowlist, settings -> 'maintenance' AS maintenance "
            "FROM settings ORDER BY id LIMIT 1",
        )
        return {"key": key, "rules": {name: _json(value) for name, value in found[0].items()} if found else {}}
