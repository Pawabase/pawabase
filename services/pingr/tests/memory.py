"""Pingr's test store: FakeTablo's definitions and rows, read the way PostgresData is."""

from __future__ import annotations

from typing import Any

from rows import DataUnavailable, MemoryData


class FakeTabloData(MemoryData):
    def __init__(self, fake: Any) -> None:
        super().__init__()
        self.fake = fake

    def _check(self) -> None:
        if self.fake.down:
            raise DataUnavailable("the data database could not be reached")

    async def resources(self, env: str) -> list[dict[str, Any]]:
        self._check()
        return list(self.fake.definitions.values())

    async def schemas(self, env: str) -> dict[str, list[dict[str, Any]]]:
        self._check()
        return {row["name"]: list(row.get("fields") or []) for row in self.fake.schemas}

    async def resource(self, env: str, name: str) -> dict[str, Any] | None:
        self._check()
        return self.fake.definitions.get(name)

    def _store(self, env: str, resource: str) -> dict[str, dict[str, Any]]:
        return self.fake.rows.setdefault(resource, {})

    def _key(self, env: str, resource: str) -> str:
        return (self.fake.definitions.get(resource) or {}).get("primary_key") or "id"
