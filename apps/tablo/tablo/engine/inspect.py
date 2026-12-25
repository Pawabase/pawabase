"""Reading a developer database's structure, for Studio and for migrations."""

from __future__ import annotations

import logging
import re
from typing import Any

from gatekit.sqlite import SCHEMAS
from gatekit.lazy import lazy

from tablo.engine.source import DataSource
from tablo.engine.sql import check_identifier

sqlglot, exp = lazy("sqlglot"), lazy("sqlglot.expressions")

# sqlglot logs a warning each time it keeps a statement it cannot model (``EXPLAIN``, ``SHOW``) as a command; that is expected here.
logging.getLogger("sqlglot").setLevel(logging.ERROR)


# Catalogues and temporary schemas are not part of the database a person browses.
_HIDDEN_SCHEMAS = ("pg_catalog", "information_schema", "pg_toast")


def _schema_expr(schema: str | None) -> str:
    """A SQL expression for the schema a catalogue query should read. ``None`` is the connection's current schema."""
    if not schema:
        return "current_schema()"
    check_identifier(schema)
    return "'" + schema + "'"


def writable_schemas(source: DataSource) -> set[str]:
    """Schemas Studio may change.

    ``public`` is the one people edit. The environment's own schema stays writable as well when
    Pawabase keeps its tables there, so the editor does not lock the tables it creates.
    """
    return {source.schema or "public", "public"}


def schema_is_locked(name: str, source: DataSource) -> bool:
    return name not in writable_schemas(source)


# Columns that hold a secret are shown as dots when a person browses the platform's own tables: hashes, tokens, keys, codes.
SENSITIVE = re.compile(r"(password|passwd|secret|token|hash|salt|private|otp|totp|recovery|cipher|signature)", re.IGNORECASE)
MASK = "••••••"


def mask_secrets(row: dict[str, Any]) -> dict[str, Any]:
    return {name: (MASK if value not in (None, "") and SENSITIVE.search(name) else value) for name, value in row.items()}


async def list_schema_names(source: DataSource) -> list[str]:
    """Every schema a person can open, ``public`` first. SQLite and MySQL have the one schema they already use."""
    if source.dialect == "sqlite":
        address = source.client.address
        return [name for name in SCHEMAS if address.file_of(name).exists()]
    hidden = ", ".join(f"'{name}'" for name in _HIDDEN_SCHEMAS)
    rows = await source.fetch(
        "SELECT nspname AS name FROM pg_namespace "
        f"WHERE nspname NOT IN ({hidden}) AND nspname NOT LIKE 'pg_temp_%' AND nspname NOT LIKE 'pg_toast_temp_%' "
        "AND has_schema_privilege(oid, 'USAGE') "  # a schema this connection may not enter (auth, storage, flows...) is not offered: it could not be opened
        "ORDER BY nspname"
    )
    names = [row["name"] for row in rows]
    return sorted(names, key=lambda name: (name != "public", name))


async def list_tables(source: DataSource, schema: str | None = None) -> list[str]:
    if source.dialect == "sqlite":
        rows = await source.fetch(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    elif source.dialect == "postgres":
        rows = await source.fetch(
            "SELECT table_name AS name FROM information_schema.tables "
            f"WHERE table_schema = {_schema_expr(schema)} AND table_type = 'BASE TABLE' ORDER BY table_name"
        )
    else:
        rows = await source.fetch(
            "SELECT table_name AS name FROM information_schema.tables WHERE table_schema = DATABASE() ORDER BY table_name"
        )
    return [row["name"] for row in rows]


async def files_catalog(source: DataSource, opened: dict[str, DataSource]) -> dict[str, Any]:
    """:func:`catalog` for a project on SQLite: *opened* is each schema's file, the project's own first."""
    return {
        "schema": source.schema,
        "schemas": [{"name": name, "locked": schema_is_locked(name, source)} for name in opened],
        "tables": [
            {"name": table, "schema": name, "locked": schema_is_locked(name, source)} for name, file in opened.items() for table in await list_tables(file)
        ],
    }


async def catalog(source: DataSource, reader: DataSource | None = None) -> dict[str, Any]:
    """Schemas and every base table in them that this connection can read. ``schema`` is the one Pawabase manages; the others are locked.

    Anything the connection has no right to (the platform's own auth, storage and flows schemas) is left out, so every table offered can be opened.
    """
    own = source.schema or "public"
    looking = reader or source  # a read-only login that can enter every schema sees more than the one tablo works as
    schemas = await list_schema_names(looking)
    if own not in schemas:
        schemas = sorted([*schemas, own], key=lambda name: (name != "public", name))
    hidden = ", ".join(f"'{name}'" for name in _HIDDEN_SCHEMAS)
    rows = await looking.fetch(
        "SELECT n.nspname AS schema, c.relname AS name "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        f"WHERE c.relkind = 'r' AND n.nspname NOT IN ({hidden}) "
        "AND n.nspname NOT LIKE 'pg_temp_%' AND n.nspname NOT LIKE 'pg_toast_temp_%' "
        "AND has_schema_privilege(n.oid, 'USAGE') AND has_table_privilege(c.oid, 'SELECT') "  # only what can really be opened
        "ORDER BY n.nspname, c.relname"
    )
    return {
        "schema": own,
        "schemas": [{"name": name, "locked": schema_is_locked(name, source)} for name in schemas],
        "tables": [
            {
                "name": row["name"],
                "schema": row["schema"],
                "locked": schema_is_locked(row["schema"], source),
            }
            for row in rows
        ],
    }


async def list_columns(source: DataSource, table: str, schema: str | None = None) -> list[dict[str, Any]]:
    check_identifier(table)
    if source.dialect == "sqlite":
        rows = await source.fetch(f'PRAGMA table_info("{table}")')
        return [
            {
                "name": r["name"],
                "type": r["type"],
                "nullable": not r["notnull"],
                "default": r["dflt_value"],
                "primary_key": bool(r["pk"]),
            }
            for r in rows
        ]
    schema_sql = _schema_expr(schema) if source.dialect == "postgres" else "DATABASE()"
    placeholder = "$1" if source.dialect == "postgres" else "%s"
    rows = await source.fetch(
        "SELECT column_name AS name, data_type AS type, character_maximum_length AS length, "
        "is_nullable AS nullable, column_default AS dflt "
        f"FROM information_schema.columns WHERE table_schema = {schema_sql} AND table_name = {placeholder} ORDER BY ordinal_position",
        [table],
    )
    keys = await _primary_keys(source, table, schema)
    return [
        {
            "name": r["name"],
            "type": _declared_type(r["type"], r.get("length")),
            "nullable": r["nullable"] == "YES",
            "default": r["dflt"],
            "primary_key": r["name"] in keys,
        }
        for r in rows
    ]


def _declared_type(kind: str, length: Any) -> str:
    """``character`` with a length is ``character(26)``: information_schema drops the length that ULID keys are recognised by."""
    if length and str(kind).lower() in ("character", "character varying", "char", "varchar"):
        return f"{kind}({int(length)})"
    return kind


async def _primary_keys(source: DataSource, table: str, schema: str | None = None) -> set[str]:
    placeholder = "$1" if source.dialect == "postgres" else "%s"
    schema_sql = _schema_expr(schema) if source.dialect == "postgres" else "DATABASE()"
    rows = await source.fetch(
        "SELECT kcu.column_name AS name FROM information_schema.table_constraints tc "
        "JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name AND tc.table_name = kcu.table_name "
        f"WHERE tc.constraint_type = 'PRIMARY KEY' AND tc.table_schema = {schema_sql} AND tc.table_name = {placeholder}",
        [table],
    )
    return {row["name"] for row in rows}


async def list_indexes(source: DataSource, table: str, schema: str | None = None) -> list[dict[str, Any]]:
    """Every index on *table*: ``name``, ``unique``, ``columns`` and, where the database says, ``partial``, ``method``, ``size``, ``auto``.

    ``auto`` marks what the database made for a primary key or a UNIQUE constraint: not something to drop as an index.
    """
    check_identifier(table)
    if source.dialect == "sqlite":
        rows = await source.fetch(f'PRAGMA index_list("{table}")')
        sql = {
            r["name"]: r["sql"]
            for r in await source.fetch(
                "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND tbl_name = ?", [table]
            )
        }
        indexes = []
        for row in rows:
            columns = await source.fetch(f'PRAGMA index_xinfo("{row["name"]}")')
            keyed = [c for c in columns if c.get("key")]
            indexes.append(
                {
                    "name": row["name"],
                    "unique": bool(row["unique"]),
                    "columns": [c["name"] for c in keyed if c["name"] is not None],
                    "desc": [c["name"] for c in keyed if c.get("desc") and c["name"] is not None],
                    "partial": bool(row.get("partial")),
                    "method": "btree",
                    "definition": sql.get(row["name"]),
                    "auto": row.get("origin") in ("pk", "u"),
                }
            )
        return indexes
    if source.dialect == "postgres":
        rows = await source.fetch(
            "SELECT i.relname AS name, ix.indisunique AS is_unique, ix.indisprimary AS is_primary, am.amname AS method, "
            "pg_get_expr(ix.indpred, ix.indrelid) AS predicate, pg_relation_size(i.oid) AS size, "
            "pg_get_indexdef(i.oid) AS definition, "
            "ARRAY(SELECT a.attname FROM unnest(ix.indkey) WITH ORDINALITY k(attnum, ord) "
            "JOIN pg_attribute a ON a.attrelid = ix.indrelid AND a.attnum = k.attnum ORDER BY k.ord) AS columns, "
            "EXISTS (SELECT 1 FROM pg_constraint c WHERE c.conindid = i.oid) AS from_constraint "
            "FROM pg_index ix JOIN pg_class i ON i.oid = ix.indexrelid JOIN pg_class t ON t.oid = ix.indrelid "
            "JOIN pg_namespace n ON n.oid = t.relnamespace JOIN pg_am am ON am.oid = i.relam "
            f"WHERE t.relname = $1 AND n.nspname = {_schema_expr(schema)}",
            [table],
        )
        return [
            {
                "name": r["name"],
                "unique": bool(r["is_unique"]),
                "columns": list(r["columns"] or []),
                "desc": [
                    c
                    for c in (r["columns"] or [])
                    if re.search(rf"\b{re.escape(c)}\s+DESC\b", r["definition"] or "")
                ],
                "partial": r["predicate"] is not None,
                "predicate": r["predicate"],
                "method": r["method"],
                "size": int(r["size"] or 0),
                "definition": r["definition"],
                "auto": bool(r["is_primary"] or r["from_constraint"]),
            }
            for r in rows
        ]
    rows = await source.fetch(f"SHOW INDEX FROM `{table}`")
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = grouped.setdefault(
            row["Key_name"],
            {
                "name": row["Key_name"],
                "unique": not row["Non_unique"],
                "columns": [],
                "desc": [],
                "partial": False,
                "method": str(row.get("Index_type") or "BTREE").lower(),
                "auto": row["Key_name"] == "PRIMARY",
            },
        )
        entry["columns"].append(row["Column_name"])
        if row.get("Collation") == "D":
            entry["desc"].append(row["Column_name"])
    return list(grouped.values())


async def list_foreign_keys(source: DataSource, table: str, schema: str | None = None) -> list[dict[str, Any]]:
    check_identifier(table)
    if source.dialect == "sqlite":
        rows = await source.fetch(f'PRAGMA foreign_key_list("{table}")')
        return [
            {"column": r["from"], "references_table": r["table"], "references_column": r["to"]}
            for r in rows
        ]
    placeholder = "$1" if source.dialect == "postgres" else "%s"
    rows = await source.fetch(
        "SELECT kcu.column_name AS col, ccu.table_name AS ref_table, ccu.column_name AS ref_col "
        "FROM information_schema.table_constraints tc "
        "JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name "
        "JOIN information_schema.constraint_column_usage ccu ON ccu.constraint_name = tc.constraint_name "
        f"WHERE tc.constraint_type = 'FOREIGN KEY' AND tc.table_schema = {_schema_expr(schema) if source.dialect == 'postgres' else 'DATABASE()'} AND tc.table_name = {placeholder}",
        [table],
    )
    return [
        {"column": r["col"], "references_table": r["ref_table"], "references_column": r["ref_col"]}
        for r in rows
    ]


async def describe_table(source: DataSource, table: str, schema: str | None = None) -> dict[str, Any]:
    return {
        "name": table,
        "schema": schema,
        "columns": await list_columns(source, table, schema),
        "indexes": await list_indexes(source, table, schema),
        "foreign_keys": await list_foreign_keys(source, table, schema),
    }


#: Statements that only describe (``EXPLAIN``, ``SHOW``), which sqlglot keeps as an opaque command. They take the read path, where
#: the database itself refuses a write (``EXPLAIN ANALYZE DELETE`` included), so the keyword is enough to route them.
DESCRIBING_COMMANDS = {"EXPLAIN", "SHOW"}


def parse_one_statement(sql: str, dialect: str | None = None) -> exp.Expression | None:
    """The single statement *sql* holds, or ``None`` when it does not parse or holds more than one.

    MySQL's driver placeholder ``%s`` is not SQL sqlglot reads; for classifying, it stands for a ``?`` (the text run is unchanged).
    """
    text = sql.replace("%s", "?") if dialect == "mysql" else sql
    try:
        statements = [node for node in sqlglot.parse(text, read=dialect) if node is not None]
    except sqlglot.errors.SqlglotError:
        return None
    return statements[0] if len(statements) == 1 else None


def describes(node: exp.Expression) -> bool:
    """``EXPLAIN …``, ``SHOW …``, ``DESCRIBE t`` or a ``PRAGMA``: statements that report rather than change (enforced at execution)."""
    if isinstance(node, (exp.Describe, exp.Pragma, exp.Show)):
        return True
    return isinstance(node, exp.Command) and str(node.this).upper() in DESCRIBING_COMMANDS


def removes_data(sql: str, dialect: str | None = None) -> bool:
    """``DELETE``, ``DROP`` or ``TRUNCATE``: a write that only takes data away (allowed past a database-size limit)."""
    node = parse_one_statement(sql, dialect)
    return isinstance(node, (exp.Delete, exp.Drop, exp.TruncateTable))


def is_read_only(sql: str, dialect: str | None = None) -> bool:
    """Classify a single query AST; execution still requires database enforcement."""
    node = parse_one_statement(sql, dialect)
    if node is None:
        return False
    if describes(node):
        return True
    if not isinstance(node, exp.Query):
        return False
    return not any(
        isinstance(item, (exp.DML, exp.DDL, exp.Into, exp.Lock, exp.Command))
        for item in node.walk()
    )
