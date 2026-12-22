"""Full-text search over a Resource's text fields.

Search is a behaviour of the ``list`` operation: the operation's settings name
the searchable fields, and callers pass ``?q=`` on the generated list route.
The match is pushed into SQL next to the filters and the policy pushdown, so
permissions, pagination and totals stay exactly as correct as they are for a
plain list — there is no separate index to drift out of sync or to bypass
policies.

PostgreSQL gets real full-text search: the fields are concatenated into one
``to_tsvector`` document and matched with ``websearch_to_tsquery`` (phrases,
``AND``/``OR``, negation), ranked by ``ts_rank`` when the caller does not sort
explicitly. SQLite and MySQL get case-insensitive substring matching: every
term (whitespace-separated, double quotes keep a phrase together) must appear
in at least one of the searchable fields. Everything is parameterised; LIKE
wildcards in the caller's query are escaped with ``!``, which needs no
dialect-specific string literal handling.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from pypika_tortoise.terms import (
    Criterion,
    CustomFunction,
    Function,
    LiteralValue,
    ValueWrapper,
)

from tablo.engine.sql import SqlError

if TYPE_CHECKING:
    from pypika_tortoise import Table
    from pypika_tortoise.terms import Term

    from tablo.engine.store import ResourceSpec

MAX_QUERY_LENGTH = 200
MAX_TERMS = 10
MAX_FIELDS = 10
TEXT_TYPES = {"string", "text"}

_TO_TSVECTOR = CustomFunction("to_tsvector", ["config", "document"])
_TO_TSQUERY = CustomFunction("websearch_to_tsquery", ["config", "query"])
_TS_RANK = CustomFunction("ts_rank", ["vector", "query"])
_TERMS = re.compile(r'"([^"]*)"|(\S+)')


class _Match(Criterion):
    """``left @@ right`` — a tsvector document matching a tsquery."""

    def __init__(self, left: Any, right: Any) -> None:
        super().__init__()
        self.left = left
        self.right = right

    def get_sql(self, ctx: Any) -> str:
        return f"{self.left.get_sql(ctx)} @@ {self.right.get_sql(ctx)}"


class _Contains(Criterion):
    """``LOWER(column) LIKE pattern ESCAPE '!'`` — a literal, case-insensitive substring."""

    def __init__(self, column: Any, pattern: str) -> None:
        super().__init__()
        self.column = column
        self.pattern = ValueWrapper(pattern)

    def get_sql(self, ctx: Any) -> str:
        return f"LOWER({self.column.get_sql(ctx)}) LIKE {self.pattern.get_sql(ctx)} ESCAPE '!'"


def check_fields(spec: ResourceSpec, fields: Sequence[str]) -> list[str]:
    """The searchable field names, or a :class:`SqlError` saying why not."""
    if not fields:
        raise SqlError("search needs at least one field")
    if len(fields) > MAX_FIELDS:
        raise SqlError(f"search covers at most {MAX_FIELDS} fields")
    for name in fields:
        field = spec.field_map.get(name)
        if field is None:
            raise SqlError(f"cannot search unknown field {name!r}")
        if field.get("type") not in TEXT_TYPES:
            raise SqlError(f"cannot search non-text field {name!r}")
    return list(fields)


def terms_of(query: str) -> list[str]:
    """``one "two three" four`` into ``["one", "two three", "four"]``."""
    if len(query) > MAX_QUERY_LENGTH:
        raise SqlError(f"search queries are at most {MAX_QUERY_LENGTH} characters")
    terms = [phrase or word for phrase, word in _TERMS.findall(query)]
    terms = [term for term in terms if term.strip()]
    if len(terms) > MAX_TERMS:
        raise SqlError(f"search queries have at most {MAX_TERMS} terms")
    return terms


def _postgres(table: Table, query: str, fields: Sequence[str]) -> tuple[Criterion, Term]:
    document: list[Any] = []
    for index, name in enumerate(fields):
        if index:
            # Written into the SQL: as a parameter, Postgres can't tell what type concat's argument is.
            document.append(LiteralValue("' '"))
        document.append(table.field(name))
    vector = _TO_TSVECTOR("simple", Function("concat", *document))
    tsquery = _TO_TSQUERY("simple", query)
    return _Match(vector, tsquery), _TS_RANK(vector, tsquery)


def _substring(table: Table, query: str, fields: Sequence[str]) -> Criterion | None:
    criterion: Criterion | None = None
    for term in terms_of(query):
        pattern = "%" + term.lower().replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
        clause = Criterion.any(_Contains(table.field(name), pattern) for name in fields)
        criterion = clause if criterion is None else criterion & clause
    return criterion


def search_query(
    spec: ResourceSpec, table: Table, dialect: str, query: str, fields: Sequence[str]
) -> tuple[Criterion | None, Term | None]:
    """The criterion for ``?q=`` and, on PostgreSQL, a relevance term to order by.

    Returns ``(None, None)`` for a blank query, which searches nothing.
    """
    if not query.strip():
        return None, None
    check_fields(spec, fields)
    if dialect == "postgres":
        terms_of(query)  # the same length and term limits apply to websearch input
        return _postgres(table, query, fields)
    return _substring(table, query, fields), None


def raw_search(
    dialect: str,
    columns: Sequence[str],
    query: str,
    param: Any,
    start: int = 1,
) -> tuple[str, list[Any], str, list[Any]]:
    """The same match as :func:`search_query`, for hand-built SQL.

    Args:
        columns: The searchable columns, already quoted for the dialect.
        param: Placeholder factory — ``param(n)`` is ``$n``, ``%s`` or ``?``.
        start: The first placeholder number to use.

    Returns:
        ``(condition, condition_args, order_by, order_args)``: the WHERE
        condition (no ``WHERE`` keyword) and its arguments, then an
        `` ORDER BY …`` clause and its arguments (both empty except for
        PostgreSQL relevance, which the caller drops when sorting
        explicitly). The arguments are separate so a COUNT query, which
        has no ORDER BY, never binds the ordering's parameters.
    """
    if dialect == "postgres":
        document: list[str] = []
        for index, column in enumerate(columns):
            if index:
                document.append("' '")
            document.append(column)
        vector = f"to_tsvector('simple', concat({', '.join(document)}))"
        tsquery = f"websearch_to_tsquery('simple', {param(start)})"
        condition = f"{vector} @@ {tsquery}"
        order = (
            f" ORDER BY ts_rank({vector}, websearch_to_tsquery('simple', {param(start + 1)})) DESC"
        )
        return condition, [query], order, [query]
    clauses: list[str] = []
    args: list[Any] = []
    for term in terms_of(query):
        pattern = "%" + term.lower().replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
        parts = []
        for column in columns:
            parts.append(f"LOWER({column}) LIKE {param(start + len(args))} ESCAPE '!'")
            args.append(pattern)
        clauses.append("(" + " OR ".join(parts) + ")")
    return " AND ".join(clauses), args, "", []
