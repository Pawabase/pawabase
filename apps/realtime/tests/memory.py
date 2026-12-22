"""Realtime's test store: FakeTablo's definitions and rows, read the way PostgresData will once it has no env."""

from __future__ import annotations

from typing import Any

from gatekit.data import DataUnavailable


class FakeTabloData:
    def __init__(self, fake: Any) -> None:
        self.fake = fake
        self.next_id = 1

    def _check(self) -> None:
        if self.fake.down:
            raise DataUnavailable("the data database could not be reached")

    async def close(self) -> None:
        return None

    async def resources(self) -> list[dict[str, Any]]:
        self._check()
        return list(self.fake.definitions.values())

    async def schemas(self) -> dict[str, list[dict[str, Any]]]:
        self._check()
        return {row["name"]: list(row.get("fields") or []) for row in self.fake.schemas}

    async def resource(self, name: str) -> dict[str, Any] | None:
        self._check()
        return self.fake.definitions.get(name)

    def _store(self, resource: str) -> dict[str, dict[str, Any]]:
        return self.fake.rows.setdefault(resource, {})

    def _key(self, resource: str) -> str:
        return (self.fake.definitions.get(resource) or {}).get("primary_key") or "id"

    async def list(
        self,
        resource: str,
        *,
        filters: dict[str, Any] | None = None,
        sort: str | None = None,
        limit: int = 50,
        offset: int = 0,
        select: list[str] | None = None,
    ) -> dict[str, Any]:
        self._check()
        rows = list(self._store(resource).values())
        for name, value in (filters or {}).items():
            rows = [row for row in rows if str(row.get(name)) == str(value)]
        if sort:
            for part in reversed([p for p in str(sort).split(",") if p]):
                desc = part.startswith("-")
                name = part[1:] if desc else part
                rows = sorted(rows, key=lambda row: (row.get(name) is None, row.get(name)), reverse=desc)
        total = len(rows)
        page = rows[offset : offset + limit]
        if select:
            page = [{key: row.get(key) for key in select if key in row or key == "id"} for row in page]
        return {"data": [dict(row) for row in page], "total": total}

    async def get(self, resource: str, record_id: Any) -> dict[str, Any] | None:
        self._check()
        store = self._store(resource)
        found = store.get(str(record_id)) or next(
            (row for row in store.values() if str(row.get(self._key(resource))) == str(record_id)), None
        )
        return dict(found) if found else None
