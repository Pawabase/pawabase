"""``/webhooks/v1/manage/webhooks``: the addresses that are told about events."""

from __future__ import annotations

import re
import secrets
from urllib.parse import urlsplit

from sillo import HttpContext, Router, accepted, created, no_content

from functions.common.clock import now
from functions.common.errors import not_found, refuse
from functions.container import Functions, managing
from functions.events.names import EVENT_PATTERN
from functions.runtime.protocol import HOP_HEADERS
from functions.store.database import Row
from functions.webhooks.names import HEADER, view
from functions.webhooks.outgoing.models import ChangeWebhook, NewSecret, NewWebhook
from functions.webhooks.signing import new_secret

#: Set by the sender of a message, not by the person who adds headers to it.
OURS = {"host", "content-length", "content-type", "user-agent", "webhook-id", "webhook-timestamp", "webhook-signature"} | HOP_HEADERS
TEST = "webhook.test"


def check(asked: NewWebhook | ChangeWebhook) -> None:
    if asked.url is not None:
        parts = urlsplit(asked.url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise refuse("The address has to begin with https:// or http://.", "invalid_url")
    for event in asked.events or []:
        if not re.match(EVENT_PATTERN, event):
            raise refuse(f'"{event}" is not an event. They look like orders.created or orders.*.', "invalid_event")
    for name, value in (asked.headers or {}).items():
        if not HEADER.match(name) or name.lower() in OURS or not value.isascii() or not value.isprintable():
            raise refuse(f"The header {name} cannot be sent.", "invalid_header")


async def find(f: Functions, name: str) -> Row:
    webhook = await f.outgoing.get(name)
    if webhook is None:
        raise not_found(f"There is no webhook called {name}.")
    return webhook


def shown(f: Functions, webhook: Row) -> Row:
    return {**view(webhook), "headers": sorted(f.outgoing.headers(webhook))}  # the names only


def register(r: Router) -> None:
    @r.get("/webhooks", tags=["webhooks"], summary="Addresses that are told about events, with their last day")
    async def webhooks(ctx: HttpContext):
        f = managing(ctx)
        return {"data": [shown(f, webhook) for webhook in await f.outgoing.all()]}

    @r.post(
        "/webhooks",
        tags=["webhooks"],
        request_model=NewWebhook,
        summary="Tell an address about events. The signing secret is only shown here",
    )
    async def new_webhook(ctx: HttpContext, payload: NewWebhook):
        f, secret = managing(ctx), new_secret()
        check(payload)
        if not await f.outgoing.add(payload.name, payload.url, payload.events, secret, payload.headers, payload.enabled):
            raise refuse(f"The name {payload.name} is taken.", "taken", 409)
        return created({**shown(f, await find(f, payload.name)), "secret": secret})

    @r.get("/webhooks/{name}", tags=["webhooks"], summary="One webhook")
    async def one_webhook(ctx: HttpContext, name: str):
        f = managing(ctx)
        return shown(f, await find(f, name))

    @r.patch("/webhooks/{name}", tags=["webhooks"], request_model=ChangeWebhook, summary="Change a webhook, or turn it on or off")
    async def change_webhook(ctx: HttpContext, name: str, payload: ChangeWebhook):
        f = managing(ctx)
        await find(f, name)
        check(payload)
        await f.outgoing.change(name, payload.model_dump(exclude_none=True))
        return shown(f, await find(f, name))

    @r.delete("/webhooks/{name}", tags=["webhooks"], summary="Delete a webhook and what it was sent")
    async def remove_webhook(ctx: HttpContext, name: str):
        await managing(ctx).outgoing.delete(name)
        return no_content()

    @r.post("/webhooks/{name}/secret", tags=["webhooks"], request_model=NewSecret, summary="Make a new signing secret")
    async def change_secret(ctx: HttpContext, name: str, payload: NewSecret):
        f, secret = managing(ctx), new_secret()
        await find(f, name)
        return {"secret": secret, "old_until": await f.outgoing.replace_secret(name, secret, overlap=payload.keep_old)}

    @r.post("/webhooks/{name}/test", tags=["webhooks"], summary="Send it a test event")
    async def test_webhook(ctx: HttpContext, name: str):
        f = managing(ctx)
        await find(f, name)
        body = {"id": secrets.token_hex(13), "type": TEST, "time": now(), "data": {"hello": "world"}}
        return accepted({"id": await f.enqueue({"kind": "webhook", "target": name, "started_by": TEST, "event_type": TEST, "body": body})})
