"""What Sendly tells Pawabase after it has accepted a message: delivered, bounced, complained.

Sending answers ``202`` and the message is logged as ``sent``. Sendly then pushes events to a webhook, signed with HMAC-SHA256 over
``{timestamp}.{body}`` (headers ``sendly-signature`` and ``sendly-timestamp``). Deliveries are at-least-once and can arrive out of order,
so each event is applied once (by its id) and a late ``delivered`` never undoes a ``bounced``.

Pawabase's own account posts to ``/mail/v1/hooks/sendly`` (also ``/hooks/v1/sendly``) and finds the mail by Sendly's message id; an environment with its own Sendly account
posts to ``/hooks/v1/{env}/sendly``, signed with that environment's own secret.
"""

from __future__ import annotations

import logging
from typing import Any

from nesto.delivery.common import verify_timestamped_hmac
from nesto.delivery.mail.models import MailLog

logger = logging.getLogger("nesto.sendly")

#: Event type -> the status a mail log entry takes.
STATUS = {
    "message.delivered": "delivered",
    "message.bounced": "bounced",
    "message.complained": "complained",
    "message.failed": "failed",
}
#: Events that are kept on the entry but do not change its status.
NOTED = {"message.queued", "message.sent", "message.opened", "message.clicked"}
#: Statuses that mean the message did not arrive. Once set, a later ``delivered`` does not replace them.
BAD = {"bounced", "complained", "failed"}
KEPT_EVENTS = 30


def verified(secret: str, body: bytes, headers: dict[str, str]) -> bool:
    """Whether the delivery carries a valid signature made with *secret* and is not older than five minutes."""
    signature = headers.get("sendly-signature", "")
    stamp = headers.get("sendly-timestamp", "")
    return bool(secret and signature and stamp) and verify_timestamped_hmac(
        secret, body, signature, stamp
    )


def _message_id(data: dict[str, Any]) -> str:
    inner = data.get("message") if isinstance(data.get("message"), dict) else {}
    return str(
        data.get("messageId") or data.get("message_id") or inner.get("id") or data.get("id") or ""
    )


def _next_status(current: str, wanted: str) -> str:
    """The status after an event: delivered only improves ``sent``; a failure is kept once recorded."""
    if wanted == "delivered":
        return "delivered" if current == "sent" else current
    if current in BAD:
        return current
    return wanted


async def apply(event: dict[str, Any], *, env: str | None = None) -> dict[str, Any]:
    """Record one Sendly event on the mail it concerns. ``env`` limits the search to one environment (its own Sendly account)."""
    kind = str(event.get("type") or "")
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    if kind not in STATUS and kind not in NOTED:
        return {"applied": False, "reason": "not a message event"}
    message_id = _message_id(data)
    if not message_id:
        return {"applied": False, "reason": "no message id"}
    query = MailLog.filter(message_id=message_id)
    if env:
        query = query.filter(env=env)
    row = await query.first()
    if row is None:
        # Sent a moment ago and not logged yet, or sent by something else on the same account: nothing to update.
        return {"applied": False, "reason": "unknown message"}
    response = dict(row.provider_response or {})
    seen = list(response.get("events") or [])
    event_id = str(event.get("id") or "")
    if event_id and any(item.get("id") == event_id for item in seen):
        return {"applied": False, "reason": "already applied"}
    seen.append(
        {
            "id": event_id,
            "type": kind,
            "recipient": data.get("recipient"),
            "detail": data.get("detail"),
            "at": data.get("occurredAt") or event.get("createdAt"),
        }
    )
    response["events"] = seen[-KEPT_EVENTS:]
    recipient = data.get("recipient")
    if recipient and kind in STATUS:
        per = dict(response.get("recipients") or {})
        per[str(recipient)] = STATUS[kind]
        response["recipients"] = per
    row.provider_response = response
    if kind in STATUS:
        row.status = _next_status(row.status, STATUS[kind])
        if STATUS[kind] in BAD and data.get("detail"):
            row.error = str(data["detail"])[:1000]
    await row.save(update_fields=["provider_response", "status", "error", "updated_at"])
    return {"applied": True, "status": row.status, "id": row.id}
