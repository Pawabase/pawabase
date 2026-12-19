"""Mindr's test store: FakeInstance tables and rows, read the way PostgresData is."""

from __future__ import annotations

from typing import Any

from rows import MemoryData


class FakeInstanceData(MemoryData):
    def __init__(self, fake: Any) -> None:
        super().__init__()
        self.fake = fake

    async def resources(self, env: str) -> list[dict[str, Any]]:
        return list(self.fake.resources.get(env, {}).values())

    async def schemas(self, env: str) -> dict[str, list[dict[str, Any]]]:
        found = self.fake.schemas.get(env, {})
        if isinstance(found, dict):
            return {name: list((row.get("fields") if isinstance(row, dict) else row) or []) for name, row in found.items()}
        return {}

    async def resource(self, env: str, name: str) -> dict[str, Any] | None:
        return self.fake.resources.get(env, {}).get(name)

    def _store(self, env: str, resource: str) -> dict[str, dict[str, Any]]:
        rows = self.fake.records.setdefault(env, {}).setdefault(resource, [])
        if isinstance(rows, dict):
            return rows
        return {str(row.get("id")): row for row in rows}

    async def create(self, env: str, resource: str, data: dict[str, Any]) -> dict[str, Any]:
        row = dict(data)
        if "id" not in row:
            row["id"] = str(self.next_id)
            self.next_id += 1
        store = self.fake.records.setdefault(env, {}).setdefault(resource, [])
        if isinstance(store, list):
            store.append(row)
        else:
            store[str(row["id"])] = row
        return dict(row)

    async def update(self, env: str, resource: str, record_id: Any, data: dict[str, Any]) -> dict[str, Any] | None:
        found = await self.get(env, resource, record_id)
        if found is None:
            return None
        found.update(data)
        store = self.fake.records.setdefault(env, {}).setdefault(resource, [])
        if isinstance(store, list):
            for row in store:
                if str(row.get("id")) == str(record_id):
                    row.update(found)
        else:
            store[str(record_id)] = found
        return dict(found)

    async def delete(self, env: str, resource: str, record_id: Any) -> dict[str, Any] | None:
        store = self.fake.records.setdefault(env, {}).setdefault(resource, [])
        if isinstance(store, list):
            for row in list(store):
                if str(row.get("id")) == str(record_id):
                    store.remove(row)
                    return row
            return None
        return store.pop(str(record_id), None)
