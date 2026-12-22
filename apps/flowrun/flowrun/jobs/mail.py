"""Sending email as a background job, so SMTP latency never holds a request."""

from __future__ import annotations

from typing import Any

from flowrun.jobs.base import PawabaseJob


class SendMailJob(PawabaseJob):
    queue = "mail"
    tries = 3
    backoff = 5

    async def perform(self) -> Any:
        platform, state = await self.runtime()
        # Control sends mail now; it queues and retries the message itself once it has accepted it.
        return await platform.services.send_mail({
            "to": list(self.params["to"]),
            "subject": self.params.get("subject") or "",
            "text": self.params.get("text"),
            "html": self.params.get("html"),
            "template": self.params.get("template"),
            "data": self.params.get("data") or {},
            "source": self.params.get("source", "flow"),
        })
