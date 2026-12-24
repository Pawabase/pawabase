"""The database a service's own tables live in, on either engine: Postgres (the default) or SQLite files."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sillo.record import DatabaseConfig

from gatekit.sqlite import client  # noqa: F401 - makes Tortoise open ``sqlite:`` addresses with Pawabase's client
from gatekit.sqlite.address import Address, is_sqlite

POSTGRES, SQLITE = "postgres", "sqlite"


def database(url: str, *, generate_schemas: bool, schema: str, shares: Iterable[str] = ()) -> DatabaseConfig:
    """How to connect to *url* as the owner of *schema*.

    On Postgres the login's ``search_path`` already says which schemas are the service's. On SQLite *schema* is the file it opens and *shares*
    the files it attaches because some of its models live there.
    """
    if is_sqlite(url):
        url = Address.parse(url, schema=schema).url()
        if attached := ",".join(shares):
            url += f"&attach={attached}"
    return DatabaseConfig(url=url, generate_schemas=generate_schemas)


def engine_of(connection: Any) -> str:
    """``postgres`` or ``sqlite`` for a Tortoise connection."""
    return SQLITE if connection.capabilities.dialect == "sqlite" else POSTGRES


def epoch(connection: Any, column: str) -> str:
    """SQL for *column*, a moment, as whole seconds since 1970."""
    return f"CAST(strftime('%s', {column}) AS INTEGER)" if engine_of(connection) == SQLITE else f"extract(epoch FROM {column})"
