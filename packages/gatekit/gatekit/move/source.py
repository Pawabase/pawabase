"""Reading a project's SQLite files: their tables, columns, indexes and rows. Nothing here can write to them."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

from gatekit.sqlite.address import SCHEMAS, Address

BATCH = 1000


@dataclass(frozen=True, slots=True)
class Column:
    name: str
    declared: str
    required: bool = False
    default: str | None = None
    key: int = 0  # its place in the primary key, from 1


@dataclass(slots=True)
class Table:
    schema: str
    name: str
    columns: list[Column] = field(default_factory=list)

    @property
    def names(self) -> list[str]:
        return [column.name for column in self.columns]

    @property
    def key(self) -> list[str]:
        return [column.name for column in sorted(self.columns, key=lambda c: c.key) if column.key]


def quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class Files:
    """The folder a project on SQLite keeps its data in."""

    def __init__(self, folder: str | Path) -> None:
        self.address = Address(Path(folder))
        self._open: dict[str, sqlite3.Connection] = {}

    def schemas(self) -> list[str]:
        return [name for name in SCHEMAS if self.address.file_of(name).exists()]

    def size(self) -> int:
        return sum(path.stat().st_size for path in self.address.folder.glob("*.db*"))

    def connection(self, schema: str) -> sqlite3.Connection:
        if schema not in self._open:
            self._open[schema] = connection = sqlite3.connect(f"file:{quote(str(self.address.file_of(schema)))}?mode=ro", uri=True)
            connection.execute("PRAGMA query_only=ON")
            connection.execute("PRAGMA busy_timeout=10000")
        return self._open[schema]

    def close(self) -> None:
        for connection in self._open.values():
            connection.close()
        self._open.clear()

    def _all(self, schema: str, sql: str, *values: Any) -> list[tuple[Any, ...]]:
        return self.connection(schema).execute(sql, values).fetchall()

    def tables(self, schema: str) -> list[Table]:
        names = self._all(schema, "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' ORDER BY name")
        return [Table(schema, name, self._columns(schema, name)) for (name,) in names]

    def _columns(self, schema: str, table: str) -> list[Column]:
        return [Column(name, kind or "", bool(required), default, key) for _, name, kind, required, default, key in self._all(schema, f"PRAGMA table_info({quoted(table)})")]

    def others(self, schema: str) -> list[tuple[str, str]]:
        """Views and triggers: ``(kind, name)``. They are SQL in SQLite's dialect."""
        return self._all(schema, "SELECT type, name FROM sqlite_master WHERE type IN ('view', 'trigger') ORDER BY type, name")

    def indexes(self, table: Table) -> list[tuple[str, str]]:
        """The indexes someone asked for, ``(name, sql)``: not the ones a key or UNIQUE made by itself."""
        return self._all(table.schema, "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND tbl_name = ? AND sql IS NOT NULL ORDER BY name", table.name)

    def unique(self, table: Table) -> list[list[str]]:
        """The columns of each UNIQUE written in the table itself."""
        found = [row[1] for row in self._all(table.schema, f"PRAGMA index_list({quoted(table.name)})") if row[3] == "u"]
        return [[row[2] for row in self._all(table.schema, f"PRAGMA index_info({quoted(name)})")] for name in found]

    def links(self, table: Table) -> list[tuple[list[str], str, list[str], str]]:
        """Foreign keys: ``(columns, other table, its columns, on delete)``."""
        found: dict[int, tuple[list[str], str, list[str], str]] = {}
        for number, _, other, here, there, _, on_delete, _ in self._all(table.schema, f"PRAGMA foreign_key_list({quoted(table.name)})"):
            link = found.setdefault(number, ([], other, [], on_delete))
            link[0].append(here)
            if there:
                link[2].append(there)
        return list(found.values())

    def count(self, table: Table) -> int:
        return self._all(table.schema, f"SELECT count(*) FROM {quoted(table.name)}")[0][0]

    def rows(self, table: Table, columns: list[str]) -> Iterator[list[tuple[Any, ...]]]:
        """Every row, a batch at a time."""
        cursor = self.connection(table.schema).execute(f"SELECT {', '.join(map(quoted, columns))} FROM {quoted(table.name)}")
        while batch := cursor.fetchmany(BATCH):
            yield batch
