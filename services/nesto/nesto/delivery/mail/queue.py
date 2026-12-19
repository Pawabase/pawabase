"""The delivery loop, and clearing the log of what the plan no longer keeps."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from datetime import UTC, datetime, timedelta

from nesto.container import Nesto
from nesto.delivery.mail.models import MailLog
from nesto.delivery.state import registry_settings

logger = logging.getLogger("nesto.mail")

#: Seconds between looks at the queue when nothing in this process asked for one.
POLL = 2.0
PRUNE_EVERY = 3600.0
BATCH = 50


async def prune(n: Nesto) -> int:
    """Delete settled messages older than the environment's plan keeps, else ``mail_log_retention_days``. 0 keeps them."""
    gone = 0
    for env in await MailLog.all().order_by("env").distinct().values_list("env", flat=True):
        limits = (await registry_settings(n, env)).get("project_limits") or {}
        days = int(limits.get("mail_log_retention_days") or n.settings.mail_log_retention_days or 0)
        if days > 0:
            old = MailLog.filter(env=env, created_at__lt=datetime.now(UTC) - timedelta(days=days))
            gone += await old.exclude(status__in=("queued", "scheduled", "sending")).delete()
    return gone


async def deliver(n: Nesto) -> None:
    """Send what is queued, for as long as the app runs. A broken round is logged and tried again."""
    pruned = 0.0
    try:
        while True:
            n.mail.waiting.clear()
            tried = 0
            try:
                tried = await n.in_db(lambda: n.mail.send_due(BATCH))
                if time.monotonic() - pruned > PRUNE_EVERY:
                    await n.in_db(lambda: prune(n))
                    pruned = time.monotonic()
            except Exception:
                logger.exception("the mail queue could not be read")
            if tried < BATCH:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(n.mail.waiting.wait(), POLL)
    finally:
        await n.mail.close()
