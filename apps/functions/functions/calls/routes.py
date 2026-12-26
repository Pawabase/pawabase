"""``/functions/v1/{name}``: calling a function."""

from __future__ import annotations

from gatekit import current_context, principal_of, public, require_context, require_principal
from sillo import HttpContext, Router
from sillo.core.http.response import BaseResponse

from functions.calls.run import run
from functions.common.errors import refuse
from functions.container import service_of
from functions.definitions.service import find
from functions.runtime.protocol import HOP_HEADERS, Answer
from functions.store.database import Row

METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
MAX_BODY = 6 * 1024 * 1024


def check_access(ctx: HttpContext, function: Row) -> None:
    """The edge lets a call through without a key, because some functions are public; the others are refused here."""
    if function["access"] == "public":
        return
    require_context(ctx)
    if function["access"] == "user" and not current_context(ctx).is_service:
        principal = require_principal(ctx)
        if function["roles"] and not any(principal.has_role(role) for role in function["roles"]):
            raise refuse("You are not allowed to call this function.", "wrong_role", 403)


def headers_for(ctx: HttpContext) -> dict[str, str]:
    """The caller's headers, as the code gets them."""
    headers = {name: value for name, value in ctx.headers.items() if name not in HOP_HEADERS and name != "host"}
    context = current_context(ctx)
    if context is not None and context.is_service:
        headers.pop("apikey", None)  # a secret key opens the whole project: code that logs its headers must not have it
    return headers


def respond(answer: Answer) -> BaseResponse:
    kind = next((value for name, value in answer.headers if name == "content-type"), None)
    response = BaseResponse(body=answer.body, status_code=answer.status, content_type=kind)
    for name, value in answer.headers:
        if name != "content-type":
            response.set_header(name, value)
    return response


async def call(ctx: HttpContext, name: str, rest: str = ""):
    f = service_of(ctx)
    function = await find(f, name)
    check_access(ctx, function)
    body = await ctx.body
    if len(body) > MAX_BODY:
        raise refuse("A function takes at most 6 MB.", "too_large", 413)
    path = f"/{rest}" if rest else ""
    answer = await run(
        f,
        function,
        method=ctx.method,
        headers=headers_for(ctx),
        body=body,
        path=path,
        query=ctx.scope.get("query_string", b"").decode("latin-1"),
        principal=principal_of(ctx),
    )
    f.later(f.runs.record(name, answer, method=ctx.method, path=path or "/"))
    return respond(answer)


def register(r: Router) -> None:
    @public
    async def bare(ctx: HttpContext, name: str):
        return await call(ctx, name)

    @public
    async def deeper(ctx: HttpContext, name: str, rest: str):
        return await call(ctx, name, rest)

    r.route("/{name}", methods=METHODS, handler=bare, exclude_from_schema=True)
    r.route("/{name}/{rest:path}", methods=METHODS, handler=deeper, exclude_from_schema=True)
