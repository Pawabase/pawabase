"""Turning a source's ids into Pawabase ids, without keeping a table of which became which.

Pawabase users and most rows are keyed by ULIDs. A source keys people by UUID (Supabase) or by any short string
(Appwrite), and rows by integers too. Each old id becomes a ULID by a pure function of the environment, what it names (a
table, or ``users``) and the old id. So:

* a column that pointed at a user or a row is rewritten by calling the same function, in any order, in one pass;
* running a copy again writes the same keys, so rows already copied are recognised and left alone;
* the same Supabase project imported into two environments gives each its own keys (user ids are unique installation-wide).

An integer id keeps its order: it becomes the ULID's time part, so ``ORDER BY id`` still lists rows in the order they were
made. Other ids take the time part from a hash too, kept below the year 6000 so a reader of the time sees nothing odd.
"""

from __future__ import annotations

import hashlib
from typing import Any

from nesto.platform.ids import _MAX_RANDOM, _encode

_TIME_BITS = 48
_RANDOM_BITS = 80
#: The largest time part a hashed id gets (about the year 6400): far from ULID's own limit.
_HASHED_TIME_LIMIT = 1 << 47


def _digest(*parts: str) -> bytes:
    return hashlib.sha256("\x1f".join(parts).encode()).digest()


def mapped_id(env: str, namespace: str, old: Any) -> str:
    """The Pawabase id for *old*, an id in *namespace* (``users``, or a source table) of the source being moved into *env*."""
    text = str(old)
    digest = _digest(env, namespace, text)
    random_part = int.from_bytes(digest[:10], "big")
    if isinstance(old, int) and not isinstance(old, bool) and 0 <= old < (1 << _TIME_BITS):
        time_part = old
    elif text.isdigit() and len(text) < 15:
        time_part = int(text)
    else:
        time_part = int.from_bytes(digest[10:16], "big") % _HASHED_TIME_LIMIT
    return _encode(time_part, 10) + _encode(random_part & _MAX_RANDOM, 16)


def user_id(env: str, old: Any) -> str:
    return mapped_id(env, "users", old)


def org_id(env: str, old: Any) -> str:
    return mapped_id(env, "organizations", old)
