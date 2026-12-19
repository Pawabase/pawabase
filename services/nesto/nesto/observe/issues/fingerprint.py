"""What makes two failures the same problem.

Two failures are one issue when they are the same kind of error, in the same place, with the same message once the parts that change
from one occurrence to the next are taken out: ids, numbers, quoted values, addresses, emails, timestamps. "Order 81723 not found" and
"Order 99120 not found" from ``GET /orders/{id}`` are one issue; the same message from another route is another.

The place depends on the service: a request's route (its template, never the raw path), a flow and the step that broke, a job and its
target, a webhook's event and endpoint. Mail has no place beyond the error itself (recipients differ every time).
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

#: Patterns replaced before comparing, most specific first (a UUID would otherwise lose its digits to the number rule).
_VOLATILE: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<uuid>"),
    (re.compile(r"\b[0-9A-HJKMNP-TV-Z]{26}\b"), "<id>"),  # ULID
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?\b"), "<time>"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "<email>"),
    (re.compile(r"\bhttps?://\S+", re.I), "<url>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b"), "<ip>"),
    (re.compile(r"\b0x[0-9a-f]+\b|\b[0-9a-f]{12,}\b", re.I), "<hex>"),
    (re.compile(r"'[^'\n]{0,200}'"), "'<value>'"),
    (re.compile(r'"[^"\n]{0,200}"'), '"<value>"'),
    (re.compile(r"\b\d+(\.\d+)?\b"), "<n>"),
)
_SPACE = re.compile(r"\s+")
#: Path segments that are values, not route parts: ids, numbers, long tokens.
_PATH_VALUE = re.compile(r"/(?:\d+|[0-9a-f]{8,}|[0-9A-HJKMNP-TV-Z]{26}|[0-9a-f]{8}-[0-9a-f-]{27,})(?=/|$)", re.I)

TITLE_MAX = 300
CULPRIT_MAX = 300


def normalize(message: str | None) -> str:
    """The message's first line with everything that varies between occurrences replaced by a placeholder."""
    first = (message or "").strip().split("\n", 1)[0][:1000]
    for pattern, placeholder in _VOLATILE:
        first = pattern.sub(placeholder, first)
    return _SPACE.sub(" ", first).strip().lower()


def _route(title: str) -> str:
    """``GET /orders/123/items`` → ``GET /orders/{value}/items``: a raw path is only used when the route template is not known."""
    method, _, path = title.partition(" ")
    return f"{method} {_PATH_VALUE.sub('/{value}', path.split('?', 1)[0])}".strip()


def culprit(failure: dict[str, Any]) -> str:
    """Where the failure happened, as a person reads it."""
    service = failure.get("service")
    title = str(failure.get("title") or "")
    if service == "api":
        return _route(title)[:CULPRIT_MAX]
    if service == "flows":
        step = str(failure.get("step") or "")
        node = step.split(" (", 1)[0]
        return (f"{title} › {node}" if node else title)[:CULPRIT_MAX]
    if service == "mail":
        return "mail"
    return title[:CULPRIT_MAX]


def title(failure: dict[str, Any]) -> str:
    """The error's type and the first line of its message."""
    kind = str(failure.get("kind") or "Error")
    first = str(failure.get("message") or "").strip().split("\n", 1)[0]
    text = f"{kind}: {first}" if first and first != kind else kind
    return text[: TITLE_MAX - 1] + "…" if len(text) > TITLE_MAX else text


def of(failure: dict[str, Any]) -> str:
    """The fingerprint: a short hash of the service, the error's type, the place and the normalized message."""
    parts = (
        str(failure.get("service") or ""),
        str(failure.get("kind") or ""),
        culprit(failure).lower(),
        normalize(failure.get("message")),
    )
    return hashlib.sha1("\x1f".join(parts).encode()).hexdigest()  # noqa: S324 - a grouping key, not a secret
