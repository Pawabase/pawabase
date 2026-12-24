"""Values on their way into SQLite, which has no type for a moment, a UUID or a boolean of its own."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterable
from decimal import Decimal
from typing import Any


def moment(value: dt.datetime) -> str:
    """A moment as text that sorts by time: always UTC, always the same shape."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.UTC)
    return value.astimezone(dt.UTC).isoformat()


def bind(value: Any) -> Any:
    if isinstance(value, dt.datetime):
        return moment(value)
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, (uuid.UUID, Decimal)):
        return str(value)
    return value


def bind_all(values: Iterable[Any] | None) -> list[Any]:
    return [bind(value) for value in values or ()]


def parse_moment(value: Any) -> dt.datetime | None:
    """A stored moment back as a datetime in UTC."""
    if value is None or isinstance(value, dt.datetime):
        return value
    found = dt.datetime.fromisoformat(str(value))
    return found if found.tzinfo else found.replace(tzinfo=dt.UTC)
