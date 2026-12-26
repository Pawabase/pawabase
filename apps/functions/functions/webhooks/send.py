"""Sending one message to one address. Signed as Standard Webhooks say (standardwebhooks.com), so receivers can check it with a library they have."""

from __future__ import annotations

import json
import time
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, Any

import httpx
from gatekit.outbound import OutboundRefused, send

from functions.webhooks.verify import signed

if TYPE_CHECKING:
    from functions.service import Functions

SECONDS = 15
#: The longest a receiver may ask to be left alone.
LONGEST = 24 * 3600


def message(event: dict[str, Any]) -> bytes:
    return json.dumps({"id": event["id"], "type": event["type"], "timestamp": event.get("time"), "data": event.get("data")}, separators=(",", ":")).encode()


def asked_to_wait(headers: httpx.Headers) -> float:
    """Seconds, from ``Retry-After``: a number or a date."""
    said = headers.get("retry-after", "").strip()
    try:
        seconds = float(said) if said.isdigit() else parsedate_to_datetime(said).timestamp() - time.time() if said else 0.0
    except ValueError:
        return 0.0
    return min(LONGEST, max(0.0, seconds))


async def deliver(f: Functions, job: dict[str, Any]) -> tuple[int | None, str | None, bool]:
    """``(status, error, whether to try again)``. Writes down the try, and turns the webhook off when nobody has answered for days."""
    webhook = await f.webhooks.one(job["target"])
    if webhook is None or not webhook["enabled"]:
        return None, "The webhook was turned off or deleted.", False
    event, at, started = job["body"], int(time.time()), time.perf_counter()
    body = message(event)
    secrets = f.webhooks.secrets(webhook)
    headers = {**f.webhooks.headers(webhook), "content-type": "application/json", "user-agent": "Pawabase-Webhooks/1", "webhook-id": event["id"], "webhook-timestamp": str(at),
               "webhook-signature": " ".join(signed(secret, event["id"], at, body) for secret in secrets)}  # fmt: skip
    status, said, error, again = None, "", None, True
    try:
        reply = await send(f.http, webhook["url"], content=body, headers=headers, timeout=SECONDS, allow_private=f.settings.private_webhooks)
        status, said = reply.status, reply.text
        if status >= 300:
            error = "It answered 410: it wants no more messages." if status == 410 else f"It answered {status}."
            again, job["after"] = status != 410, asked_to_wait(reply.headers)
    except OutboundRefused as exc:
        error, again = str(exc), False
    except httpx.TimeoutException:
        error = f"It did not answer within {SECONDS} seconds."
    except httpx.HTTPError as exc:
        error = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    ms = (time.perf_counter() - started) * 1000
    off = await f.webhooks.tried(job, status=status, error=error, said=said, ms=ms, gone=status == 410)
    return status, error, again and not off
