"""``/bridge``: where a running function asks for things.

Each call has a word of its own that stops working when the call ends, and what that word opens is decided here: the code never holds a
key, a password or the caller's token for longer than the caller sent it. The gateway does not serve these addresses, only this machine
reaches them.
"""

from __future__ import annotations

import re
import time

from gatekit import CAUSE_HEADER
from gatekit.principal import policy_auth
from sillo import HttpContext, Router

from functions.bridge import cache as shared_cache
from functions.bridge.models import Cache, Can, Emit, Queue, Sql
from functions.bridge.services import forward, query
from functions.common.errors import no_function, refuse
from functions.container import service_of
from functions.events.names import EVENT_NAME

METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"]
#: Nobody is signed in and no key was used: a policy is only told of the caller.
NO_KEY = {"role": "anon", "is_service": False, "scopes": [], "key_id": None}


def register(r: Router) -> None:
    async def caller(ctx: HttpContext, path: str):
        return await forward(service_of(ctx), ctx, path, admin=False)

    async def admin(ctx: HttpContext, path: str):
        return await forward(service_of(ctx), ctx, path, admin=True)

    r.route("/caller/{path:path}", methods=METHODS, handler=caller, exclude_from_schema=True)
    r.route("/admin/{path:path}", methods=METHODS, handler=admin, exclude_from_schema=True)

    @r.post("/can", request_model=Can, exclude_from_schema=True)
    async def can(ctx: HttpContext, payload: Can):
        """Whether a policy lets the caller do something, decided here with the same engine the data API uses."""
        f = service_of(ctx)
        auth = policy_auth(f.calls.of(ctx).principal)
        context = {"auth": auth, "credential": NO_KEY, "request": {}, "record": payload.record, "input": payload.record}
        engine = await f.kit.engine()
        return {"allowed": bool(await engine.check(payload.policy, context))}

    @r.post("/sql", request_model=Sql, exclude_from_schema=True)
    async def sql(ctx: HttpContext, payload: Sql):
        f = service_of(ctx)
        return await query(f, f.calls.of(ctx), payload)

    @r.post("/cache", request_model=Cache, exclude_from_schema=True)
    async def cache(ctx: HttpContext, payload: Cache):
        f = service_of(ctx)
        f.calls.of(ctx)
        return {"value": await shared_cache.use(f.redis, payload)}

    @r.post("/emit", request_model=Emit, exclude_from_schema=True)
    async def emit(ctx: HttpContext, payload: Emit):
        f = service_of(ctx)
        call = f.calls.of(ctx)
        if not re.match(EVENT_NAME, payload.type):
            raise refuse('An event is named like "order.paid".', "invalid_event")
        actor = call.principal.email or call.principal.identity if call.principal else None
        event = f.bus.make(payload.type, payload.data, actor=actor) | {"cause": f.calls.caused(call)[CAUSE_HEADER]}
        await f.publish(event)
        return {"id": event["id"]}

    @r.post("/queue", request_model=Queue, exclude_from_schema=True)
    async def queue(ctx: HttpContext, payload: Queue):
        """Run a function later, on its own: the caller does not wait for it."""
        f = service_of(ctx)
        call = f.calls.of(ctx)
        if await f.definitions.get(payload.name) is None:
            raise no_function(payload.name)
        if await f.is_full():
            raise refuse(f"{f.settings.max_waiting} runs are waiting already.", "queue_full", 429)
        job = {
            "kind": "function",
            "target": payload.name,
            "started_by": "queue",
            "body": payload.data,
            "depth": call.depth,
            "due": time.time() + payload.delay,
        }
        return {"id": await f.enqueue(job)}
