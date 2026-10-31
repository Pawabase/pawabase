"""Nearest-neighbour search over a Resource's ``vector`` fields (PostgreSQL with pgvector).

A search names a ``vector`` field, a query vector and a metric, and asks for the records whose vector is closest. The distance is computed
in SQL next to the filters and the policy pushdown, so permissions, filters and pagination behave exactly as they do for a plain list,
and an ``hnsw`` or ``ivfflat`` index declared on the field serves it. The caller's vector is a bound parameter, never SQL text.

Distances are smaller for closer records: ``cosine`` (1 minus cosine similarity, 0 to 2), ``l2`` (Euclidean) and ``ip`` (the negated inner
product, so that ordering ascending still puts the best match first).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from pypika_tortoise.terms import Function, ValueWrapper

from pawabase_server.data.sql import SqlError, vector_text

if TYPE_CHECKING:
    from pawabase_server.data.store import ResourceSpec

#: Metric name to pgvector's distance operator.
METRICS = {"cosine": "<=>", "l2": "<->", "ip": "<#>"}
MAX_RESULTS = 200
DISTANCE = "distance"


class _Distance(Function):
    """``column <=> CAST($1 AS vector)``."""

    def __init__(self, column: Any, vector: str, operator: str, alias: str | None = None) -> None:
        super().__init__("distance", column, ValueWrapper(vector), alias=alias)
        self.operator = operator

    def get_function_sql(self, ctx: Any) -> str:
        column, vector = self.args
        return f"{column.get_sql(ctx)} {self.operator} CAST({vector.get_sql(ctx)} AS vector)"


def vector_fields(spec: ResourceSpec) -> list[str]:
    return [name for name, field in spec.field_map.items() if field.get("type") == "vector"]


def check_field(spec: ResourceSpec, name: str | None) -> dict[str, Any]:
    """The vector field to search: the one named, or the only one the resource has."""
    fields = vector_fields(spec)
    if name is None:
        if len(fields) == 1:
            name = fields[0]
        elif not fields:
            raise SqlError(f"{spec.name} has no vector field")
        else:
            raise SqlError(f"{spec.name} has several vector fields ({', '.join(fields)}); name one")
    field = spec.field_map.get(name)
    if field is None or field.get("type") != "vector":
        raise SqlError(f"{name!r} is not a vector field of {spec.name}")
    return field


def check_metric(metric: str | None) -> str:
    metric = metric or "cosine"
    if metric not in METRICS:
        raise SqlError("metric must be cosine, l2 or ip")
    return metric


def nearest(
    spec: ResourceSpec,
    table: Any,
    dialect: str,
    field: str | None,
    vector: Sequence[float],
    metric: str | None = None,
) -> tuple[str, _Distance]:
    """The field searched and a distance term to select, filter and order by."""
    if dialect != "postgres":
        raise SqlError("vector search needs PostgreSQL with the pgvector extension")
    column = check_field(spec, field)
    try:
        text = vector_text(list(vector), column.get("dimensions"))
    except (ValueError, TypeError) as exc:
        raise SqlError(f"invalid query vector: {exc}") from exc
    chosen = check_metric(metric)
    return column["name"], _Distance(
        table.field(column["name"]), text, METRICS[chosen], alias=DISTANCE
    )
