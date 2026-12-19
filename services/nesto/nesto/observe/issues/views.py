"""How issues and occurrences look over the API."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from nesto.observe.issues.models import Issue, IssueOccurrence, IssueSettings


def iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(UTC).isoformat()


def issue(row: Issue, *, last_24h: int | None = None) -> dict[str, Any]:
    return {
        "id": row.id,
        "env": row.env,
        "service": row.service,
        "kind": row.kind,
        "title": row.title,
        "culprit": row.culprit,
        "message": row.message,
        "status": row.status,
        "count": row.count,
        "last_24h": last_24h,
        "first_seen": iso(row.first_seen),
        "last_seen": iso(row.last_seen),
        "last_trace": row.last_trace,
        "resolved_at": iso(row.resolved_at),
        "resolved_by": row.resolved_by,
        "ignored_until": iso(row.ignored_until),
        "regressed_at": iso(row.regressed_at),
        "times_regressed": row.times_regressed,
        "assignee": row.assignee,
    }


#: An occurrence's ``ref`` names its row by kind; the service is what the rest of the API calls that part of the platform.
SERVICE_OF_REF = {"request": "api", "job": "jobs", "flow": "flows", "webhook": "webhooks", "mail": "mail"}


def occurrence(row: IssueOccurrence) -> dict[str, Any]:
    kind, _, source_id = row.ref.partition(":")
    service = SERVICE_OF_REF.get(kind, kind)
    return {
        "id": row.id,
        "ref": row.ref,
        "service": service,
        "source_id": source_id,
        "trace": row.trace,
        "at": iso(row.at),
        "message": row.message,
        "step": row.step,
        "status": row.status,
        "duration_ms": row.duration_ms,
    }


def settings(row: IssueSettings) -> dict[str, Any]:
    return {
        "env": row.env,
        "recipients": list(row.recipients or []),
        "notify_new": row.notify_new,
        "notify_regressions": row.notify_regressions,
    }
