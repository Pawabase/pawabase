"""Where an environment's requests come from: request counts per country over a window, for Studio's map.

Read from the request history, which records each request's country when the server can tell it (``observability/geo.py``).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from tortoise.expressions import Q
from tortoise.functions import Avg, Count

from pawabase_server.db.models import RequestLog


async def report(env: str, minutes: int, *, located: bool) -> dict[str, Any]:
    """Requests per country over the last *minutes*, most first.

    ``located`` says whether this server has any way to tell a country (a header or a database). ``unlocated`` counts the requests
    with no country: private and loopback addresses, and every request when nothing is set up.
    """
    since = datetime.now(UTC) - timedelta(minutes=minutes)
    rows = (
        await RequestLog.filter(env=env, started_at__gte=since.isoformat())
        .annotate(
            hits=Count("id"),
            failed=Count("id", _filter=Q(status__gte=500)),
            refused=Count("id", _filter=Q(status__gte=400, status__lt=500)),
            average=Avg("duration_ms"),
        )
        .group_by("country")
        .values("country", "hits", "failed", "refused", "average")
    )
    countries, unlocated = [], 0
    for row in rows:
        if not row["country"]:
            unlocated += row["hits"]
            continue
        countries.append(
            {
                "country": row["country"],
                "requests": row["hits"],
                "errors": row["failed"],
                "client_errors": row["refused"],
                "avg_ms": round(float(row["average"] or 0), 1),
            }
        )
    countries.sort(key=lambda item: (-item["requests"], item["country"]))
    located_requests = sum(item["requests"] for item in countries)
    return {
        "minutes": minutes,
        "located": located,
        "total": located_requests + unlocated,
        "located_requests": located_requests,
        "unlocated": unlocated,
        "countries": countries,
    }
