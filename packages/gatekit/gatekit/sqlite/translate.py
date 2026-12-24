"""The few spellings the services write for Postgres that SQLite says differently.

Statements the services share between the two engines keep to SQL both understand, with ``$1`` placeholders. What is left is mechanical:

* ``$1`` is ``?1``;
* a cast (``$1::jsonb``) is dropped: SQLite columns take what they are given;
* ``FOR UPDATE … SKIP LOCKED`` is dropped: a write transaction already holds the whole file;
* a file's own schema (``public.orders`` while ``public.db`` is open) is ``main``, SQLite's name for the file itself.

Text in quotes and comments is never touched.
"""

from __future__ import annotations

import re
from functools import lru_cache

_TOKEN = re.compile(
    r"""
    (?P<text>'(?:[^']|'')*')
  | (?P<comment>--[^\n]*|/\*.*?\*/)
  | (?P<name>"(?:[^"]|"")*")(?P<dot>\s*\.)?
  | \$(?P<param>\d+)
  | (?P<cast>::\s*[A-Za-z_][A-Za-z0-9_]*(?:\s*\(\s*\d+\s*\))?(?:\[\])?)
  | (?P<lock>\bFOR\s+UPDATE(?:\s+OF\s+\w+)?(?:\s+(?:SKIP\s+LOCKED|NOWAIT))?)
  | (?P<own>(?<![\w.])[A-Za-z_]\w*(?=\s*\.))
    """,
    re.VERBOSE | re.IGNORECASE | re.DOTALL,
)


@lru_cache(maxsize=2048)
def translate(sql: str, own: str = "") -> str:
    """*sql* as SQLite reads it, on a connection whose main file is the schema *own*."""

    def swap(found: re.Match[str]) -> str:
        kind = found.lastgroup
        if found["param"] is not None:
            return f"?{found['param']}"
        if kind in ("cast", "lock"):
            return ""
        if found["name"] is not None:
            if found["dot"] and own and found["name"][1:-1] == own:
                return "main" + found["dot"]
            return found[0]
        if kind == "own" and own and found["own"].lower() == own:
            return "main"
        return found[0]

    return _TOKEN.sub(swap, sql)
