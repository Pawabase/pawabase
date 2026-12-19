"""In-memory resource tables for tests that already keep rows in a fake."""

from __future__ import annotations

from typing import Any

from rows.pg import DataUnavailable


class MemoryData:
    """The same methods as :class:`~rows.pg.PostgresData`, over dictionaries the tests already fill."""

    def __init__(
        self,
        *,
        resources: dict[str, dict[str, dict[str, Any]]] | None = None,
        schemas: dict[str, dict[str, list[dict[str, Any]]]] | None = None,
        records: dict[str, dict[str, dict[str, dict[str, Any]]]] | None = None,
        down: Any = None,
    ) -> None:
        self._resources = resources if resources is not None else {}
        self._schemas = schemas if schemas is not None else {}
        self._records = records if records is not None else {}
        self._down = down
        self.next_id = 1

    def _check(self) -> None:
        if self._down and (self._down() if callable(self._down) else self._down):
            raise DataUnavailable("the data database could not be reached")

    async def close(self) -> None:
        return None

    async def resources(self, env: str) -> list[dict[str, Any]]:
        self._check()
        return list(self._resources.get(env, {}).values())

    async def schemas(self, env: str) -> dict[str, list[dict[str, Any]]]:
        self._check()
        return dict(self._schemas.get(env, {}))

    async def resource(self, env: str, name: str) -> dict[str, Any] | None:
        self._check()
        return self._resources.get(env, {}).get(name)

    def _store(self, env: str, resource: str) -> dict[str, dict[str, Any]]:
        return self._records.setdefault(env, {}).setdefault(resource, {})

    def _key(self, env: str, resource: str) -> str:
        return (self._resources.get(env, {}).get(resource) or {}).get("primary_key") or "id"

    async def list(
        self,
        env: str,
        resource: str,
        *,
        filters: dict[str, Any] | None = None,
        sort: str | None = None,
        limit: int = 50,
        offset: int = 0,
        select: list[str] | None = None,
    ) -> dict[str, Any]:
        self._check()
        rows = list(self._store(env, resource).values())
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

    async def get(self, env: str, resource: str, record_id: Any) -> dict[str, Any] | None:
        self._check()
        store = self._store(env, resource)
        found = store.get(str(record_id)) or next((row for row in store.values() if str(row.get(self._key(env, resource))) == str(record_id)), None)
        return dict(found) if found else None

    async def create(self, env: str, resource: str, data: dict[str, Any]) -> dict[str, Any]:
        self._check()
        row = dict(data)
        key = self._key(env, resource)
        if key not in row:
            row[key] = str(self.next_id)
            self.next_id += 1
        self._store(env, resource)[str(row[key])] = row
        return dict(row)

    async def update(self, env: str, resource: str, record_id: Any, data: dict[str, Any]) -> dict[str, Any] | None:
        found = await self.get(env, resource, record_id)
        if found is None:
            return None
        found.update(data)
        self._store(env, resource)[str(found[self._key(env, resource)])] = found
        return dict(found)

    async def delete(self, env: str, resource: str, record_id: Any) -> dict[str, Any] | None:
        self._check()
        return self._store(env, resource).pop(str(record_id), None)

    async def sql(self, env: str, statement: str, params: list[Any] | None = None, *, write: bool = False) -> dict[str, Any]:
        self._check()
        return {"columns": [], "rows": [], "row_count": 0}

    async def search(self, env: str, resource: str, **query: Any) -> list[dict[str, Any]]:
        page = await self.list(env, resource, filters=query.get("filter"), limit=int(query.get("limit") or 10))
        return [{"record": row, "score": 1.0, "distance": 0.0} for row in page["data"]]

    async def transaction(self, env: str, operations: list[dict[str, Any]]) -> list[Any]:
        results = []
        for item in operations:
            kind, name, record_id, data = item.get("op"), item.get("resource"), item.get("id"), dict(item.get("data") or {})
            if kind == "create":
                results.append(await self.create(env, name, data))
            elif kind == "update":
                results.append(await self.update(env, name, record_id, data))
            elif kind == "delete":
                results.append(await self.delete(env, name, record_id))
            elif kind == "increment":
                current = await self.get(env, name, record_id) or {}
                patch = {key: (current.get(key) or 0) + amount for key, amount in data.items()}
                results.append(await self.update(env, name, record_id, patch))
            else:
                results.append(None)
        return results
