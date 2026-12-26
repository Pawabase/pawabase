"""``POST /webhooks/v1/{name}``: a message from another service.

Checked, written down, then answered: what the function does with it is never the sender's to wait for.
"""

from __future__ import annotations

from gatekit import public
from sillo import HttpContext, Router, json

from functions.common.errors import not_found, refuse
from functions.container import service_of
from functions.runtime.protocol import HOP_HEADERS
from functions.store.database import Row
from functions.webhooks.incoming.verify import CHECKS, Refused, contents

MAX_BODY = 1024 * 1024
#: Headers that are not written down: secrets, and what the way here added.
NOT_KEPT = HOP_HEADERS | {"host", "cookie", "apikey", "authorization"}
ADDED_ON_THE_WAY = ("x-pb-", "x-forwarded-", "x-real-")


def later(code: str, message: str, seconds: int):
    """Ask the sender to send it again. Most keep a message and do, so nothing is lost."""
    return json({"error": code, "message": message}, status_code=503, headers={"retry-after": str(seconds)})


async def read_body(ctx: HttpContext) -> bytes:
    said = ctx.headers.get("content-length") or "0"
    body = await ctx.body if said.isdigit() and int(said) <= MAX_BODY else None
    if body is None or len(body) > MAX_BODY:
        raise refuse("A webhook takes at most 1 MB.", "too_large", 413)
    return body


def kept_headers(source: Row, headers: dict[str, str]) -> dict[str, str]:
    hidden = NOT_KEPT | ({source["options"]["header"].lower()} if source["kind"] == "token" else set())
    return {name: value for name, value in headers.items() if name not in hidden and not name.startswith(ADDED_ON_THE_WAY)}


@public
async def receive(ctx: HttpContext, name: str):
    f = service_of(ctx)
    source = await f.incoming.source(name)
    if source is None:
        raise not_found("Nothing is received at this address.")
    body = await read_body(ctx)
    if not source["enabled"]:
        return later("off", "This webhook is turned off for now.", 3600)
    headers = {name.lower(): value for name, value in ctx.headers.items()}
    try:
        check = CHECKS[source["kind"]]
        message = check(f.incoming.secret(source), source["options"], headers, body, contents(body, headers))
    except Refused as exc:
        await f.incoming.refuse(name, str(exc))
        raise refuse("The signature of this message was not accepted.", "refused", 401) from exc
    if message.answer is not None:
        return message.answer
    if source["function"] and await f.is_full():
        return later("busy", "Too much is waiting. Send it again later.", 60)
    kept = kept_headers(source, headers)
    if await f.incoming.take(source, key=message.id, type_=message.type, headers=kept, body=body) is not None:
        f.worker.wake()
    return {"received": True}


def register(r: Router) -> None:
    r.route("/{name}", methods=["POST"], handler=receive, exclude_from_schema=True)
