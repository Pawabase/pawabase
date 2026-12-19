"""How long observe's own logs are kept.

A project's plan sets the days for each kind (a limit named like the setting: ``request_retention_days``). Where the plan says nothing the
setting of the same name applies, and ``0`` there keeps the log for ever. Once a day :func:`sweep` deletes what is older. The other
logs (sign-ins, flow runs, events, deliveries, jobs, mail) are swept by the service that keeps them.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from nesto.container import Nesto
from nesto.observe import registry
from nesto.observe.activity.models import ActivityEvent, AuditEntry
from nesto.observe.health.models import AlarmEvent
from nesto.observe.issues.models import IssueOccurrence
from nesto.observe.requests.models import RequestLog

logger = logging.getLogger("nesto.retention")


@dataclass(frozen=True, slots=True)
class Kind:
    #: The plan limit and the setting, which share a name.
    name: str
    model: Any
    #: When the row was written (``text``: an ISO string, not a timestamp).
    at: str = "created_at"
    text: bool = False


KINDS = (
    Kind("request_retention_days", RequestLog, at="started_at", text=True),
    Kind("audit_retention_days", AuditEntry),
    Kind("alarm_event_retention_days", AlarmEvent),
    Kind("activity_retention_days", ActivityEvent, at="occurred_at"),
    # An issue's occurrences point at requests, runs and deliveries: they go when the request log does. The issue and its count stay.
    Kind("request_retention_days", IssueOccurrence, at="at"),
)


async def sweep(n: Nesto, *, now: datetime | None = None) -> dict[str, int]:
    """Delete every log older than its retention. Returns how many rows went, by kind."""
    now = now or datetime.now(UTC)
    plans = {env: (row.get("settings") or {}).get("project_limits") or {} for env, row in (await registry.environments(n)).items()}
    removed: dict[str, int] = {}
    for kind in KINDS:
        by_days: dict[int, list[str]] = {}
        for env, plan in plans.items():
            if (days := registry.allowance(plan, kind.name)) > 0:
                by_days.setdefault(days, []).append(env)

        def older(days: int, kind: Kind = kind) -> dict[str, Any]:
            cutoff = now - timedelta(days=days)
            return {f"{kind.at}__lt": cutoff.isoformat() if kind.text else cutoff}

        count = 0
        try:
            for days, names in by_days.items():
                count += await kind.model.filter(env__in=names, **older(days)).delete()
            default = int(getattr(n.settings, kind.name, 0) or 0)
            if default > 0:
                rows = kind.model.filter(**older(default))
                scoped = [name for names in by_days.values() for name in names]
                if scoped:
                    rows = rows.exclude(env__in=scoped)
                count += await rows.delete()
        except Exception:
            logger.exception("could not sweep %s", kind.name)
        if count:
            removed[kind.name] = removed.get(kind.name, 0) + count
    return removed
