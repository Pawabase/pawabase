"""Everything a person made, as one document, for a backup of the project. Values and secrets stay sealed; history is left out."""

from __future__ import annotations

import sqlite3

from functions.store.database import Database, Row
from functions.store.schema import KEEP_CURRENT, columns_of

TABLES = ("functions", "vals", "triggers", "webhooks", "incoming")


async def save(db: Database) -> dict[str, list[Row]]:
    return {table: await db.sql(f"SELECT * FROM {table}") for table in TABLES}


async def load(db: Database, copy: dict[str, list[Row]]) -> None:
    """Replace what is here with *copy*. What it holds that this version does not know is dropped."""

    def write(connection: sqlite3.Connection) -> None:
        for table in TABLES:
            known = columns_of(connection, table)
            connection.execute(f"DELETE FROM {table}")
            for row in copy.get(table, []):
                row = {name: value for name, value in row.items() if name in known}
                places = ", ".join("?" * len(row))
                connection.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({places})", tuple(row.values()))
        connection.execute("DELETE FROM jobs WHERE state IN ('waiting', 'running')")  # work of what was here before
        connection.execute("DELETE FROM versions")
        connection.execute(KEEP_CURRENT)

    await db.together(write)
