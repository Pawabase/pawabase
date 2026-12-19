"""The wire between Pawabase and a database connector: one WebSocket carrying many byte streams.

Binary messages are frames: one byte of type, four bytes of stream id (big-endian), then the payload.

======= ===== =========================================================================================
type    value meaning
======= ===== =========================================================================================
OPEN    1     Pawabase opened stream ``id`` (a new Postgres connection); the connector answers as a Postgres server
DATA    2     bytes of stream ``id``, either way
CLOSE   3     stream ``id`` ended, either way
======= ===== =========================================================================================

Text messages are JSON control messages. Pawabase sends ``hello`` first (protocol version, the connector's id, and the secret the
connector must ask every Postgres client for); the connector answers ``ready`` once it has reached its database (its version and what
it found) or ``error``. Either side may send ``ping``; the other answers ``pong``. The connector speaks the same frames (see the Go
implementation in the ``pawabase-connector`` repository).
"""

from __future__ import annotations

import struct

PROTOCOL = 1
OPEN, DATA, CLOSE = 1, 2, 3
HEADER = struct.Struct(">BI")
#: The most bytes of one stream sent in one frame.
CHUNK = 32 * 1024


class FrameError(ValueError):
    """A binary message that is not a frame."""


def frame(kind: int, stream: int, payload: bytes = b"") -> bytes:
    return HEADER.pack(kind, stream) + payload


def unframe(message: bytes) -> tuple[int, int, bytes]:
    if len(message) < HEADER.size:
        raise FrameError("a frame is at least 5 bytes")
    kind, stream = HEADER.unpack_from(message)
    if kind not in (OPEN, DATA, CLOSE):
        raise FrameError(f"unknown frame type {kind}")
    return kind, stream, message[HEADER.size :]
