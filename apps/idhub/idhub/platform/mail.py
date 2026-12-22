"""Sending mail: idhub composes, control delivers.

Idhub never talks SMTP. It hands each message to control's ``POST /mail/v1/send`` with its own secret key, so the instance's mail
provider, templates and log live in one place. A delivery failure never fails the sign-in that caused it; every message is also kept in
:attr:`Mailer.outbox` (the last 100) for tests and diagnostics.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger("idhub.mail")


class Mailer:
    def __init__(self, base_url: str, key: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.key = key
        self.transport = transport
        self.outbox: list[dict[str, Any]] = []

    async def send(
        self,
        *,
        to: str,
        subject: str,
        text: str,
        html: str | None = None,
        template: str | None = None,
        data: dict[str, Any] | None = None) -> None:
        message = {"to": to, "subject": subject, "text": text, "html": html, "template": template, "data": data or {}, "source": "idhub"}
        self.outbox.append(message)
        del self.outbox[:-100]
        if not self.base_url:
            return
        body = {k: v for k, v in message.items() if v not in (None, "")}
        try:
            async with httpx.AsyncClient(base_url=self.base_url, timeout=10, transport=self.transport) as client:
                reply = await client.post("/mail/v1/send", json=body, headers={"apikey": self.key})
            if reply.status_code >= 400:
                logger.warning("mail to %s refused: %s %s", to, reply.status_code, reply.text[:200])
        except httpx.HTTPError as exc:
            logger.warning("could not hand mail to control for %s: %s", to, exc)

    def last(self, to: str | None = None) -> dict[str, Any] | None:
        """The newest message, or the newest to *to*."""
        for message in reversed(self.outbox):
            if to is None or message["to"] == to:
                return message
        return None
