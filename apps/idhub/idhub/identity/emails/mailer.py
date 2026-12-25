"""Sending sign-in mail: a message is written down first and sent a moment later, so no sign-in waits for a mail server.

A failure never fails the request that caused it. A message is tried up to :data:`ATTEMPTS` times within a quarter of an hour (a code or a
link is of no use much later), and what became of it is kept without its text for :data:`KEEP`. The last 100 are also in
:attr:`Mailer.outbox`, for tests.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from tortoise import connections

from idhub.identity.emails import transport
from idhub.identity.emails.models import AuthMail
from idhub.identity.emails.senders import NO_SENDER, LimitReached, Senders
from idhub.platform.crypto.box import SecretBox
from idhub.settings import Settings

logger = logging.getLogger("idhub.mail")

ATTEMPTS = 5
#: Seconds before each try after the first.
WAITS = (5, 30, 120, 600)
#: How long a sender may hold a message before another takes it over.
LEASE = timedelta(minutes=2)
KEEP = timedelta(days=30)
#: Seconds between looks at the queue when nothing in this process asked for one.
POLL = 60.0
#: Messages one process sends at the same time.
SENDERS = 4

CLAIM = """
UPDATE auth_mails SET status = 'sending', attempts = attempts + 1, due_at = $2, updated_at = $1
WHERE id = (
    SELECT id FROM auth_mails WHERE status IN ('queued', 'sending') AND due_at <= $1 ORDER BY due_at LIMIT 1 FOR UPDATE SKIP LOCKED
)
RETURNING id
"""


class Mailer:
    def __init__(self, settings: Settings, box: SecretBox, *, http: httpx.AsyncBaseTransport | None = None) -> None:
        self.senders = Senders(settings, box)
        self.box = box
        self.http = http
        self.outbox: list[dict[str, Any]] = []
        #: Set when a message is written down, so the loop in this process does not wait for its next look.
        self._waiting = asyncio.Event()

    async def send(self, *, to: str, subject: str, text: str, html: str | None = None, kind: str = "message", name: str = "") -> None:
        """Write a message down to be sent now. *name* is who it is from when the sender's address has no name of its own."""
        subject = " ".join(subject.split())[:500]
        self.outbox.append({"to": to, "subject": subject, "text": text, "html": html, "kind": kind})
        del self.outbox[:-100]
        await AuthMail.create(kind=kind, to=to, subject=subject, sealed=self._seal(text, html, name), due_at=datetime.now(UTC))
        self._waiting.set()

    def last(self, to: str | None = None) -> dict[str, Any] | None:
        """The newest message, or the newest to *to*."""
        return next((message for message in reversed(self.outbox) if to is None or message["to"] == to), None)

    async def test(self, to: str, name: str) -> AuthMail:
        """Send a test message now and wait for the answer. It is tried once."""
        text = f"This is a test from {name}. Sign-in email works."
        row = await AuthMail.create(
            kind="test", to=to, subject=f"Test email from {name}", sealed=self._seal(text, None, name),
            status="sending", attempts=ATTEMPTS, due_at=datetime.now(UTC) + LEASE,
        )  # fmt: skip
        await self._attempt(row)
        return row

    def _seal(self, text: str, html: str | None, name: str) -> str:
        return self.box.seal(json.dumps({"text": text, "html": html, "name": name}))

    async def _attempt(self, row: AuthMail) -> None:
        error, final, via = None, False, None
        try:
            if not row.sealed:
                return
            sender = await self.senders.current()
            via = sender.via
            if via == "none":
                raise transport.NotSent(NO_SENDER, final=True)
            if via != "own" and (row.attempts == 1 or row.kind == "test"):  # a retry was counted the first time
                await self.senders.consume()
            body = json.loads(self.box.open(row.sealed))
            message = transport.Message(row.to, row.subject, body["text"], body["html"])
            await transport.send(sender.values, message, key=row.id, name=body["name"], project_key=self.senders.settings.control_key, http=self.http)
        except transport.NotSent as exc:
            error, final = str(exc), exc.final
        except LimitReached as exc:
            error, final = str(exc), True
        except Exception as exc:  # noqa: BLE001 - whatever broke is this message's outcome, not the loop's
            error = f"{type(exc).__name__}: {exc}"
        now = datetime.now(UTC)
        row.via, row.error = via, error[:500] if error else None
        if error is None:
            row.status, row.sent_at, row.sealed = "sent", now, None
        elif final or row.attempts >= ATTEMPTS:
            row.status, row.sealed = "failed", None
            logger.warning("the %s email %s was not sent: %s", row.kind, row.id, error)
        else:
            row.status, row.due_at = "queued", now + timedelta(seconds=WAITS[row.attempts - 1])
        # Only while it is still ours: a sender that outlived its lease must not overwrite the one that took over.
        await AuthMail.filter(id=row.id, status="sending", attempts=row.attempts).update(
            status=row.status, via=row.via, error=row.error, sealed=row.sealed, due_at=row.due_at, sent_at=row.sent_at
        )

    async def send_due(self) -> int:
        """Send everything that is due. Returns how many messages were tried."""
        tried = 0

        async def sender() -> None:
            nonlocal tried
            while True:
                now = datetime.now(UTC)
                claimed = await connections.get("default").execute_query_dict(CLAIM, [now, now + LEASE])
                if not claimed:
                    return
                tried += 1
                row = await AuthMail.get(id=claimed[0]["id"])
                if row.attempts > ATTEMPTS:  # whoever had its last try died with it
                    await AuthMail.filter(id=row.id).update(status="failed", error="Interrupted while it was being sent.", sealed=None)
                    continue
                await self._attempt(row)

        await asyncio.gather(*(sender() for _ in range(SENDERS)))
        return tried

    async def run(self, db: Any) -> None:
        """Send what is due for as long as the app runs. A broken round is logged and tried again."""
        cleared = 0.0
        while True:
            self._waiting.clear()
            pause = POLL
            try:
                await db.ensure_context(None, self.send_due)
                pause = await db.ensure_context(None, until_next)
                if time.monotonic() - cleared > 86_400 or not cleared:
                    await db.ensure_context(None, forget_old)
                    cleared = time.monotonic()
            except Exception:
                logger.exception("the mail queue could not be read")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._waiting.wait(), pause)


async def until_next() -> float:
    """Seconds until the next retry is due, at most :data:`POLL`."""
    row = await AuthMail.filter(status="queued").order_by("due_at").first()
    return POLL if row is None else min(POLL, max(0.5, (row.due_at - datetime.now(UTC)).total_seconds()))


async def forget_old() -> int:
    return await AuthMail.filter(created_at__lt=datetime.now(UTC) - KEEP, status__in=("sent", "failed")).delete()
