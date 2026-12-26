"""What the service and the runner (runner/src/index.js) say to each other."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from typing import Any

import httpx

#: Headers about one hop, or worked out again on the way.
HOP_HEADERS = {
    "connection", "keep-alive", "transfer-encoding", "content-length", "upgrade", "te", "trailer", "proxy-authenticate",
    "proxy-authorization", "date",
}  # fmt: skip
LOGS_HEADER, FAILED_HEADER = "x-pawabase-logs", "x-pawabase-failed"


@dataclass
class Answer:
    status: int
    headers: list[tuple[str, str]]
    body: bytes
    #: ``[[level, text], …]``
    logs: list[list[str]]
    failed: bool
    ms: float


def refused(status: int, code: str, message: str, ms: float = 0.0) -> Answer:
    """The answer to a call the runner could not finish."""
    body = json.dumps({"error": code, "message": message}).encode()
    return Answer(status, [("content-type", "application/json")], body, [["error", message]], True, ms)


def pack(head: dict[str, Any], body: bytes) -> bytes:
    """A call as the runner reads it: two lengths, the head, the code, the body.

    The code goes as it is: as JSON, a large one would take the sandbox twice as long to read.
    """
    code = head["code"].encode()
    rest = json.dumps({key: value for key, value in head.items() if key != "code"}, default=str).encode()
    return b"".join((len(rest).to_bytes(4, "big"), len(code).to_bytes(4, "big"), rest, code, body))


def unpack(reply: httpx.Response, ms: float) -> Answer | None:
    """The runner's reply, or ``None`` when the sandbox was ended before the runner could answer."""
    if LOGS_HEADER not in reply.headers:
        return None
    logs = json.loads(base64.b64decode(reply.headers[LOGS_HEADER]))
    dropped = HOP_HEADERS | {LOGS_HEADER, FAILED_HEADER}
    headers = [(name, value) for name, value in reply.headers.multi_items() if name not in dropped]
    return Answer(reply.status_code, headers, reply.content, logs, FAILED_HEADER in reply.headers, ms)
