"""Rows from a SQLite table into the Postgres table of the same name, then both compared."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import asyncpg

from gatekit.move.source import Files, Table, quoted
from gatekit.move.values import Unfit, as_text, canonical, without_nul


@dataclass(slots=True)
class Copied:
    schema: str
    table: str
    rows: int = 0
    same: bool = False
    left: list[str] = field(default_factory=list)  # columns Postgres has no place for


class Differs(RuntimeError):
    """What is in Postgres is not what was in the file."""


async def columns_of(connection: asyncpg.Connection, schema: str, table: str) -> dict[str, str]:
    """The table's columns a row can be written to, with their types; empty when there is no such table."""
    rows = await connection.fetch(
        "SELECT a.attname, format_type(a.atttypid, a.atttypmod) AS kind FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
        "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = $1 AND c.relname = $2 AND c.relkind IN ('r', 'p') "
        "AND a.attnum > 0 AND NOT a.attisdropped AND a.attgenerated = '' ORDER BY a.attnum",
        schema,
        table,
    )
    return {row["attname"]: row["kind"] for row in rows}


async def empty(connection: asyncpg.Connection, schemas: list[str]) -> None:
    """Empty every table in *schemas*: what the services wrote as they started would stand beside what they had before."""
    rows = await connection.fetch("SELECT schemaname, tablename FROM pg_tables WHERE schemaname = ANY($1::text[])", schemas)
    if rows:
        await connection.execute("TRUNCATE " + ", ".join(f"{quoted(r['schemaname'])}.{quoted(r['tablename'])}" for r in rows) + " RESTART IDENTITY CASCADE")


@dataclass(slots=True)
class _Pair:
    """A column in Postgres and where its value is in the file: one column, or several that make a list."""

    name: str
    kind: str
    places: list[int]
    several: bool = False


def _pairs(table: Table, target: dict[str, str]) -> tuple[list[str], list[_Pair]]:
    wanted: list[str] = []
    pairs: list[_Pair] = []
    for name, kind in target.items():
        if name in table.names:
            pairs.append(_Pair(name, kind, [len(wanted)]))
            wanted.append(name)
        elif kind.endswith("[]") and f"{name}1" in table.names:
            parts = [f"{name}{n}" for n in range(1, len(table.names) + 1) if f"{name}{n}" in table.names]
            pairs.append(_Pair(name, kind, list(range(len(wanted), len(wanted) + len(parts))), several=True))
            wanted.extend(parts)
    return wanted, pairs


def _texts(table: Table, pairs: list[_Pair], batch: list[tuple[Any, ...]], *, tidy: bool) -> Iterator[list[str | None]]:
    for row in batch:
        out = []
        for pair in pairs:
            value = [row[place] for place in pair.places] if pair.several else row[pair.places[0]]
            try:
                out.append(as_text(without_nul(value) if tidy else value, pair.kind))
            except Unfit as error:
                raise Unfit(f"{table.schema}.{table.name}, column {pair.name}: {error}") from error
        yield out


class _Sum:
    """A sum of every row's hash, so the order the rows come in does not matter."""

    def __init__(self, pairs: list[_Pair]) -> None:
        self.kinds, self.rows, self.total = [pair.kind for pair in pairs], 0, 0

    def add(self, texts: list[str | None]) -> None:
        whole = "\x1f".join("\x00" if text is None else canonical(text, kind) or "" for text, kind in zip(texts, self.kinds, strict=True))
        self.total = (self.total + int.from_bytes(hashlib.blake2b(whole.encode(), digest_size=8).digest())) % 2**64
        self.rows += 1


async def copy_table(files: Files, table: Table, connection: asyncpg.Connection, *, tidy: bool = False, say: Callable[[str], None] = lambda message: None) -> Copied | None:
    """Copy *table* and check that Postgres has the same rows. None when Postgres has no table of that name. *tidy* drops NUL characters."""
    target = await columns_of(connection, table.schema, table.name)
    if not target:
        return None
    wanted, pairs = _pairs(table, target)
    used = set(wanted)
    done = Copied(table.schema, table.name, left=[name for name in table.names if name not in used])
    here = _Sum(pairs)

    async def lines() -> AsyncIterator[bytes]:
        for batch in files.rows(table, wanted):
            page = []
            for texts in _texts(table, pairs, batch, tidy=tidy):
                here.add(texts)
                page.append(",".join("" if text is None else '"' + text.replace('"', '""') + '"' for text in texts))  # CSV: nothing at all is NULL
            yield ("\n".join(page) + "\n").encode()

    if pairs:
        await connection.copy_to_table(table.name, schema_name=table.schema, columns=[pair.name for pair in pairs], source=lines(), format="csv")
    there = _Sum(pairs)
    select = ", ".join(f"{quoted(pair.name)}::text" for pair in pairs)
    async with connection.transaction():
        async for row in connection.cursor(f"SELECT {select} FROM {quoted(table.schema)}.{quoted(table.name)}", prefetch=1000):
            there.add(list(row))
    done.rows, done.same = here.rows, (here.rows, here.total) == (there.rows, there.total)
    if not done.same:
        raise Differs(f"{table.schema}.{table.name}: {here.rows} rows in the file and {there.rows} in Postgres, or their values differ")
    say(f"{table.schema}.{table.name}: {done.rows} rows")
    return done


async def move_sequences(connection: asyncpg.Connection, schemas: list[str]) -> None:
    """Rows came with their numbers, so the next number each table gives out has to follow the highest."""
    rows = await connection.fetch(
        "SELECT n.nspname, c.relname, a.attname, pg_get_serial_sequence(format('%I.%I', n.nspname, c.relname), a.attname) AS sequence "
        "FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = ANY($1::text[]) AND c.relkind IN ('r', 'p') AND a.attnum > 0 AND NOT a.attisdropped",
        schemas,
    )
    for row in rows:
        if row["sequence"]:
            highest = await connection.fetchval(f"SELECT max({quoted(row['attname'])}) FROM {quoted(row['nspname'])}.{quoted(row['relname'])}")
            if highest is not None and highest > 0:
                await connection.execute("SELECT setval($1::regclass, $2)", row["sequence"], highest)
