"""Sending one message to one address. Signed as Standard Webhooks say, so receivers can check it with a library they have."""

from __future__ import annotations

import json
import time
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, Any

import httpx
from gatekit.outbound import OutboundRefused, send

from functions.jobs.outcome import Outcome
from functions.store.database import Row
from functions.webhooks.signing import signed

if TYPE_CHECKING:
    from functions.container import Functions

SECONDS = 15
#: The longest a receiver may ask to be left alone.
LONGEST = 24 * 3600


def message(event: dict[str, Any]) -> bytes:
    sent = {"id": event["id"], "type": event["type"], "timestamp": event.get("time"), "data": event.get("data")}
    return json.dumps(sent, separators=(",", ":")).encode()


def asked_to_wait(headers: httpx.Headers) -> float:
    """Seconds, from ``Retry-After``: a number or a date."""
    said = headers.get("retry-after", "").strip()
    if not said:
        return 0.0
    try:
        seconds = float(said) if said.isdigit() else parsedate_to_datetime(said).timestamp() - time.time()
    except ValueError:
        return 0.0
    return min(LONGEST, max(0.0, seconds))


def headers_for(f: Functions, webhook: Row, id_: str, body: bytes) -> dict[str, str]:
    at = int(time.time())
    return {
        **f.outgoing.headers(webhook),
        "content-type": "application/json",
        "user-agent": "Pawabase-Webhooks/1",
        "webhook-id": id_,
        "webhook-timestamp": str(at),
        "webhook-signature": " ".join(signed(secret, id_, at, body) for secret in f.outgoing.secrets(webhook)),
    }


async def attempt(f: Functions, webhook: Row, event: dict[str, Any]) -> tuple[Outcome, str]:
    """One try, and what the other side said."""
    body = message(event)
    headers = headers_for(f, webhook, event["id"], body)
    try:
        reply = await send(
            f.http, webhook["url"], content=body, headers=headers, timeout=SECONDS, allow_private=f.settings.private_webhooks
        )
    except OutboundRefused as exc:
        return Outcome(error=str(exc)), ""
    except httpx.TimeoutException:
        return Outcome(error=f"It did not answer within {SECONDS} seconds.", again=True), ""
    except httpx.HTTPError as exc:
        return Outcome(error=f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__, again=True), ""
    if reply.status == 410:
        return Outcome(410, "It answered 410: it wants no more messages."), reply.text
    if reply.status >= 300:
        return Outcome(reply.status, f"It answered {reply.status}.", again=True, after=asked_to_wait(reply.headers)), reply.text
    return Outcome(reply.status), reply.text


async def deliver(f: Functions, job: Row) -> Outcome:
    """Send what *job* holds and write the try down. The webhook is turned off when nobody has answered for days."""
    webhook = await f.outgoing.get(job["target"])
    if webhook is None or not webhook["enabled"]:
        return Outcome(error="The webhook was turned off or deleted.")
    started = time.perf_counter()
    outcome, said = await attempt(f, webhook, job["body"])
    ms = (time.perf_counter() - started) * 1000
    if await f.outgoing.tried(job, status=outcome.status, error=outcome.error, said=said, ms=ms):
        outcome.again = False
    return outcome
