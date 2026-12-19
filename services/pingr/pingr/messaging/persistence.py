"""Durable storage for channels whose rule says ``kind="durable"``: the only place realtime writes a table while publishing.

Call these with a database context (``in_db``).
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Any

from tortoise.exceptions import IntegrityError

from pingr.messaging.models import RealtimeMessage


async def store_durable(
    env: str, channel: str, event: str, payload: Any, *, client_msg_id: str | None, sender: str | None, retention_seconds: int
) -> tuple[RealtimeMessage, bool]:
    """Store one durable message, or return the one already stored under *client_msg_id* for this channel.

    Returns ``(row, created)``: ``created`` is ``False`` for a repeat, so the caller knows not to deliver again. Two publishes of the
    same id at the same moment, in one process or two, also store one row.
    """
    key = {"env": env, "channel": channel, "client_msg_id": client_msg_id}
    if client_msg_id and (existing := await RealtimeMessage.get_or_none(**key)) is not None:
        return existing, False
    try:
        row = await RealtimeMessage.create(
            **key,
            event=event,
            data=payload if isinstance(payload, (dict, list)) else {"value": payload},
            seq=int(time.time() * 1000),
            sender=sender,
            expires_at=datetime.now(UTC) + timedelta(seconds=retention_seconds) if retention_seconds > 0 else None,
        )
    except IntegrityError:
        if client_msg_id and (existing := await RealtimeMessage.get_or_none(**key)) is not None:
            return existing, False
        raise
    return row, True


async def durable_history(env: str, channel: str, limit: int) -> list[dict[str, Any]]:
    """The most recent durable messages on *channel*, newest last (the in-memory backlog's order)."""
    rows = await RealtimeMessage.filter(env=env, channel=channel).order_by("-created_at", "-id").limit(limit)
    return [
        {
            "type": "message",
            "id": row.id,
            "channel": channel,
            "event": row.event,
            "payload": row.data,
            "from": row.sender,
            "sent_at": row.created_at.isoformat() if row.created_at else None,
            "seq": row.seq,
        }
        for row in reversed(rows)
    ]


async def purge_expired(batch_size: int = 500) -> int:
    """Delete durable messages whose retention has passed. Returns how many were removed, for the sweep log."""
    expired = await RealtimeMessage.filter(expires_at__lt=datetime.now(UTC)).limit(batch_size).values_list("id", flat=True)
    if not expired:
        return 0
    await RealtimeMessage.filter(id__in=expired).delete()
    return len(expired)
