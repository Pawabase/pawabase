"""Mindr's test store: FakeInstance tables and rows, read the way PostgresData is."""

from __future__ import annotations

from typing import Any

from rows import MemoryData

from tests.support.fakes import ENV


class FakeInstanceData(MemoryData):
    def __init__(self, fake: Any) -> None:
        super().__init__()
        self.fake = fake

    async def resources(self) -> list[dict[str, Any]]:
        return list(self.fake.resources.get(ENV, {}).values())

    async def schemas(self) -> dict[str, list[dict[str, Any]]]:
        found = self.fake.schemas.get(ENV, {})
        if isinstance(found, dict):
            return {name: list((row.get("fields") if isinstance(row, dict) else row) or []) for name, row in found.items()}
        return {}

    async def resource(self, name: str) -> dict[str, Any] | None:
        return self.fake.resources.get(ENV, {}).get(name)

    def _store(self, resource: str) -> dict[str, dict[str, Any]]:
        rows = self.fake.records.setdefault(ENV, {}).setdefault(resource, [])
        if isinstance(rows, dict):
            return rows
        return {str(row.get("id")): row for row in rows}

    async def create(self, resource: str, data: dict[str, Any]) -> dict[str, Any]:
        row = dict(data)
        if "id" not in row:
            row["id"] = str(self.next_id)
            self.next_id += 1
        store = self.fake.records.setdefault(ENV, {}).setdefault(resource, [])
        if isinstance(store, list):
            store.append(row)
        else:
            store[str(row["id"])] = row
        return dict(row)

    async def update(self, resource: str, record_id: Any, data: dict[str, Any]) -> dict[str, Any] | None:
        found = await self.get(resource, record_id)
        if found is None:
            return None
        found.update(data)
        store = self.fake.records.setdefault(ENV, {}).setdefault(resource, [])
        if isinstance(store, list):
            for row in store:
                if str(row.get("id")) == str(record_id):
                    row.update(found)
        else:
            store[str(record_id)] = found
        return dict(found)

    async def delete(self, resource: str, record_id: Any) -> dict[str, Any] | None:
        store = self.fake.records.setdefault(ENV, {}).setdefault(resource, [])
        if isinstance(store, list):
            for row in list(store):
                if str(row.get("id")) == str(record_id):
                    store.remove(row)
                    return row
            return None
        return store.pop(str(record_id), None)
