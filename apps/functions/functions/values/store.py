"""The values, sealed in the file and open in memory."""

from __future__ import annotations

from functions.common.clock import now
from functions.store.database import Database, Row


class Values:
    def __init__(self, db: Database) -> None:
        self.db = db
        #: Read on every call, so kept in memory; only this process writes them.
        self._open: dict[str, str] | None = None

    def forget(self) -> None:
        self._open = None

    async def all(self) -> dict[str, str]:
        if self._open is None:
            rows = await self.db.sql("SELECT name, sealed FROM vals")
            self._open = {row["name"]: self.db.open(row["sealed"]) for row in rows}
        return self._open

    async def names(self) -> list[Row]:
        return await self.db.sql("SELECT name, updated_at FROM vals ORDER BY name")

    async def set(self, name: str, value: str) -> None:
        await self.db.sql(
            """
            INSERT INTO vals VALUES (?, ?, ?)
            ON CONFLICT (name) DO UPDATE SET sealed = excluded.sealed, updated_at = excluded.updated_at
            """,
            name,
            self.db.seal(value),
            now(),
        )
        self.forget()

    async def delete(self, name: str) -> None:
        await self.db.sql("DELETE FROM vals WHERE name = ?", name)
        self.forget()
