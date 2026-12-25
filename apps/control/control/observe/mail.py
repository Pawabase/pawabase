"""What control shows of the project's email, asked of the mail service.

Mail is optional. A project without it has no messages: every question here answers with nothing, and asks nobody. When the project has it
and it does not answer, :class:`~control.observe.feeds.SourceDown` is raised, as for any other service.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from control.container import Control
from control.observe import feeds
from control.observe.feeds import Row

#: What a project without the service, or one that sent nothing, looks like.
NOTHING = {"total": 0, "by_status": {}, "waiting": 0, "oldest_waiting": None}


async def summary(n: Control, since: datetime | None = None) -> Row:
    """``total``, ``by_status``, ``waiting`` and ``oldest_waiting``, of the messages made since *since*."""
    if not n.has("mail"):
        return Row(NOTHING)
    params = {"since": since.isoformat()} if since else {}
    return Row(await feeds.ask(n, "mail", "/internal/v1/mail/summary", params=params))


async def messages(n: Control, *, since: datetime | None = None, status: str = "", q: str = "", limit: int = feeds.ROW_CAP) -> tuple[list[Row], int]:
    """The newest messages without what they said, and how many there are in all (before *q* and *limit*). *status* may name several, with commas."""
    if not n.has("mail"):
        return [], 0
    params = {"since": since.isoformat() if since else "", "status": status, "q": q, "limit": str(limit)}
    answer = await feeds.ask(n, "mail", "/internal/v1/mail/messages", params={k: v for k, v in params.items() if v})
    return [feeds.as_row(item) for item in answer["data"]], int(answer["total"])


async def message(n: Control, id: str) -> Row | None:
    if not n.has("mail"):
        return None
    found = await feeds.ask(n, "mail", f"/internal/v1/mail/messages/{id}", missing=False)
    return feeds.as_row(found) if found else None


async def erase(n: Control, email: str) -> int:
    """Forget *email* in the mail log. Raises when it could not be done: the person was promised it."""
    if not n.has("mail"):
        return 0
    return int((await feeds.ask(n, "mail", "/internal/v1/mail/erase", method="POST", json={"email": email}))["emails"])


async def send(n: Control, to: list[str], subject: str, text: str) -> None:
    """Hand a message to the mail service, which queues and retries it."""
    if not n.has("mail"):
        raise RuntimeError("Mail is turned off in this project")
    await feeds.ask(n, "mail", "/mail/v1/send", method="POST", json={"to": to, "subject": subject, "text": text, "source": "alerts"})


async def setup(n: Control) -> dict[str, Any]:
    """How the project sends mail. ``{"configured": False}`` when it has no Mail, or Mail does not answer."""
    try:
        return await feeds.ask(n, "mail", "/platform/v1/mail/config") if n.has("mail") else {"configured": False, "suppressed": True}
    except feeds.SourceDown:
        return {"configured": False, "suppressed": True}
