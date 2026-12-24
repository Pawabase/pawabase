"""What a gate reads from the project's own database instead of asking idhub over HTTP.

Everything here is a plain SELECT on ``meta``: the named policies (``pb_policies``), and the views idhub publishes for the rest
(``signing_keys``, ``api_keys``, ``access_settings``). The connection is the service's own role, so it reads exactly what that role was granted.
Anything that has to be *made* (the token a personal or machine key stands for) is not here: that still goes to idhub.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import asyncpg

from gatekit.sqlite.address import is_sqlite
from gatekit.sqlite.directory import SqliteDirectory


def _dsn(url: str) -> str:
    """The URL without the query: asyncpg does not know ``?schema=``. The role's own search_path says where it looks."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme.replace("postgresql", "postgres"), parts.netloc, parts.path, "", ""))


def as_json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, (str, bytes)) else value


class Directory:
    def __init__(self, database_url: str) -> None:
        self.url = _dsn(database_url)
        self._pool: asyncpg.Pool | None = None

    async def _ready(self) -> asyncpg.Pool:
        if self._pool is None:
            self._pool = await asyncpg.create_pool(self.url, min_size=1, max_size=3, command_timeout=10)
        return self._pool

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def policies(self) -> list[dict[str, Any]]:
        rows = await (await self._ready()).fetch("SELECT name, description, condition FROM meta.pb_policies")
        return [{"name": r["name"], "description": r["description"], "condition": as_json(r["condition"])} for r in rows]

    async def public_key(self, kid: str) -> dict[str, Any] | None:
        """The public JWK of a signing key that is not retired (the keys idhub's JWKS lists)."""
        row = await (await self._ready()).fetchrow("SELECT public_jwk FROM meta.signing_keys WHERE kid = $1 AND retired_at IS NULL", kid)
        return as_json(row["public_jwk"]) if row else None

    async def api_key(self, key_hash: str) -> dict[str, Any] | None:
        """The stored key with this hash, and the instance's access rules beside it."""
        pool = await self._ready()
        row = await pool.fetchrow("SELECT id, role, scopes, allowed_ips, allowed_routes, expires_at, revoked_at FROM meta.api_keys WHERE key_hash = $1", key_hash)
        if row is None:
            return None
        rules = await pool.fetchrow("SELECT cors_origins, ip_allowlist, maintenance FROM meta.access_settings")
        return {"key": dict(row), "rules": {k: as_json(v) for k, v in dict(rules).items()} if rules else {}}


def directory_for(database_url: str) -> Directory | SqliteDirectory:
    """The reader for whichever engine the project is on."""
    return SqliteDirectory(database_url) if is_sqlite(database_url) else Directory(database_url)
