"""ULIDs: sortable, URL-safe record ids, and the clock every module reads.

A ULID is 26 characters of Crockford base32: a 48-bit millisecond timestamp followed by 80 random bits. It does not reveal how many
records exist, and it sorts by creation time, so ``ORDER BY id`` means "oldest first". Ids made in the same millisecond still increase.
"""

from __future__ import annotations

import os
import re
import threading
import time
from datetime import UTC, datetime

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
ULID_PATTERN = r"^[0-7][0-9A-HJKMNP-TV-Za-hjkmnp-tv-z]{25}$"
_ULID = re.compile(ULID_PATTERN)
_MAX_RANDOM = (1 << 80) - 1

_lock = threading.Lock()
_last_ms = -1
_last_random = 0


def _encode(value: int, length: int) -> str:
    out = []
    for _ in range(length):
        out.append(ALPHABET[value & 31])
        value >>= 5
    return "".join(reversed(out))


def new_ulid() -> str:
    """A new ULID, strictly increasing within the process."""
    global _last_ms, _last_random
    with _lock:
        ms = int(time.time() * 1000)
        if ms > _last_ms:
            _last_ms, _last_random = ms, int.from_bytes(os.urandom(10), "big")
        else:
            _last_random += 1
            if _last_random > _MAX_RANDOM:
                _last_ms, _last_random = _last_ms + 1, 0
        return _encode(_last_ms, 10) + _encode(_last_random, 16)


def is_ulid(value: object) -> bool:
    return isinstance(value, str) and _ULID.match(value) is not None


def utcnow() -> datetime:
    return datetime.now(UTC)


def iso(value: object) -> object:
    """A datetime as ISO 8601; anything else unchanged."""
    return value.isoformat() if hasattr(value, "isoformat") else value
