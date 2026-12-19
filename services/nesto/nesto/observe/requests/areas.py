"""Which part of Pawabase a request was for (``auth``, ``data``, ``storage``…), read from its path, whichever service answered it.

Request logs, log search and the issue list agree on these names. Anything the table does not list is ``other``.
"""

from __future__ import annotations

#: Path prefix and its area. The first that fits wins, so the more specific come first.
PREFIXES: tuple[tuple[str, str], ...] = (
    ("/admin/", "auth"),
    ("/internal/", "internal"),
    ("/auth/v1/", "auth"),
    ("/access/v1/", "auth"),
    ("/rest/", "data"),
    ("/schemas/v1/", "data"),
    ("/storage/v1/", "storage"),
    ("/flows/v1/", "flows"),
    ("/ai/v1/", "ai"),
    ("/agents/", "ai"),
    ("/agent-runs/", "ai"),
    ("/knowledge/", "ai"),
    ("/hooks/v1/", "hooks"),
    ("/docs/v1/", "docs"),
    ("/connect/v1/", "connect"),
    ("/health/v1/", "health"),
    ("/realtime/v1/", "realtime"),
    ("/mail/v1/", "mail"),
    ("/platform/v1/", "management"),
    ("/mcp/v1/", "management"),
)
OTHER = "other"


def area_of(path: str) -> str:
    """The area *path* belongs to. ``/auth/v1`` itself counts as well as ``/auth/v1/…``."""
    within = path if path.endswith("/") else path + "/"
    return next((area for prefix, area in PREFIXES if within.startswith(prefix)), OTHER)


def names() -> list[str]:
    """Every area a request can be filtered by, sorted (``other`` excluded: it has no prefix to filter on)."""
    return sorted({area for _, area in PREFIXES})


def prefixes(area: str) -> list[str]:
    """The path prefixes that make up *area*; empty for an unknown one."""
    return sorted((prefix for prefix, found in PREFIXES if found == area), key=len)
