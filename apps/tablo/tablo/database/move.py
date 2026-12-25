"""Moving this project from SQLite files to Postgres::

    python -m tablo.database.move check --from /data/sqlite
    python -m tablo.database.move copy  --from /data/sqlite --to postgres://postgres:…@db:24583/pawabase --tablo postgres://tablo:…@db:24583/pawabase

(MOVE_TO and MOVE_TABLO in the environment do the same and keep the passwords out of the process list.)

``check`` reads the files while the project runs and says what Postgres would refuse. ``copy`` is run with the project stopped, on a Postgres where each
service has made its own tables (starting it once does that). It copies every service's rows, makes the project's own tables from their definitions,
copies those, and compares both sides. The files are never written to. Each prints a report as JSON on its last line; ``copy`` ends with 1 when
anything failed, and that Postgres is then to be thrown away.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

import asyncpg
from gatekit.move import Column, Files, Table, Unfit, copy_table, empty, move_sequences
from gatekit.move.copying import columns_of
from gatekit.move.source import quoted
from gatekit.move.values import as_text, longest, without_nul

from tablo.engine.source import DataSource
from tablo.engine.sql import SqlError, column_type
from tablo.engine.store import ResourceSpec
from tablo.structure import schema as structure

PUBLIC = "public"
#: What each service wrote, by schema. The project's own tables are in ``public``.
SERVICES = ("meta", "idhub", "storage", "flows", "control", "mail", "realtime", "logs")
KEYS = {"uuid": "uuid", "ulid": "character(26)", "integer": "bigint"}
SHOWN = 20
_PLAIN_DEFAULT = re.compile(r"^(?:-?\d+(?:\.\d+)?|'(?:[^']|'')*'|NULL|TRUE|FALSE)$", re.IGNORECASE)


# ── what a column becomes ────────────────────────────────────────────────


def specs(files: Files) -> dict[str, ResourceSpec]:
    """The definitions of the project's tables, by table."""
    if "meta" not in files.schemas():
        return {}
    wanted = ("name", '"table"', "primary_key", "id_type", "fields", "timestamps", "owner_field", "relations", "indexes")
    found = {}
    for row in files.connection("meta").execute(f"SELECT {', '.join(wanted)} FROM pb_resources"):
        name, table, key, id_type, fields, timestamps, owner, relations, indexes = row
        lists = [json.loads(value) if value else [] for value in (fields, relations, indexes)]
        found[table] = ResourceSpec(name, table, key, id_type, lists[0], bool(timestamps), owner, lists[1], lists[2])
    return found


def _declared(column: Column) -> str:
    """The Postgres type a hand-made column asks for. SQLite takes any word, so this goes by what the word holds, as SQLite does."""
    word = column.declared.upper()
    for part, kind in (
        ("BOOL", "boolean"), ("INT", "bigint"), ("JSON", "jsonb"), ("UUID", "uuid"), ("TIMESTAMP", "timestamp with time zone"), ("DATETIME", "timestamp with time zone"),
        ("DATE", "date"), ("CHAR", "text"), ("TEXT", "text"), ("CLOB", "text"), ("REAL", "double precision"), ("FLOA", "double precision"), ("DOUB", "double precision"),
        ("DEC", "numeric"), ("NUM", "numeric"), ("BLOB", "bytea"),
    ):  # fmt: skip
        if part in word:
            return kind
    return "text"


def _fits(files: Files, table: Table, column: str, kind: str) -> bool:
    try:
        for batch in files.rows(table, [column]):
            for (value,) in batch:
                as_text(value, kind)
    except Unfit:
        return False
    return True


def kind_of(files: Files, table: Table, column: Column) -> str:
    """The type a column without a definition gets: the one it asks for when every value fits, else text, which takes them all."""
    kind = _declared(column)
    if kind == "text" and any(isinstance(value, bytes) for batch in files.rows(table, [column.name]) for (value,) in batch):
        return "bytea"
    return kind if _fits(files, table, column.name, kind) else "text"


def types(files: Files, table: Table, spec: ResourceSpec | None) -> dict[str, str]:
    """Every column of one of the project's own tables, with its type in Postgres."""
    found = {}
    for column in table.columns:
        field = spec.field_map.get(column.name) if spec else None
        if spec and column.name == spec.primary_key and column.name not in {f["name"] for f in spec.fields}:
            found[column.name] = KEYS.get(spec.id_type, "bigint")
        else:
            found[column.name] = column_type("postgres", field) if field else kind_of(files, table, column)
    return found


# ── before the move ──────────────────────────────────────────────────────


def _unfit(files: Files, table: Table, kinds: dict[str, str], *, service: bool, tidy: bool) -> Iterable[tuple[str, str]]:
    """The first value of each column that its type refuses, with the row's key."""
    keys = table.key or table.names[:1]
    wrong: dict[str, str] = {}
    counts: dict[str, int] = {}
    for batch in files.rows(table, [*keys, *kinds]):
        for row in batch:
            for (name, kind), value in zip(kinds.items(), row[len(keys) :], strict=True):
                try:
                    text = as_text(without_nul(value) if tidy else value, kind)
                    if service and text and len(text) > (longest(kind) or len(text)):
                        raise Unfit(f"{text[:60]!r} is longer than {longest(kind)} characters")
                except Unfit as error:
                    counts[name] = counts.get(name, 0) + 1
                    wrong.setdefault(name, f"{error} (row {', '.join(str(part) for part in row[: len(keys)])})")
    for name, message in wrong.items():
        yield name, message + (f", and {counts[name] - 1} more" if counts[name] > 1 else "")


def check(files: Files) -> dict[str, Any]:
    """What would stop the move (``problems``) and what does not come along (``left``). Reads every row once."""
    problems: list[dict[str, str]] = []
    defined, total = specs(files), 0
    left: list[str] = []
    for schema in files.schemas():
        for table in files.tables(schema):
            total += files.count(table)
            if schema == PUBLIC:
                kinds = types(files, table, defined.get(table.name))
            else:  # a service's own tables are declared with the types they have in Postgres
                kinds = {column.name: column.declared for column in table.columns if column.declared}
            problems += [{"table": table.name if schema == PUBLIC else f"{schema}.{table.name}", "column": name, "problem": message}
                         for name, message in _unfit(files, table, kinds, service=schema != PUBLIC, tidy=schema == "logs")]  # fmt: skip
        if schema == PUBLIC:
            left += [f"the {kind} {name}: it is SQL written for SQLite" for kind, name in files.others(schema)]
    return {"ok": not problems, "rows": total, "bytes": files.size(), "problems": problems[:SHOWN], "more": max(0, len(problems) - SHOWN), "left": left}


# ── the project's own tables ─────────────────────────────────────────────


def _new_table(table: Table, kinds: dict[str, str], unique: list[list[str]]) -> str:
    alone = table.key if len(table.key) == 1 else []
    parts = []
    for column in table.columns:
        text = f"{quoted(column.name)} {kinds[column.name]}"
        if column.name in alone and kinds[column.name] == "bigint":
            text += " GENERATED BY DEFAULT AS IDENTITY"
        elif column.default is not None and _PLAIN_DEFAULT.match(column.default) and kinds[column.name] != "bytea":
            default = column.default if kinds[column.name] != "boolean" else {"0": "false", "1": "true"}.get(column.default, column.default)
            text += f" DEFAULT {default}"
        elif column.default and column.default.upper() in ("CURRENT_TIMESTAMP", "NOW()") and kinds[column.name].startswith("timestamp"):
            text += " DEFAULT now()"
        parts.append(text + (" NOT NULL" if column.required else ""))
    if table.key:
        parts.append(f"PRIMARY KEY ({', '.join(map(quoted, table.key))})")
    parts += [f"UNIQUE ({', '.join(map(quoted, columns))})" for columns in unique]
    return f"CREATE TABLE {quoted(PUBLIC)}.{quoted(table.name)} ({', '.join(parts)})"


async def _try(source: DataSource, sql: str) -> str | None:
    try:
        await source.execute(sql)
    except Exception as error:  # noqa: BLE001 - whatever Postgres says goes in the report
        return str(error).splitlines()[0]
    return None


async def make_table(files: Files, source: DataSource, table: Table, spec: ResourceSpec | None) -> None:
    """The table as its definition has it, with every column the file has, and nothing in it."""
    kinds = types(files, table, spec)
    if spec is None:
        await source.execute(_new_table(table, kinds, files.unique(table)))
        return
    seen = await structure.observe(source, spec)
    for change in structure.plan("postgres", spec, seen, "00000000"):
        if change.op != "add_index":
            for statement, _ in change.steps:
                await source.execute(statement)
    there = {column["name"]: column for column in (await structure.observe(source, spec)).columns}
    name = f"{quoted(PUBLIC)}.{quoted(table.name)}"
    for column in there.keys() - set(table.names):  # defined and not applied yet: it still is not after the move
        await source.execute(f"ALTER TABLE {name} DROP COLUMN {quoted(column)}")
    for column in table.columns:
        if column.name not in there:  # added in the SQL editor, or parked by a migration
            await source.execute(f"ALTER TABLE {name} ADD COLUMN {quoted(column.name)} {kinds[column.name]}")
            continue
        held = files.connection(PUBLIC).execute(
            f"SELECT max(length({quoted(column.name)})), sum({quoted(column.name)} IS NULL) FROM {quoted(table.name)}"
        ).fetchone()  # fmt: skip
        most = longest(kinds[column.name])
        if most and (held[0] or 0) > most:  # SQLite never held anyone to a length: keep what is there
            await source.execute(f"ALTER TABLE {name} ALTER COLUMN {quoted(column.name)} TYPE text")
        if held[1] and not there[column.name]["nullable"]:
            await source.execute(f"ALTER TABLE {name} ALTER COLUMN {quoted(column.name)} DROP NOT NULL")


async def add_indexes(files: Files, source: DataSource, table: Table, spec: ResourceSpec | None) -> list[str]:
    """The indexes and links, after the rows (much faster than keeping them up to date). Returns what could not be made."""
    left = []
    if spec is not None:
        for change in structure.plan("postgres", spec, await structure.observe(source, spec), "00000000"):
            if change.op != "add_index":  # it would also put away the columns the definition does not have
                continue
            for statement, _ in change.steps:
                if problem := await _try(source, statement):
                    left.append(f"{table.name}: {change.detail} ({problem})")
    known = {index["name"] for index in (await structure.observe(source, spec or ResourceSpec(table.name, table.name))).indexes}
    for name, sql in files.indexes(table):
        if name not in known and (problem := await _try(source, sql)):
            left.append(f"the index {name} ({problem})")
    for columns, other, there, on_delete in files.links(table):
        sql = (f"ALTER TABLE {quoted(PUBLIC)}.{quoted(table.name)} ADD FOREIGN KEY ({', '.join(map(quoted, columns))}) REFERENCES {quoted(PUBLIC)}.{quoted(other)}"
               + (f" ({', '.join(map(quoted, there))})" if there else "") + f" ON DELETE {on_delete}")  # fmt: skip
        if problem := await _try(source, sql):
            left.append(f"the link from {table.name} to {other} ({problem})")
    return left


# ── the move ─────────────────────────────────────────────────────────────


async def copy(files: Files, to: str, tablo: str, *, say: Any = print) -> dict[str, Any]:
    """Everything in *files* into the Postgres at *to* (a superuser's address). *tablo* is tablo's own, so the tables it makes are its."""
    report: dict[str, Any] = {"tables": 0, "rows": 0, "left": []}
    defined = specs(files)
    here = [schema for schema in SERVICES if schema in files.schemas()]
    admin = await asyncpg.connect(to, statement_cache_size=0, command_timeout=None)
    source = await DataSource(f"{tablo}{'&' if '?' in tablo else '?'}schema={PUBLIC}", "move").connect()

    async def fill(table: Table) -> None:
        done = await copy_table(files, table, admin, tidy=table.schema == "logs", say=say)
        if done is None:
            if rows := files.count(table):
                report["left"].append(f"{table.schema}.{table.name}: {rows} rows of an older version")
            return
        report["tables"] += 1
        report["rows"] += done.rows
        report["left"] += [f"{table.schema}.{table.name}: the column {name}, which is no longer used" for name in done.left]

    try:
        await admin.execute("SET session_replication_role = replica")  # links are checked by neither side while the tables fill one after another
        await admin.execute("SET TIME ZONE 'UTC'")
        await empty(admin, here)
        for schema in here:
            for table in files.tables(schema):
                await fill(table)
        own = files.tables(PUBLIC) if PUBLIC in files.schemas() else []
        there = {name for name in [t.name for t in own] if await columns_of(admin, PUBLIC, name)}
        for table in own:
            if table.name in there:
                await admin.execute(f"DROP TABLE {quoted(PUBLIC)}.{quoted(table.name)} CASCADE")
            await make_table(files, source, table, defined.get(table.name))
            await fill(table)
        for table in own:
            report["left"] += await add_indexes(files, source, table, defined.get(table.name))
        report["left"] += [f"the {kind} {name}: it is SQL written for SQLite" for kind, name in (files.others(PUBLIC) if own else [])]
        await move_sequences(admin, [*here, PUBLIC])
        await admin.execute("ANALYZE")
    finally:
        await source.close()
        await admin.close()
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tablo.database.move", description="Move this project from SQLite files to Postgres.")
    parser.add_argument("what", choices=("check", "copy"))
    parser.add_argument("--from", dest="folder", required=True, help="the folder with the SQLite files")
    parser.add_argument("--to", default=os.getenv("MOVE_TO", ""), help="the superuser's address of the new Postgres (copy)")
    parser.add_argument("--tablo", default=os.getenv("MOVE_TABLO", ""), help="tablo's own address there (copy)")
    given = parser.parse_args(argv)
    files = Files(given.folder)
    if not files.schemas():
        parser.error(f"there is no SQLite project in {given.folder}")
    try:
        if given.what == "check":
            report = check(files)
            ok = report["ok"]
        else:
            if urlsplit(given.to).scheme not in ("postgres", "postgresql") or not given.tablo:
                parser.error("copy needs --to and --tablo")
            report, ok = asyncio.run(copy(files, given.to, given.tablo, say=lambda message: print(message, flush=True))), True
    except (Unfit, SqlError, RuntimeError, asyncpg.PostgresError, OSError) as error:
        report, ok = {"error": str(error).splitlines()[0]}, False
    finally:
        files.close()
    print(json.dumps({**report, "ok": ok}, ensure_ascii=False), flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
