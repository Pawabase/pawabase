"""``/bridge``: a running function's way into the project (the second argument it gets, runner/src/context.js).

Each call has a word of its own that stops working when the call ends, and what that word opens is decided here: the code never holds a key, a
password or the caller's token for longer than the caller sent it. The gateway does not serve these addresses, only this machine reaches them.
"""

from __future__ import annotations

import json
import re
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

import httpx
from gatekit import CAUSE_HEADER, Principal, manage
from gatekit.errors import PawabaseError
from gatekit.principal import policy_auth
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, SilloApp
from sillo.core.http.response import BaseResponse

if TYPE_CHECKING:
    from functions.service import Functions

#: The project's API as the gateway divides it. What manages the project (tables, keys, settings) is not a function's to change.
SERVICES = (
    ("/rest/v1/", "http://tablo:29653"), ("/auth/v1/", "http://idhub:38471"), ("/storage/v1/", "http://storage_api:35219"),
    ("/realtime/v1/", "http://realtime:41827"), ("/push/v1/", "http://realtime:41827"), ("/mail/v1/", "http://mail:33917"),
)  # fmt: skip
SQL = "http://tablo:29653/internal/v1/sql"
#: The one part of managing an app's own code often does: its users.
USERS = "/auth/v1/manage/users"
EVENT_TYPE = re.compile(r"^[a-z][a-zA-Z0-9_-]*(\.[a-zA-Z0-9_-]+)*$")
KEEP = 30 * 24 * 3600
MAX_CACHED = 256 * 1024
MAX_WAITING = 10_000
PASSED = ("content-type", "accept", "prefer", "range", "idempotency-key", "x-request-id", "x-upsert", "if-match", "if-none-match", "cache-control", "content-disposition")
DROPPED = {"connection", "keep-alive", "transfer-encoding", "content-length", "content-encoding", "date", "server"}


@dataclass
class Call:
    """One running call, and what it may do."""

    function: str
    principal: Principal | None = None
    #: The caller's own ``Authorization`` header.
    authorization: str = ""
    admin: bool = False
    sql: bool = False
    #: How many functions set each other off before this one.
    depth: int = 0
    word: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    #: Goes with what the call changes, so the events of that are known to be its doing.
    cause: str = field(default_factory=lambda: secrets.token_hex(12))


class Calls:
    """The calls running now, and what recent ones caused."""

    def __init__(self) -> None:
        self.running: dict[str, Call] = {}
        #: By the word that went with a change: how deep the call was, and whose it was.
        self.causes: OrderedDict[str, tuple[int, str]] = OrderedDict()

    def of(self, ctx: HttpContext) -> Call:
        call = self.running.get(ctx.headers.get("x-call") or "")
        if call is None:
            raise PawabaseError("This call is over.", status=401, code="call_over")
        return call

    def caused(self, call: Call) -> dict[str, str]:
        """The header for a request that may change something."""
        self.causes[call.cause] = (call.depth, call.function)
        self.causes.move_to_end(call.cause)
        while len(self.causes) > 20_000:
            self.causes.popitem(last=False)
        return {CAUSE_HEADER: call.cause}

    def behind(self, event: dict[str, Any]) -> tuple[int, str | None]:
        """The depth of what *event* starts, and the function that caused it: 0 and nobody unless one did."""
        depth, function = self.causes.get(event.get("cause") or "", (-1, None))
        return depth + 1, function


class Can(BaseModel):
    policy: str = Field(max_length=200)
    record: dict[str, Any] | None = None


class Sql(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)
    params: list[Any] = Field(default_factory=list)


class Cache(BaseModel):
    do: Literal["get", "set", "delete", "increment"]
    key: str = Field(min_length=1, max_length=500)
    value: Any = None
    by: int = 1
    ttl: int | None = Field(default=None, ge=1, le=KEEP)


class Emit(BaseModel):
    type: str = Field(max_length=128)
    data: Any = None


class Queue(BaseModel):
    name: str
    data: Any = None
    delay: float = Field(default=0, ge=0, le=KEEP)


def off(what: str) -> PawabaseError:
    return PawabaseError(f"{what} is off for this function. Turn it on in the function's settings.", status=403, code="not_allowed")


def service_for(path: str, *, admin: bool) -> str:
    """Where *path* of the project's API is served. Refuses what a function may not reach."""
    base = next((address for prefix, address in SERVICES if path.startswith(prefix)), None)
    parts = path.split("/")
    managing = "manage" in parts and not (admin and (path == USERS or path.startswith(USERS + "/")))
    if base is None or managing or ".." in parts or "." in parts:
        raise PawabaseError(f"A function cannot use {path}.", status=403, code="not_allowed")
    return base


async def forward(f: Functions, ctx: HttpContext, path: str, *, admin: bool) -> BaseResponse:
    call = f.calls.of(ctx)
    if admin and not call.admin:
        raise off("admin")
    path = "/" + path
    base = service_for(path, admin=admin)
    headers = {name: ctx.headers[name] for name in PASSED if name in ctx.headers}
    headers["apikey"] = f.settings.service_key if admin else f.settings.publishable_key
    if not admin and call.authorization:
        headers["authorization"] = call.authorization
    if ctx.method not in ("GET", "HEAD"):
        headers |= f.calls.caused(call)
    query = ctx.scope.get("query_string", b"").decode("latin-1")
    try:
        reply = await f.http.request(ctx.method, base + path + (f"?{query}" if query else ""), content=await ctx.body, headers=headers)
    except httpx.HTTPError as exc:
        raise PawabaseError(f"{path.split('/')[1]} could not be reached.", status=502, code="unreachable") from exc
    answer = BaseResponse(body=reply.content, status_code=reply.status_code, content_type=reply.headers.get("content-type"))
    for name, value in reply.headers.items():
        if name not in DROPPED and name != "content-type":
            answer.set_header(name, value)
    return answer


def moment(text: str | None) -> str:
    """An ISO time as the store writes them; an hour ago when there is none."""
    at = datetime.fromisoformat(text) if text else datetime.now(UTC) - timedelta(hours=1)
    return at.astimezone(UTC).isoformat(timespec="milliseconds")


def mount(app: SilloApp, f: Functions) -> None:
    r = Router(prefix="/bridge")

    async def caller(ctx: HttpContext, path: str):
        return await forward(f, ctx, path, admin=False)

    async def admin(ctx: HttpContext, path: str):
        return await forward(f, ctx, path, admin=True)

    async def copy(ctx: HttpContext):
        """What a backup of the project keeps of this service (functions/copy.py). The gateway does not lead here."""
        manage(ctx)
        if ctx.method == "PUT":
            await f.store.put_back(json.loads(await ctx.body))
            f.worker.wake.set()
            return {"ok": True}
        return await f.store.copy()

    async def summary(ctx: HttpContext):
        """How the functions, the queued work and the webhooks are doing, for the overview, alarms and advice (control)."""
        manage(ctx)
        query = ctx.query_params
        since, start = (moment(query.get(name) or query.get("since")) for name in ("since", "start"))
        return await f.store.summary(since, start, max(60, int(query.get("step") or 3600)))

    internal = Router(prefix="/internal/v1")
    internal.route("/summary", methods=["GET"], handler=summary, exclude_from_schema=True)
    internal.route("/copy", methods=["GET", "PUT"], handler=copy, exclude_from_schema=True)
    app.mount_router(internal)

    methods = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"]
    r.route("/caller/{path:path}", methods=methods, handler=caller, exclude_from_schema=True)
    r.route("/admin/{path:path}", methods=methods, handler=admin, exclude_from_schema=True)

    @r.post("/can", request_model=Can, exclude_from_schema=True)
    async def can(ctx: HttpContext, payload: Can):
        """Whether a policy lets the caller do something, decided here with the same engine the data API uses."""
        call = f.calls.of(ctx)
        context = {"auth": policy_auth(call.principal), "credential": {"role": "anon", "is_service": False, "scopes": [], "key_id": None},
                   "request": {}, "record": payload.record, "input": payload.record}  # fmt: skip
        return {"allowed": bool(await (await f.kit.engine()).check(payload.policy, context))}

    @r.post("/sql", request_model=Sql, exclude_from_schema=True)
    async def sql(ctx: HttpContext, payload: Sql):
        """SQL runs as the database role that Studio's SQL editor has: the project's own tables, nothing of the platform's."""
        call = f.calls.of(ctx)
        if not call.sql:
            raise off("sql")
        reply = await f.http.post(SQL, json={"sql": payload.text, "params": payload.params, "write": True}, headers={"apikey": f.settings.service_key, **f.calls.caused(call)})
        said = reply.json()
        if reply.is_error:
            raise PawabaseError(problem(said), status=reply.status_code if reply.status_code < 500 else 502, code="sql_failed")
        return {"rows": said["rows"], "count": said["row_count"]}

    @r.post("/cache", request_model=Cache, exclude_from_schema=True)
    async def cache(ctx: HttpContext, payload: Cache):
        f.calls.of(ctx)
        if f.redis is None:
            raise PawabaseError("This project has no cache.", status=503, code="no_cache")
        key = f"functions:cache:{payload.key}"
        if payload.do == "get":
            held = await f.redis.get(key)
            return {"value": None if held is None else json.loads(held)}
        if payload.do == "delete":
            await f.redis.delete(key)
        elif payload.do == "set":
            text = json.dumps(payload.value)
            if len(text) > MAX_CACHED:
                raise PawabaseError("The cache takes values of up to 256 KB.", status=413, code="too_large")
            await f.redis.set(key, text, ex=payload.ttl or KEEP)
        else:
            async with f.redis.pipeline(transaction=True) as together:
                together.incrby(key, payload.by)
                together.expire(key, payload.ttl or KEEP, nx=True)  # counted from the first one, so "5 a minute" is a minute long
                return {"value": (await together.execute())[0]}
        return {"value": payload.value}

    @r.post("/emit", request_model=Emit, exclude_from_schema=True)
    async def emit(ctx: HttpContext, payload: Emit):
        call = f.calls.of(ctx)
        if not EVENT_TYPE.match(payload.type):
            raise PawabaseError('An event is named like "order.paid".', status=422, code="invalid_event")
        actor = call.principal.email or call.principal.identity if call.principal else None
        event = f.events.make(payload.type, payload.data, actor=actor) | {"cause": f.calls.caused(call)[CAUSE_HEADER]}
        await f.publish(event)
        return {"id": event["id"]}

    @r.post("/queue", request_model=Queue, exclude_from_schema=True)
    async def queue(ctx: HttpContext, payload: Queue):
        """Run a function later, on its own: the caller does not wait for it."""
        call = f.calls.of(ctx)
        if await f.store.function(payload.name) is None:
            raise PawabaseError(f"There is no function called {payload.name}.", status=404, code="not_found")
        if await f.store.waiting() >= MAX_WAITING:
            raise PawabaseError(f"{MAX_WAITING} runs are waiting already.", status=429, code="queue_full")
        job = {"kind": "function", "target": payload.name, "started_by": "queue", "body": payload.data, "depth": call.depth, "due": time.time() + payload.delay}
        return {"id": await f.enqueue(job)}

    app.mount_router(r)


def problem(said: Any) -> str:
    """What a service says went wrong, in whichever of the usual shapes."""
    if isinstance(said, dict):
        error = said.get("error")
        said = (error.get("message") if isinstance(error, dict) else None) or said.get("message") or said.get("detail") or error or said
    return said if isinstance(said, str) else json.dumps(said)
