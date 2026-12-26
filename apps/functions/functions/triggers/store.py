"""The triggers of every function."""

from __future__ import annotations

import json
import time
from typing import Any

from functions.common.clock import now
from functions.store.database import Database, Row, read

COLUMNS = ("function", "kind", "event", "cron", "every", "timezone", "data", "enabled", "next_at")


class Triggers:
    def __init__(self, db: Database) -> None:
        self.db = db
        #: Looked at for every event, so kept in memory; only this process writes them.
        self._listening: list[Row] | None = None

    def forget(self) -> None:
        self._listening = None

    async def all(self, function: str | None = None) -> list[Row]:
        rows = await self.db.sql("SELECT * FROM triggers WHERE ? IS NULL OR function = ? ORDER BY id", function, function)
        return [read(row, written=["data"], flags=["enabled"]) for row in rows]

    async def get(self, id_: int) -> Row | None:
        rows = await self.db.sql("SELECT * FROM triggers WHERE id = ?", id_)
        return read(rows[0], written=["data"], flags=["enabled"]) if rows else None

    async def listening(self) -> list[Row]:
        """The ones that wait for events, and are on."""
        if self._listening is None:
            self._listening = [trigger for trigger in await self.all() if trigger["enabled"] and trigger["kind"] == "event"]
        return self._listening

    async def due(self) -> list[Row]:
        """The schedules whose time has come."""
        rows = await self.db.sql("SELECT * FROM triggers WHERE kind = 'schedule' AND enabled = 1 AND next_at <= ?", time.time())
        return [read(row, written=["data"], flags=["enabled"]) for row in rows]

    async def add(self, trigger: dict[str, Any]) -> int:
        places = ", ".join("?" * len(COLUMNS))
        made = await self.db.sql(
            f"INSERT INTO triggers ({', '.join(COLUMNS)}, created_at) VALUES ({places}, ?) RETURNING id", *self._columns(trigger), now()
        )
        self.forget()
        return made[0]["id"]

    async def replace(self, id_: int, trigger: dict[str, Any]) -> None:
        changes = ", ".join(f"{column} = ?" for column in COLUMNS)
        await self.db.sql(f"UPDATE triggers SET {changes} WHERE id = ?", *self._columns(trigger), id_)
        self.forget()

    async def delete(self, id_: int) -> None:
        await self.db.sql("DELETE FROM triggers WHERE id = ?", id_)
        self.forget()

    @staticmethod
    def _columns(trigger: dict[str, Any]) -> list[Any]:
        row = {**trigger, "data": json.dumps(trigger.get("data") or {}), "enabled": int(trigger["enabled"])}
        return [row.get(column) for column in COLUMNS]
