"""Forgetting a person in the mail log."""

from __future__ import annotations

from email.utils import parseaddr

from nesto.delivery.mail.models import MailLog

#: Messages that have not gone out yet.
WAITING = ("queued", "scheduled")


async def erase_address(env: str, email: str) -> int:
    """Drop *email* and what was said from every message sent to it, keeping the record that a message went out. Returns how many changed.

    A message still waiting to go to nobody else is canceled. Call it with the database context (in a request, or ``nesto.in_db``).
    """
    address = (email or "").strip().lower()
    if not address:
        return 0

    def is_them(value: object) -> bool:
        return parseaddr(str(value))[1].lower() == address

    erased = 0
    rows = await MailLog.filter(env=env).values("id", "to", "cc", "bcc", "status", "provider_response")
    for row in rows:
        lists = {name: list(row[name] or []) for name in ("to", "cc", "bcc")}
        kept = {name: [a for a in values if not is_them(a)] for name, values in lists.items()}
        if kept == lists:
            continue
        response = dict(row["provider_response"] or {})
        if response:
            response["recipients"] = {a: s for a, s in (response.get("recipients") or {}).items() if not is_them(a)}
            response["events"] = [e | {"recipient": None} if is_them(e.get("recipient") or "") else e for e in response.get("events") or []]
        changes = {
            "to": kept["to"] or ["erased"],
            "cc": kept["cc"] or None,
            "bcc": kept["bcc"] or None,
            "html": None,
            "text": None,
            "data": None,
            "attachments": None,
            "provider_response": response or None,
        }
        if row["status"] in WAITING:
            changes["status"] = "canceled"  # what it said is gone, so there is nothing left to send
        await MailLog.filter(id=row["id"]).update(**changes)
        erased += 1
    return erased
