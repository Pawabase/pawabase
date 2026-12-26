"""``POST /webhooks/v1/{name}`` takes a message from another service; ``/webhooks/v1/manage`` is Studio's, for both ways."""

from __future__ import annotations

import base64
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlsplit

from gatekit import manage, public
from gatekit.errors import PawabaseError
from pydantic import BaseModel, Field, model_validator
from sillo import HttpContext, Router, SilloApp, accepted, created, json, no_content

from functions.automation import PATTERN, limit_of, told
from functions.bridge import MAX_WAITING
from functions.runtime import HOP
from functions.service import Functions, service_of
from functions.webhooks.verify import CHECKS, UNSIGNED, Refused, contents

NAME = r"^[a-z0-9][a-z0-9-]{0,62}$"
HEADER = re.compile(r"^[A-Za-z0-9-]{1,100}$")
#: Set by the sender of a message, not by the person who adds headers to it.
OURS = {"host", "content-length", "content-type", "user-agent", "webhook-id", "webhook-timestamp", "webhook-signature"} | HOP
MAX_BODY = 1024 * 1024
Kind = Literal["stripe", "paystack", "github", "shopify", "slack", "standard", "hmac", "token", "none"]


class NewWebhook(BaseModel):
    name: str = Field(pattern=NAME)
    url: str = Field(max_length=2000)
    events: list[str] = Field(min_length=1, max_length=50)
    #: Sent along with every message, such as the key the other side asks for. Never shown again.
    headers: dict[str, str] = Field(default_factory=dict, max_length=20)
    enabled: bool = True


class ChangeWebhook(BaseModel):
    url: str | None = Field(default=None, max_length=2000)
    events: list[str] | None = Field(default=None, min_length=1, max_length=50)
    #: Replaces all of them.
    headers: dict[str, str] | None = Field(default=None, max_length=20)
    enabled: bool | None = None


class NewSecret(BaseModel):
    #: Sign with the old secret as well for a day, so the other side can change over.
    keep_old: bool = True


class Retry(BaseModel):
    hours: int = Field(default=24, ge=1, le=24 * 30)


class Options(BaseModel):
    """What ``hmac`` and ``token`` need to know; the services known by name need none of it."""

    header: str = Field(default="", max_length=100)
    algorithm: Literal["sha256", "sha512", "sha1"] = "sha256"
    encoding: Literal["hex", "base64"] = "hex"
    #: What stands before the signature, such as ``sha256=``.
    prefix: str = Field(default="", max_length=20)
    #: The header with the message's own id, to notice one that comes twice.
    id_header: str = Field(default="", max_length=100)


class ChangeSource(BaseModel):
    kind: Kind | None = None
    #: What the sender signs with. Never shown again.
    secret: str | None = Field(default=None, max_length=1000)
    options: Options | None = None
    #: The function that is run with each message. Without one they are only kept.
    function: str | None = Field(default=None, max_length=63)
    enabled: bool | None = None


class NewSource(ChangeSource):
    name: str = Field(pattern=NAME)
    kind: Kind = "standard"
    options: Options = Field(default_factory=Options)
    enabled: bool = True

    @model_validator(mode="after")
    def _whole(self) -> NewSource:
        if self.name == "manage":
            raise ValueError("that name is taken")
        return self


def new_secret() -> str:
    return "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()


def refuse(message: str, code: str, status: int = 422) -> PawabaseError:
    return PawabaseError(message, status=status, code=code)


def checked(url: str | None, events: list[str] | None, headers: dict[str, str] | None) -> None:
    if url is not None:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise refuse("The address has to begin with https:// or http://.", "invalid_url")
    if wrong := next((event for event in events or [] if not re.match(PATTERN, event)), None):
        raise refuse(f'"{wrong}" is not an event. They look like orders.created or orders.*.', "invalid_event")
    for name, value in (headers or {}).items():
        if not HEADER.match(name) or name.lower() in OURS or not value.isascii() or not value.isprintable():
            raise refuse(f"The header {name} cannot be sent.", "invalid_header")


async def fits(f: Functions, kind: str, options: dict[str, Any], function: str | None, *, secret: bool) -> None:
    if kind in ("hmac", "token") and not HEADER.match(options["header"]):
        raise refuse(f"Say which header the {'signature' if kind == 'hmac' else 'token'} is in.", "header_needed")
    if options["id_header"] and not HEADER.match(options["id_header"]):
        raise refuse("The header with the message's id is not a header name.", "invalid_header")
    if kind not in UNSIGNED and not secret:
        raise refuse("Give the secret the sender signs with.", "secret_needed")
    if function and await f.store.function(function) is None:
        raise refuse(f"There is no function called {function}.", "no_function")


def shown(row: dict[str, Any]) -> dict[str, Any]:
    hidden = {"sealed", "old_sealed", "headers", "failures", "body"}
    return {key: value for key, value in row.items() if key not in hidden}


def register(r: Router) -> None:
    async def webhook_of(f: Functions, name: str) -> dict[str, Any]:
        if (row := await f.webhooks.one(name)) is None:
            raise refuse(f"There is no webhook called {name}.", "not_found", 404)
        return row

    async def source_of(f: Functions, name: str) -> dict[str, Any]:
        if (row := await f.webhooks.source(name)) is None:
            raise refuse(f"No webhook called {name} is received here.", "not_found", 404)
        return row

    def outgoing(f: Functions, row: dict[str, Any]) -> dict[str, Any]:
        return {**shown(row), "headers": sorted(f.webhooks.headers(row))}  # the names only

    def incoming(f: Functions, row: dict[str, Any]) -> dict[str, Any]:
        return {**shown(row), "has_secret": bool(f.store.open(row["sealed"])), "url": f"{(f.settings.project_url or 'http://localhost').rstrip('/')}/webhooks/v1/{row['name']}"}

    def before(ctx: HttpContext) -> int | None:
        said = str(ctx.query_params.get("before") or "")
        return int(said) if said.isdigit() else None

    # ── sent ──

    @r.get("/webhooks", tags=["webhooks"], summary="Addresses that are told about events, with their last day")
    async def webhooks(ctx: HttpContext):
        manage(ctx)
        f = service_of(ctx)
        return {"data": [outgoing(f, row) for row in await f.webhooks.all()]}

    @r.post("/webhooks", tags=["webhooks"], request_model=NewWebhook, summary="Tell an address about events. The signing secret is only shown here")
    async def new_webhook(ctx: HttpContext, payload: NewWebhook):
        manage(ctx)
        f, secret = service_of(ctx), new_secret()
        checked(payload.url, payload.events, payload.headers)
        if not await f.webhooks.add(payload.name, payload.url, payload.events, secret, payload.headers, payload.enabled):
            raise refuse(f"The name {payload.name} is taken.", "taken", 409)
        return created({**outgoing(f, await webhook_of(f, payload.name)), "secret": secret})

    @r.get("/webhooks/{name}", tags=["webhooks"], summary="One webhook")
    async def one_webhook(ctx: HttpContext, name: str):
        manage(ctx)
        f = service_of(ctx)
        return outgoing(f, await webhook_of(f, name))

    @r.patch("/webhooks/{name}", tags=["webhooks"], request_model=ChangeWebhook, summary="Change a webhook, or turn it on or off")
    async def change_webhook(ctx: HttpContext, name: str, payload: ChangeWebhook):
        manage(ctx)
        f = service_of(ctx)
        await webhook_of(f, name)
        checked(payload.url, payload.events, payload.headers)
        await f.webhooks.change(name, payload.model_dump(exclude_none=True))
        return outgoing(f, await webhook_of(f, name))

    @r.delete("/webhooks/{name}", tags=["webhooks"], summary="Delete a webhook and what it was sent")
    async def remove_webhook(ctx: HttpContext, name: str):
        manage(ctx)
        await service_of(ctx).webhooks.delete(name)
        return no_content()

    @r.post("/webhooks/{name}/secret", tags=["webhooks"], request_model=NewSecret, summary="Make a new signing secret")
    async def change_secret(ctx: HttpContext, name: str, payload: NewSecret):
        manage(ctx)
        f, secret = service_of(ctx), new_secret()
        await webhook_of(f, name)
        return {"secret": secret, "old_until": await f.webhooks.new_secret(name, secret, overlap=payload.keep_old)}

    @r.post("/webhooks/{name}/test", tags=["webhooks"], summary="Send it a test event")
    async def test_webhook(ctx: HttpContext, name: str):
        manage(ctx)
        f = service_of(ctx)
        await webhook_of(f, name)
        body = {"id": secrets.token_hex(13), "type": "webhook.test", "time": datetime.now(UTC).isoformat(), "data": {"hello": "world"}}
        return accepted({"id": await f.enqueue({"kind": "webhook", "target": name, "started_by": "webhook.test", "event_type": "webhook.test", "body": body})})

    @r.post("/webhooks/{name}/retry", tags=["webhooks"], request_model=Retry, summary="Send everything that failed lately again")
    async def retry_all(ctx: HttpContext, name: str, payload: Retry):
        manage(ctx)
        f = service_of(ctx)
        await webhook_of(f, name)
        count = await f.webhooks.retry(name, (datetime.now(UTC) - timedelta(hours=payload.hours)).isoformat(timespec="milliseconds"))
        f.worker.wake.set()
        return accepted({"count": count})

    @r.get("/webhook-deliveries", tags=["webhooks"], summary="What was sent, newest first. `before` continues after the last id")
    async def deliveries(ctx: HttpContext):
        manage(ctx)
        query = ctx.query_params
        rows = await service_of(ctx).webhooks.deliveries(limit=limit_of(ctx), webhook=query.get("webhook") or None, state=query.get("state") or None, before=before(ctx))
        return {"data": [{key: value for key, value in told(row).items() if key != "body"} for row in rows]}

    @r.get("/webhook-deliveries/{id:int}", tags=["webhooks"], summary="One message with every try and what was answered")
    async def delivery(ctx: HttpContext, id: int):
        manage(ctx)
        if (row := await service_of(ctx).webhooks.delivery(id)) is None:
            raise refuse("There is no such message. Only the latest are kept.", "not_found", 404)
        return told(row)

    @r.post("/webhook-deliveries/{id:int}/again", tags=["webhooks"], summary="Send one again, with the same id")
    async def again(ctx: HttpContext, id: int):
        manage(ctx)
        f = service_of(ctx)
        if await f.webhooks.delivery(id) is None:
            raise refuse("There is no such message. Only the latest are kept.", "not_found", 404)
        if not await f.store.again(id):
            raise refuse("It is still waiting or being sent.", "not_finished", 409)
        f.worker.wake.set()
        return accepted({"id": id})

    # ── received ──

    @r.get("/incoming-webhooks", tags=["webhooks"], summary="Addresses other services send to, with their last day")
    async def sources(ctx: HttpContext):
        manage(ctx)
        f = service_of(ctx)
        return {"data": [incoming(f, row) for row in await f.webhooks.sources()]}

    @r.post("/incoming-webhooks", tags=["webhooks"], request_model=NewSource, summary="Make an address another service can send to. It needs its secret once it is on")
    async def new_source(ctx: HttpContext, payload: NewSource):
        manage(ctx)
        f, options = service_of(ctx), payload.options.model_dump()
        if await f.webhooks.source(payload.name) is not None:
            raise refuse(f"The name {payload.name} is taken.", "taken", 409)
        await fits(f, payload.kind, options, payload.function, secret=bool(payload.secret) or not payload.enabled)
        await f.webhooks.save_source(payload.name, payload.kind, payload.secret or "", options, payload.function or None, payload.enabled)
        return created(incoming(f, await source_of(f, payload.name)))

    @r.get("/incoming-webhooks/{name}", tags=["webhooks"], summary="One address")
    async def one_source(ctx: HttpContext, name: str):
        manage(ctx)
        f = service_of(ctx)
        return incoming(f, await source_of(f, name))

    @r.patch("/incoming-webhooks/{name}", tags=["webhooks"], request_model=ChangeSource, summary="Change who sends to it, its secret, or what it runs")
    async def change_source(ctx: HttpContext, name: str, payload: ChangeSource):
        manage(ctx)
        f = service_of(ctx)
        row = {**await source_of(f, name)}
        asked = payload.model_dump(exclude_unset=True)
        row |= {key: value for key, value in asked.items() if key in ("kind", "enabled") and value is not None}
        if payload.options is not None:
            row["options"] = payload.options.model_dump()
        if "function" in asked:
            row["function"] = asked["function"] or None
        if payload.enabled or "function" in asked or "kind" in asked or payload.options is not None:
            await fits(f, row["kind"], row["options"], asked.get("function"), secret=bool(payload.secret or f.store.open(row["sealed"])) or not row["enabled"])
        await f.webhooks.save_source(name, row["kind"], payload.secret or None, row["options"], row["function"], row["enabled"])
        return incoming(f, await source_of(f, name))

    @r.delete("/incoming-webhooks/{name}", tags=["webhooks"], summary="Delete an address and what it received")
    async def remove_source(ctx: HttpContext, name: str):
        manage(ctx)
        await service_of(ctx).webhooks.delete_source(name)
        return no_content()

    @r.get("/received-webhooks", tags=["webhooks"], summary="What came in, newest first, and how its function did")
    async def received(ctx: HttpContext):
        manage(ctx)
        query = ctx.query_params
        return {"data": await service_of(ctx).webhooks.received(limit=limit_of(ctx), source=query.get("source") or None, result=query.get("result") or None, before=before(ctx))}

    @r.get("/received-webhooks/{id:int}", tags=["webhooks"], summary="One message as it came")
    async def message(ctx: HttpContext, id: int):
        manage(ctx)
        if (row := await service_of(ctx).webhooks.message(id)) is None:
            raise refuse("There is no such message. Only the latest are kept.", "not_found", 404)
        return {key: value for key, value in row.items() if key != "raw"}

    @r.post("/received-webhooks/{id:int}/again", tags=["webhooks"], summary="Run its function with it again")
    async def run_again(ctx: HttpContext, id: int):
        manage(ctx)
        f = service_of(ctx)
        row = await f.webhooks.message(id)
        if row is None or row["refused"]:
            raise refuse("There is no such message, or it was refused.", "not_found", 404)
        if row["state"] in ("waiting", "running"):
            raise refuse("It is still waiting or running.", "not_finished", 409)
        source = await source_of(f, row["source"])
        if not source["function"]:
            raise refuse("Choose a function for this webhook first.", "no_function", 409)
        made = await f.webhooks.run_again(id, source["name"], source["function"])
        f.worker.wake.set()
        return accepted({"id": made})


async def receive(ctx: HttpContext, name: str):
    """Checked, written down, then answered: what the function does with it is never the sender's to wait for."""
    f = service_of(ctx)
    source = await f.webhooks.source(name)
    if source is None:
        raise refuse("Nothing is received at this address.", "not_found", 404)
    size = ctx.headers.get("content-length") or "0"
    body = await ctx.body if size.isdigit() and int(size) <= MAX_BODY else None
    if body is None or len(body) > MAX_BODY:
        return json({"error": "too_large", "message": "A webhook takes at most 1 MB."}, status_code=413)
    if not source["enabled"]:  # most senders keep it and try again, so nothing is lost while this is off
        return json({"error": "off", "message": "This webhook is turned off for now."}, status_code=503, headers={"retry-after": "3600"})
    headers = {key.lower(): value for key, value in ctx.headers.items()}
    data = contents(body, headers)
    try:
        message = CHECKS[source["kind"]](f.store.open(source["sealed"]), source["options"], headers, body, data)
    except Refused as exc:
        await f.webhooks.refuse(name, str(exc))
        raise refuse("The signature of this message was not accepted.", "refused", 401) from exc
    if message.answer is not None:
        return message.answer
    if source["function"] and await f.store.waiting() >= MAX_WAITING:
        return json({"error": "busy", "message": "Too much is waiting. Send it again later."}, status_code=503, headers={"retry-after": "60"})
    hidden = HOP | {"host", "cookie", "apikey", "authorization", *([source["options"]["header"].lower()] if source["kind"] == "token" else [])}
    kept = {key: value for key, value in headers.items() if key not in hidden and not key.startswith(("x-pb-", "x-forwarded-", "x-real-"))}
    if await f.webhooks.take(source, key=message.id, type_=message.type, headers=kept, body=body) is not None:
        f.worker.wake.set()
    return {"received": True}


def mount(app: SilloApp) -> None:
    managed = Router(prefix="/webhooks/v1/manage")
    register(managed)
    app.mount_router(managed)
    r = Router(prefix="/webhooks/v1")
    r.route("/{name}", methods=["POST"], handler=public(receive), exclude_from_schema=True)
    app.mount_router(r)
