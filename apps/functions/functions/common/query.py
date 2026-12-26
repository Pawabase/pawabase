"""What the query string of a list or a timeline asks for."""

from __future__ import annotations

from sillo import HttpContext

from functions.common.clock import hours_ago

#: The bars of a timeline.
BARS = 48
MAX_HOURS = 24 * 30


def number(ctx: HttpContext, name: str) -> int | None:
    said = str(ctx.query_params.get(name) or "")
    return int(said) if said.isdigit() else None


def limit_of(ctx: HttpContext, usual: int = 100, most: int = 500) -> int:
    said = number(ctx, "limit")
    return min(most, max(1, usual if said is None else said))


def span_of(ctx: HttpContext) -> tuple[str, int]:
    """From when, and the seconds of one bar: ``?hours=`` of the past, a day unless told."""
    hours = min(MAX_HOURS, max(1, number(ctx, "hours") or 24))
    return hours_ago(hours), hours * 3600 // BARS
