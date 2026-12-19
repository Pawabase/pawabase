"""Reading a developer database's structure, for Studio and for migrations."""

from __future__ import annotations

import logging
import re
from typing import Any

from sqlglot import exp, parse
from sqlglot.errors import SqlglotError

from tablo.engine.source import DataSource
from tablo.engine.sql import check_identifier

# sqlglot logs a warning each time it keeps a statement it cannot model (``EXPLAIN``, ``SHOW``) as a command; that is expected here.
logging.getLogger("sqlglot").setLevel(logging.ERROR)


async def list_tables(source: DataSource) -> list[str]:
    if source.dialect == "sqlite":
        rows = await source.fetch(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    elif source.dialect == "postgres":
        rows = await source.fetch(
            "SELECT table_name AS name FROM information_schema.tables WHERE table_schema = current_schema() AND table_type = 'BASE TABLE' ORDER BY table_name"
        )
    else:
        rows = await source.fetch(
            "SELECT table_name AS name FROM information_schema.tables WHERE table_schema = DATABASE() ORDER BY table_name"
        )
    return [row["name"] for row in rows]


async def list_columns(source: DataSource, table: str) -> list[dict[str, Any]]:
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
    schema = "current_schema()" if source.dialect == "postgres" else "DATABASE()"
    placeholder = "$1" if source.dialect == "postgres" else "%s"
    rows = await source.fetch(
        "SELECT column_name AS name, data_type AS type, character_maximum_length AS length, "
        "is_nullable AS nullable, column_default AS dflt "
        f"FROM information_schema.columns WHERE table_schema = {schema} AND table_name = {placeholder} ORDER BY ordinal_position",
        [table],
    )
    keys = await _primary_keys(source, table)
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


async def _primary_keys(source: DataSource, table: str) -> set[str]:
    placeholder = "$1" if source.dialect == "postgres" else "%s"
    schema = "current_schema()" if source.dialect == "postgres" else "DATABASE()"
    rows = await source.fetch(
        "SELECT kcu.column_name AS name FROM information_schema.table_constraints tc "
        "JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name AND tc.table_name = kcu.table_name "
        f"WHERE tc.constraint_type = 'PRIMARY KEY' AND tc.table_schema = {schema} AND tc.table_name = {placeholder}",
        [table],
    )
    return {row["name"] for row in rows}


async def list_indexes(source: DataSource, table: str) -> list[dict[str, Any]]:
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
            "WHERE t.relname = $1 AND n.nspname = current_schema()",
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


async def list_foreign_keys(source: DataSource, table: str) -> list[dict[str, Any]]:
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
        f"WHERE tc.constraint_type = 'FOREIGN KEY' AND tc.table_name = {placeholder}",
        [table],
    )
    return [
        {"column": r["col"], "references_table": r["ref_table"], "references_column": r["ref_col"]}
        for r in rows
    ]


async def describe_table(source: DataSource, table: str) -> dict[str, Any]:
    return {
        "name": table,
        "columns": await list_columns(source, table),
        "indexes": await list_indexes(source, table),
        "foreign_keys": await list_foreign_keys(source, table),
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
        statements = [node for node in parse(text, read=dialect) if node is not None]
    except SqlglotError:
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
