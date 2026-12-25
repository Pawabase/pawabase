"""SQL console boundaries: parsed statements plus database-enforced reads.

A statement is parsed (sqlglot) and must be exactly one query or data change (tables are created and altered in Tables, never here); a read runs in a transaction the database
itself holds read-only. Which environment the SQL can reach is not decided here but by the connection it runs on — see
:mod:`tablo.engine.isolation`.
"""

import asyncio
import re

from gatekit import PawabaseError
from gatekit.lazy import lazy

from tablo.engine.inspect import describes, is_read_only, parse_one_statement
from tablo.engine.source import timed

exp = lazy("sqlglot.expressions")

#: The explained statement creates or alters something, or selects INTO a new table.
EXPLAINED_SCHEMA_CHANGE = re.compile(r"\b(create|alter)\b|\bselect\b[\s\S]*?\binto\b", re.I)

def creates_or_alters(node: exp.Expression | None) -> bool:
    """``CREATE …``, ``ALTER …`` or ``SELECT … INTO`` (which makes a table): structure the console leaves to Tables."""
    if isinstance(node, (exp.Create, exp.Alter)):
        return True
    if isinstance(node, exp.Command) and str(node.this).upper() == "EXPLAIN":
        # EXPLAIN ANALYZE runs what it explains: read what follows for the same verbs.
        return bool(EXPLAINED_SCHEMA_CHANGE.search(str(node.expression or "")))
    return isinstance(node, exp.Select) and node.args.get("into") is not None


def validate_statement(sql: str, dialect: str) -> None:
    node = parse_one_statement(sql, dialect)
    if creates_or_alters(node):
        # Tables are made and changed in Tables, so the API, policies, history and versions always know about them.
        raise PawabaseError(
            "The SQL editor can't create or change tables. Create tables and change their columns in Tables.",
            status=403,
            code="schema_change_not_allowed",
        )
    allowed = (exp.Query, exp.Insert, exp.Update, exp.Delete, exp.Drop)
    if node is None or not (isinstance(node, allowed) or describes(node)):
        raise PawabaseError(
            "Run one query, data change, or EXPLAIN/SHOW/DESCRIBE/PRAGMA; connection and transaction commands are not allowed.",
            status=400,
            code="unsupported_sql",
        )


async def fetch_read_only(source, sql, params=None):
    """Run a read the database itself holds read-only: one ``READ ONLY`` transaction on one connection, or a connection that cannot write."""
    if not is_read_only(sql, source.dialect):
        raise PawabaseError("Only a single read query is allowed.", status=400, code="write_refused")
    if source.dialect == "sqlite":
        return await source.fetch(sql, params)
    async with source.transaction() as transaction:
        await transaction.execute_query("SET TRANSACTION READ ONLY")
        return await timed(transaction, "execute_query_dict", sql, params)


async def run_within(source, work, seconds: float):
    """Wait for *work* at most *seconds*, and stop the statement when the time is up."""
    try:
        return await asyncio.wait_for(work, timeout=seconds)
    except TimeoutError:
        source.interrupt()
        raise
