"""Which part of Pawabase a request was for (``auth``, ``data``, ``storage``…), read from its path.

The names are the edge's route groups (:data:`pawabase_server.edge.routing.ROUTES`), so request logs, log search and
the edge's own counters agree. A few paths the public table does not list are named here too: ``/admin/`` is user
administration (``auth``) and ``/internal/`` is ``internal``. Anything else is ``other``.
"""

from __future__ import annotations

from pawabase_server.edge.routing import ROUTES, route_for

#: Paths outside the public route table, and the area each belongs to.
_EXTRA: tuple[tuple[str, str], ...] = (("/admin/", "auth"), ("/internal/", "internal"))
OTHER = "other"


def area_of(path: str) -> str:
    """The area *path* belongs to: an edge route group, ``internal``, or ``other``."""
    for prefix, area in _EXTRA:
        if path.startswith(prefix):
            return area
    upstream = route_for(path)
    return upstream.group if upstream is not None else OTHER


def names() -> list[str]:
    """Every area a request can be filtered by, sorted (``other`` excluded: it has no prefix to filter on)."""
    return sorted({u.group for u in ROUTES} | {area for _, area in _EXTRA})


def prefixes(area: str) -> list[str]:
    """The path prefixes that make up *area*, with prefixes already covered by a shorter one left out.

    Empty for an unknown area. Used to narrow a database query; :func:`area_of` is the exact answer for one path.
    """
    candidates = sorted(
        {u.prefix for u in ROUTES if u.group == area} | {p for p, a in _EXTRA if a == area},
        key=len,
    )
    kept: list[str] = []
    for prefix in candidates:
        if not any(prefix.startswith(shorter) for shorter in kept):
            kept.append(prefix)
    return kept

