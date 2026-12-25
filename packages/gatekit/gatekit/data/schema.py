"""Where the instance's resource tables live."""

from __future__ import annotations

import re

#: Resource tables live in this schema; each service's own tables are in a schema of that service.
DATA_SCHEMA = "public"
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


def data_schema_name() -> str:
    """The Postgres schema the instance's resource tables live in (tablo creates it)."""
    return DATA_SCHEMA


def ident(name: str) -> str:
    if not isinstance(name, str) or not IDENTIFIER.match(name):
        raise ValueError(f"invalid identifier {name!r}")
    return name


def quote(name: str) -> str:
    return '"' + ident(name) + '"'
