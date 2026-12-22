"""Postgres addresses: the one data schema, and pool limits."""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

#: The project's own tables live in ``public``; the platform keeps its tables in ``meta`` and one schema per service.
DATA_SCHEMA = "public"


def data_schema_name() -> str:
    """The Postgres schema the instance's resource tables live in."""
    return DATA_SCHEMA


def with_schema(url: str) -> str:
    """*url* with the data schema, unless it names one."""
    if "schema=" in url:
        return url
    return url + ("&" if "?" in url else "?") + f"schema={DATA_SCHEMA}"


def pooled(url: str, *, maximum: int, idle_seconds: float) -> str:
    """*url* with pool limits added, unless it sets them. No connection is held open while the database is quiet."""
    wanted = {"minsize": 0, "maxsize": maximum, "max_inactive_connection_lifetime": idle_seconds}
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    present = {key for key, _ in query}
    added = [(key, str(value)) for key, value in wanted.items() if key not in present]
    return urlunsplit(parts._replace(query=urlencode([*query, *added])))
