"""The source project's own Postgres, read directly (Supabase): a connection the importer opens and closes itself."""

from __future__ import annotations

from typing import Any

import asyncpg


class DataSourceError(RuntimeError):
    """The database is unreachable or refused the query."""


class DataSource:
    def __init__(self, url: str, alias: str) -> None:
        self.url = url
        self.alias = alias
        self.dialect = "postgres"
        self.client: asyncpg.Connection | None = None

    async def connect(self) -> asyncpg.Connection:
        if self.client is None:
            try:
                self.client = await asyncpg.connect(self.url, timeout=15)
            except (OSError, asyncpg.PostgresError, ValueError) as exc:
                raise DataSourceError(f"the environment database can't be reached: {exc}") from exc
        return self.client

    async def fetch(self, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
        client = await self.connect()
        try:
            return [dict(row) for row in await client.fetch(sql, *(params or []))]
        except (asyncpg.PostgresError, OSError) as exc:
            raise DataSourceError(str(exc)) from exc

    async def close(self) -> None:
        if self.client is not None:
            await self.client.close()
            self.client = None
