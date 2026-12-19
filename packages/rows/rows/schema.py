"""Where an environment's resource tables live."""

from __future__ import annotations

import hashlib
import re

IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


def data_schema_name(env: str) -> str:
    """The Postgres schema an environment's resource tables live in."""
    return f"pb_{hashlib.sha256(env.encode()).hexdigest()[:12]}"


def ident(name: str) -> str:
    if not isinstance(name, str) or not IDENTIFIER.match(name):
        raise ValueError(f"invalid identifier {name!r}")
    return name


def quote(name: str) -> str:
    return '"' + ident(name) + '"'
