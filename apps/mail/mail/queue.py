"""The delivery loop, and clearing the log of what the plan no longer keeps."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from datetime import UTC, datetime, timedelta

from mail.container import Mail
from mail.models import MailLog
from mail.state import project_settings

logger = logging.getLogger("mail")

#: Seconds between looks at the queue when nothing in this process asked for one.
POLL = 2.0
PRUNE_EVERY = 3600.0
BATCH = 50


async def prune(m: Mail) -> int:
    """Delete settled messages older than the plan keeps, else ``mail_log_retention_days``. 0 keeps them."""
    gone = 0
    limits = (await project_settings(m)).get("project_limits") or {}
    days = int(limits.get("mail_log_retention_days") or m.settings.log_retention_days or 0)
    if days > 0:
        old = MailLog.filter(created_at__lt=datetime.now(UTC) - timedelta(days=days))
        gone += await old.exclude(status__in=("queued", "scheduled", "sending")).delete()
    return gone


async def deliver(m: Mail) -> None:
    """Send what is queued, for as long as the app runs. A broken round is logged and tried again."""
    pruned = 0.0
    try:
        while True:
            m.manager.waiting.clear()
            tried = 0
            try:
                tried = await m.in_db(lambda: m.manager.send_due(BATCH))
                if time.monotonic() - pruned > PRUNE_EVERY:
                    await m.in_db(lambda: prune(m))
                    pruned = time.monotonic()
            except Exception:
                logger.exception("the mail queue could not be read")
            if tried < BATCH:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(m.manager.waiting.wait(), POLL)
    finally:
        await m.manager.close()
