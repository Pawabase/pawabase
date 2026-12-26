"""The other services a function reaches through the bridge, with the caller's rights or, when it may, the project's own."""

from __future__ import annotations

import json
from typing import Any

import httpx
from gatekit.errors import PawabaseError
from sillo import HttpContext
from sillo.core.http.response import BaseResponse

from functions.bridge.models import Sql
from functions.calls.running import Call
from functions.common.errors import refuse
from functions.container import Functions

#: The project's API as the gateway divides it. What manages the project (tables, keys, settings) is not a function's to change.
SERVICES = {
    "/rest/v1/": "http://tablo:29653",
    "/auth/v1/": "http://idhub:38471",
    "/storage/v1/": "http://storage_api:35219",
    "/realtime/v1/": "http://realtime:41827",
    "/push/v1/": "http://realtime:41827",
    "/mail/v1/": "http://mail:33917",
}
SQL = "http://tablo:29653/internal/v1/sql"
#: The one part of managing an app's own code often does: its users.
USERS = "/auth/v1/manage/users"
#: Headers that are passed on, and headers of the answer that are not.
PASSED = (
    "content-type", "accept", "prefer", "range", "idempotency-key", "x-request-id", "x-upsert", "if-match", "if-none-match",
    "cache-control", "content-disposition",
)  # fmt: skip
DROPPED = {"connection", "keep-alive", "transfer-encoding", "content-length", "content-encoding", "content-type", "date", "server"}


def not_allowed(message: str) -> PawabaseError:
    return refuse(message, "not_allowed", 403)


def turned_off(what: str) -> PawabaseError:
    return not_allowed(f"{what} is off for this function. Turn it on in the function's settings.")


def service_for(path: str, *, admin: bool) -> str:
    """Where *path* of the project's API is served. Refuses what a function may not reach."""
    base = next((address for prefix, address in SERVICES.items() if path.startswith(prefix)), None)
    parts = path.split("/")
    is_users = path == USERS or path.startswith(USERS + "/")
    managing = "manage" in parts and not (admin and is_users)
    if base is None or managing or ".." in parts or "." in parts:
        raise not_allowed(f"A function cannot use {path}.")
    return base


async def forward(f: Functions, ctx: HttpContext, path: str, *, admin: bool) -> BaseResponse:
    """Pass a request on, as whoever called the function or, with *admin*, past every policy."""
    call = f.calls.of(ctx)
    if admin and not call.admin:
        raise turned_off("admin")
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
        url = base + path + (f"?{query}" if query else "")
        reply = await f.http.request(ctx.method, url, content=await ctx.body, headers=headers)
    except httpx.HTTPError as exc:
        raise refuse(f"{path.split('/')[1]} could not be reached.", "unreachable", 502) from exc
    answer = BaseResponse(body=reply.content, status_code=reply.status_code, content_type=reply.headers.get("content-type"))
    for name, value in reply.headers.items():
        if name not in DROPPED:
            answer.set_header(name, value)
    return answer


async def query(f: Functions, call: Call, asked: Sql) -> dict[str, Any]:
    """SQL runs as the database role that Studio's SQL editor has: the project's own tables, nothing of the platform's."""
    if not call.sql:
        raise turned_off("sql")
    headers = {"apikey": f.settings.service_key, **f.calls.caused(call)}
    reply = await f.http.post(SQL, json={"sql": asked.text, "params": asked.params, "write": True}, headers=headers)
    said = reply.json()
    if reply.is_error:
        raise refuse(problem(said), "sql_failed", reply.status_code if reply.status_code < 500 else 502)
    return {"rows": said["rows"], "count": said["row_count"]}


def problem(said: Any) -> str:
    """What a service says went wrong, in whichever of the usual shapes."""
    if isinstance(said, dict):
        error = said.get("error")
        message = error.get("message") if isinstance(error, dict) else None
        said = message or said.get("message") or said.get("detail") or error or said
    return said if isinstance(said, str) else json.dumps(said)
