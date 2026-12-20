"""Telling people about issues: one email per environment per pass of the collector, listing what is new and what came back.

Who hears is set per environment (:class:`IssueSettings`): the recipients, and whether new issues and regressions are each worth a
message. An environment with no recipients is quiet. A single pass never sends more than one message per environment, however many
issues it found, so a broken deploy that throws a hundred new errors is one email, not a hundred.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from control.container import Control
from control.observe.issues.models import Issue, IssueSettings

logger = logging.getLogger("pawabase.issues")

#: Most issues one message names; the rest are counted.
LISTED = 10


async def settings_for() -> IssueSettings:
    """The environment's alert settings (defaults when none are saved: nobody is told until recipients are set)."""
    found = await IssueSettings.first()
    return found or IssueSettings(recipients=[], notify_new=True, notify_regressions=True)


def _lines(label: str, issues: list[Issue]) -> list[str]:
    if not issues:
        return []
    lines = [f"{label} ({len(issues)})", ""]
    for issue in issues[:LISTED]:
        lines += [f"• {issue.title}", f"  {issue.culprit} · {issue.service} · {issue.count} so far"]
    if len(issues) > LISTED:
        lines.append(f"…and {len(issues) - LISTED} more.")
    return lines + [""]


def compose(project: str, new: list[Issue], regressed: list[Issue]) -> tuple[str, str]:
    """The subject and text of the message."""
    parts = []
    if new:
        parts.append(f"{len(new)} new issue{'s' if len(new) != 1 else ''}")
    if regressed:
        parts.append(f"{len(regressed)} regression{'s' if len(regressed) != 1 else ''}")
    subject = f"[{project}] {' and '.join(parts)}"
    body = [f"Pawabase found problems in {project}.", ""]
    body += _lines("New", new)
    body += _lines("Back after being resolved", regressed)
    body += ["Open Studio, Activity, Issues to see each one, the requests and runs behind it, and to resolve or ignore it."]
    return subject, "\n".join(body)


async def send(n: Control, *, new: list[Issue], regressed: list[Issue]) -> int:
    """Mail each environment's recipients about its new issues and regressions. Returns how many messages went out."""
    sent = 0
    for fresh, back in [(new, regressed)]:
        settings = await settings_for()
        recipients = [str(r) for r in settings.recipients or [] if r]
        fresh = fresh if settings.notify_new else []
        back = back if settings.notify_regressions else []
        if not recipients or not (fresh or back):
            continue
        subject, text = compose(n.settings.project_name, fresh, back)
        try:
            await n.observe.mail(recipients, subject, text)
        except Exception as error:  # noqa: BLE001 - recorded either way; the next new issue tries again
            logger.warning("issues: could not mail %s about %s: %s", recipients, error)
            continue
        await Issue.filter(id__in=[i.id for i in fresh + back]).update(notified_at=datetime.now(UTC))
        sent += 1
    return sent
