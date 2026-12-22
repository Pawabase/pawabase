"""ULIDs for new rows whose key the writer did not supply."""

from __future__ import annotations

import os
import threading
import time

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_lock = threading.Lock()
_last_ms = -1
_last_random = 0


def new_ulid() -> str:
    global _last_ms, _last_random
    now = int(time.time() * 1000)
    with _lock:
        if now == _last_ms:
            _last_random = (_last_random + 1) & ((1 << 80) - 1)
        else:
            _last_ms = now
            _last_random = int.from_bytes(os.urandom(10), "big")
        value = (now << 80) | _last_random
    out = []
    for _ in range(26):
        out.append(ALPHABET[value & 31])
        value >>= 5
    return "".join(reversed(out))
