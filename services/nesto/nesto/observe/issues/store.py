"""Turning failures into issues.

:func:`record` takes failures (as ``sources`` shapes them) and, for each, finds or opens the issue its fingerprint names, adds an
occurrence, and moves the issue along: a resolved issue that fails again is a regression (it reopens and is counted), an ignored issue
whose ignore has run out is back. An occurrence is unique per issue and source row, so a failure read twice (the collector re-reads a
short window each time) is counted once.

It answers what changed that people may want to hear about: issues seen for the first time, and regressions.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from tortoise.exceptions import IntegrityError
from tortoise.expressions import F
from tortoise.transactions import in_transaction

from nesto.observe.issues import fingerprint
from nesto.observe.issues.models import Issue, IssueOccurrence

logger = logging.getLogger("pawabase.issues")

MESSAGE_MAX = 4000
STEP_MAX = 300


@dataclass(slots=True)
class Changes:
    """What one batch did."""

    recorded: int = 0
    new: list[Issue] = field(default_factory=list)
    regressed: list[Issue] = field(default_factory=list)

    def merge(self, other: Changes) -> None:
        self.recorded += other.recorded
        self.new += other.new
        self.regressed += other.regressed


def _when(failure: dict[str, Any]) -> datetime:
    """When the failure happened: its own time when it has one, else when its row changed."""
    at = failure.get("at")
    if isinstance(at, str):
        try:
            parsed = datetime.fromisoformat(at.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        except ValueError:
            pass
    changed = failure.get("changed")
    return changed if isinstance(changed, datetime) else datetime.now(UTC)


async def _issue_for(env: str, key: str, sample: dict[str, Any], at: datetime) -> tuple[Issue, bool]:
    """The issue for a fingerprint, opened if it is new. Two collectors racing on a new issue end with one."""
    issue = await Issue.get_or_none(env=env, fingerprint=key)
    if issue is not None:
        return issue, False
    try:
        issue = await Issue.create(
            env=env, fingerprint=key, service=sample["service"], kind=str(sample.get("kind") or "Error")[:200],
            title=fingerprint.title(sample), culprit=fingerprint.culprit(sample), message=str(sample.get("message") or "")[:MESSAGE_MAX],
            status="unresolved", first_seen=at, last_seen=at, count=0,
        )
        return issue, True
    except IntegrityError:
        return await Issue.get(env=env, fingerprint=key), False


async def _add_occurrences(issue: Issue, failures: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Occurrences not counted before (by ``ref``), added. Returns the failures that were new."""
    refs = [f["ref"] for f in failures]
    seen = set(await IssueOccurrence.filter(issue_id=issue.id, ref__in=refs).values_list("ref", flat=True))
    fresh = [f for f in failures if f["ref"] not in seen]
    rows = [
        IssueOccurrence(
            issue_id=issue.id, env=issue.env, ref=f["ref"], trace=(str(f.get("trace")) if f.get("trace") else None),
            at=_when(f), message=str(f.get("message") or "")[:MESSAGE_MAX], step=(str(f.get("step"))[:STEP_MAX] if f.get("step") else None),
            status=(str(f.get("status")) if f.get("status") is not None else None), duration_ms=f.get("duration_ms"),
        )
        for f in fresh
    ]
    if not rows:
        return []
    try:
        await IssueOccurrence.bulk_create(rows)
        return fresh
    except IntegrityError:
        # Another collector wrote some of them meanwhile: add one at a time, keeping only those that were really new.
        added = []
        for row, failure in zip(rows, fresh, strict=True):
            try:
                await row.save()
                added.append(failure)
            except IntegrityError:
                continue
        return added


async def _advance(issue: Issue, fresh: list[dict[str, Any]], now: datetime) -> bool:
    """Count the new occurrences and move the issue's state. Returns True when this made it a regression."""
    newest = max(fresh, key=_when)
    last = _when(newest)
    regressed = False
    status = issue.status
    if status == "resolved" and issue.resolved_at and last > issue.resolved_at:
        status, regressed = "unresolved", True
    elif status == "ignored" and issue.ignored_until and issue.ignored_until <= now:
        status = "unresolved"
    updates: dict[str, Any] = {
        "count": F("count") + len(fresh),
        "status": status,
        "message": str(newest.get("message") or "")[:MESSAGE_MAX],
        "last_trace": str(newest.get("trace")) if newest.get("trace") else issue.last_trace,
    }
    if last > issue.last_seen:
        updates["last_seen"] = last
    first = min(_when(f) for f in fresh)
    if first < issue.first_seen:
        updates["first_seen"] = first
    if regressed:
        updates.update(regressed_at=last, times_regressed=F("times_regressed") + 1, resolved_at=None, resolved_by=None)
    if status == "unresolved" and issue.status == "ignored":
        updates["ignored_until"] = None
    await Issue.filter(id=issue.id).update(**updates)
    return regressed


async def record(failures: list[dict[str, Any]], *, now: datetime | None = None) -> Changes:
    """Count failures against their issues. Failures without an environment (a webhook whose endpoint is gone) are skipped."""
    now = now or datetime.now(UTC)
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for failure in failures:
        env = failure.get("env")
        if env and failure.get("ref"):
            groups[(env, fingerprint.of(failure))].append(failure)
    changes = Changes()
    for (env, key), batch in groups.items():
        try:
            async with in_transaction():
                issue, opened = await _issue_for(env, key, batch[0], min(_when(f) for f in batch))
                fresh = await _add_occurrences(issue, batch)
                if not fresh:
                    continue
                regressed = await _advance(issue, fresh, now)
            changes.recorded += len(fresh)
            if opened:
                changes.new.append(await Issue.get(id=issue.id))
            elif regressed:
                changes.regressed.append(await Issue.get(id=issue.id))
        except Exception:  # noqa: BLE001 - one issue that cannot be written never stops the rest
            logger.exception("could not record %d failures for issue %s in %s", len(batch), key, env)
    return changes
