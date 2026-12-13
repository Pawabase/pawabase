"""Changing issues: resolve, ignore (for a while or for good), reopen, assign, delete; one at a time or many at once.

Resolving says "fixed": a failure after that reopens the issue as a regression. Ignoring hides it; with ``minutes`` it comes back on its own
when a failure arrives after that time, without, it stays hidden. Deleting removes the issue and its occurrences; the next failure with the
same fingerprint opens it again as new.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pawabase_server.db.models import Issue, IssueOccurrence, IssueSettings
from pawabase_server.issues import views
from pawabase_server.issues.errors import InvalidChange
from pawabase_server.issues.queries import get

Action = Literal["resolve", "ignore", "reopen", "assign", "delete"]
ACTIONS: tuple[str, ...] = ("resolve", "ignore", "reopen", "assign", "delete")
MAX_IGNORE_MINUTES = 60 * 24 * 365
MAX_BULK = 500
MAX_RECIPIENTS = 20


@dataclass(frozen=True, slots=True)
class Change:
    action: str
    minutes: int | None = None  # ignore: for how long (none: for good)
    assignee: str | None = None  # assign: an email, or none to clear

    def check(self) -> None:
        if self.action not in ACTIONS:
            raise InvalidChange(f"action is one of {', '.join(ACTIONS)}")
        if self.minutes is not None and not (1 <= self.minutes <= MAX_IGNORE_MINUTES):
            raise InvalidChange(f"minutes is between 1 and {MAX_IGNORE_MINUTES}")


def _apply(issue: Issue, change: Change, actor: str | None, now: datetime) -> None:
    if change.action == "resolve":
        issue.status, issue.resolved_at, issue.resolved_by, issue.ignored_until = "resolved", now, actor, None
    elif change.action == "ignore":
        issue.status = "ignored"
        issue.ignored_until = now + timedelta(minutes=change.minutes) if change.minutes else None
        issue.resolved_at = issue.resolved_by = None
    elif change.action == "reopen":
        issue.status, issue.resolved_at, issue.resolved_by, issue.ignored_until = "unresolved", None, None, None
    elif change.action == "assign":
        issue.assignee = (change.assignee or "").strip()[:255] or None


async def change(env: str, issue_id: str, change: Change, *, actor: str | None = None) -> dict[str, Any] | None:
    """Apply one change. Answers the issue as it is now (``None`` after a delete)."""
    change.check()
    issue = await get(env, issue_id)
    if change.action == "delete":
        await IssueOccurrence.filter(issue_id=issue.id).delete()
        await issue.delete()
        return None
    _apply(issue, change, actor, datetime.now(UTC))
    await issue.save()
    return views.issue(issue)


async def bulk(env: str, ids: list[str], change: Change, *, actor: str | None = None) -> dict[str, int]:
    """Apply one change to many issues of an environment. Ids of other environments, or gone, are skipped."""
    change.check()
    if len(ids) > MAX_BULK:
        raise InvalidChange(f"at most {MAX_BULK} issues at a time")
    issues = await Issue.filter(env=env, id__in=list(dict.fromkeys(ids)))
    if change.action == "delete":
        await IssueOccurrence.filter(issue_id__in=[i.id for i in issues]).delete()
        removed = await Issue.filter(id__in=[i.id for i in issues]).delete()
        return {"changed": removed}
    now = datetime.now(UTC)
    for issue in issues:
        _apply(issue, change, actor, now)
        await issue.save()
    return {"changed": len(issues)}


# ── who is told ─────────────────────────────────────────────────────────

def clean_recipients(values: list[str]) -> list[str]:
    found = []
    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        if "@" not in text or len(text) > 254:
            raise InvalidChange(f"{text!r} is not an email address")
        if text.lower() not in (f.lower() for f in found):
            found.append(text)
    if len(found) > MAX_RECIPIENTS:
        raise InvalidChange(f"at most {MAX_RECIPIENTS} recipients")
    return found


async def get_settings(env: str) -> dict[str, Any]:
    row = await IssueSettings.get_or_none(env=env)
    return views.settings(row or IssueSettings(env=env, recipients=[], notify_new=True, notify_regressions=True))


async def update_settings(env: str, values: dict[str, Any]) -> dict[str, Any]:
    row = await IssueSettings.get_or_none(env=env) or IssueSettings(env=env, recipients=[])
    if "recipients" in values and values["recipients"] is not None:
        row.recipients = clean_recipients(list(values["recipients"]))
    for key in ("notify_new", "notify_regressions"):
        if values.get(key) is not None:
            setattr(row, key, bool(values[key]))
    await row.save()
    return views.settings(row)
