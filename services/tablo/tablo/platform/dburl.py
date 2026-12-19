"""Postgres addresses: each environment's own schema, pool limits, and per-environment overrides."""

from __future__ import annotations

import hashlib
import os
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def data_schema_name(env: str) -> str:
    """The Postgres schema an environment's resource tables live in."""
    return f"pb_{hashlib.sha256(env.encode()).hexdigest()[:12]}"


def with_schema(url: str, env: str) -> str:
    """*url* with ``{env}`` filled in and the environment's own schema, unless it names one."""
    url = url.replace("{env}", env)
    if "schema=" in url:
        return url
    return url + ("&" if "?" in url else "?") + f"schema={data_schema_name(env)}"


def override(env: str, key: str) -> str | None:
    """``<ENVIRONMENT>_<KEY>`` from the process environment (``my-env`` reads ``MY_ENV_DATA_URL``), or ``None``."""
    return os.environ.get(f"{re.sub(r'[^A-Za-z0-9]', '_', env).upper()}_{key}") or None


def pooled(url: str, *, maximum: int, idle_seconds: float) -> str:
    """*url* with pool limits added, unless it sets them. No connection is held open to a quiet environment."""
    wanted = {"minsize": 0, "maxsize": maximum, "max_inactive_connection_lifetime": idle_seconds}
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    present = {key for key, _ in query}
    added = [(key, str(value)) for key, value in wanted.items() if key not in present]
    return urlunsplit(parts._replace(query=urlencode([*query, *added])))
