"""``/functions/v1/<name>`` calls a function; ``/functions/v1/manage`` is Studio's: write, deploy, try, and read what happened."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any, Literal

from gatekit import current_context, manage, principal_of, public, require_context, require_principal
from gatekit.errors import PawabaseError
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, SilloApp, created, json, no_content
from sillo.core.http.response import BaseResponse

from functions.deploy.build import BuildFailed, Built, build
from functions.history import span_of
from functions.runtime.protocol import HOP_HEADERS as HOP, Answer
from functions.service import Functions, service_of

NAME = r"^[a-z][a-z0-9-]{0,62}$"
VALUE_NAME = r"^[A-Z][A-Z0-9_]{0,63}$"
#: Names that are this service's own addresses.
TAKEN = {"manage"}
MAX_BODY = 6 * 1024 * 1024
METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
Access = Literal["key", "user", "public"]
STARTER = """export default async (request, { env, user }) => {
  const { name = "world" } = request.method === "POST" ? await request.json() : {};
  console.log("Saying hello to", name);

  return Response.json({ message: `Hello, ${name}` });
};
"""


class NewFunction(BaseModel):
    name: str = Field(pattern=NAME)
    source: str = STARTER
    access: Access = "key"


class Change(BaseModel):
    source: str | None = None
    #: Versions to use instead of the ones it has: ``{"zod": "3.23.8"}``, or ``latest``. Deploys again.
    packages: dict[str, str] | None = None
    access: Access | None = None
    #: With ``access: user``: only people with one of these roles.
    roles: list[str] | None = Field(default=None, max_length=50)
    #: Whether the code gets ``admin`` (the project's data past every policy) and ``sql``.
    admin: bool | None = None
    sql: bool | None = None


class Try(BaseModel):
    #: Code to run instead of what is deployed.
    source: str | None = None
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "POST"
    path: str = Field(default="", max_length=2000)
    headers: dict[str, str] = Field(default_factory=dict)
    body: str = ""


class Value(BaseModel):
    value: str = Field(max_length=32_000)


async def built(f: Functions, source: str, before: dict[str, Any] | None = None, chosen: dict[str, str] | None = None) -> Built:
    """Build *source* with the package versions the function had *before*, except those *chosen* now."""
    before = before or {"packages": {}, "lock": {}}
    try:
        return await build(source, f.settings, f.packages, pins={**before["packages"], **(chosen or {})}, lock=before["lock"])
    except BuildFailed as exc:
        raise PawabaseError(str(exc), status=422, code="build_failed", details=exc.problems) from exc


async def found(f: Functions, name: str) -> dict[str, Any]:
    function = await f.store.function(name)
    if function is None:
        raise PawabaseError(f"There is no function called {name}.", status=404, code="not_found")
    return function


async def deployed_before(f: Functions, name: str, version: int) -> dict[str, Any]:
    await found(f, name)
    old = await f.store.version(name, version)
    if old is None:
        raise PawabaseError(f"Version {version} of {name} is not kept.", status=404, code="not_found")
    return old


def shown(function: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in function.items() if key not in ("code", "lock")}


def register(r: Router) -> None:
    @r.get("/functions", tags=["functions"], summary="Functions, with their last day's calls")
    async def listed(ctx: HttpContext):
        manage(ctx)
        f = service_of(ctx)
        return {"data": await f.store.functions(), "ready": await f.runtime.ready()}

    @r.post("/functions", tags=["functions"], request_model=NewFunction, summary="Make a function and deploy it")
    async def make(ctx: HttpContext, payload: NewFunction):
        manage(ctx)
        f = service_of(ctx)
        made = await built(f, payload.source)
        if payload.name in TAKEN or not await f.store.create(payload.name, payload.source, made.code, made.packages, made.lock, payload.access):
            raise PawabaseError(f"The name {payload.name} is taken.", status=409, code="taken")
        return created(shown(await found(f, payload.name)))

    @r.get("/functions/{name}", tags=["functions"], summary="One function with its code")
    async def one(ctx: HttpContext, name: str):
        manage(ctx)
        return shown(await found(service_of(ctx), name))

    @r.patch("/functions/{name}", tags=["functions"], request_model=Change, summary="Deploy new code, or change who may call it")
    async def change(ctx: HttpContext, name: str, payload: Change):
        manage(ctx)
        f = service_of(ctx)
        before = await found(f, name)
        if payload.source is not None or payload.packages:
            source = before["source"] if payload.source is None else payload.source
            made = await built(f, source, before, payload.packages)
            await f.store.deploy(name, source, made.code, made.packages, made.lock)
        await f.store.allow(name, payload.model_dump(include={"access", "roles", "admin", "sql"}, exclude_none=True))
        return shown(await found(f, name))

    @r.delete("/functions/{name}", tags=["functions"], summary="Delete a function and its history")
    async def remove(ctx: HttpContext, name: str):
        manage(ctx)
        f = service_of(ctx)
        await found(f, name)
        await f.store.delete(name)
        return no_content()

    @r.post("/functions/{name}/try", tags=["functions"], request_model=Try, summary="Run it once, deployed or not, and see what it logs")
    async def attempt(ctx: HttpContext, name: str, payload: Try):
        manage(ctx)
        f = service_of(ctx)
        function = await found(f, name)
        code = function["code"] if payload.source is None else (await built(f, payload.source, function)).code
        path, _, query = payload.path.lstrip("/").partition("?")
        headers = {key.lower(): value for key, value in payload.headers.items()}
        if payload.body:
            headers.setdefault("content-type", "application/json")
        body = b"" if payload.method == "GET" else payload.body.encode()
        answer = await f.run(function, code=code, method=payload.method, headers=headers, body=body, path=f"/{path}" if path else "", query=query)
        return {"status": answer.status, "headers": dict(answer.headers), "body": answer.body[:200_000].decode("utf-8", "replace"),
                "logs": answer.logs, "failed": answer.failed, "ms": round(answer.ms, 1)}  # fmt: skip

    @r.get("/functions/{name}/timeline", tags=["functions"], summary="How many ran and failed over the last `hours`, and how long they took")
    async def over_time(ctx: HttpContext, name: str):
        manage(ctx)
        f = service_of(ctx)
        await found(f, name)
        return await f.store.over_time(name, *span_of(ctx))

    @r.get("/functions/{name}/versions", tags=["functions"], summary="Its latest deploys")
    async def versions(ctx: HttpContext, name: str):
        manage(ctx)
        f = service_of(ctx)
        await found(f, name)
        return {"data": await f.store.versions(name)}

    @r.get("/functions/{name}/versions/{version:int}", tags=["functions"], summary="One deploy with its code")
    async def version(ctx: HttpContext, name: str, version: int):
        manage(ctx)
        return shown(await deployed_before(service_of(ctx), name, version))

    @r.post("/functions/{name}/versions/{version:int}/restore", tags=["functions"], summary="Deploy an earlier version again, as the next one")
    async def restore(ctx: HttpContext, name: str, version: int):
        manage(ctx)
        f = service_of(ctx)
        old = await deployed_before(f, name, version)
        await f.store.deploy(name, old["source"], old["code"], old["packages"], old["lock"], back_to=version)
        return shown(await found(f, name))

    @r.get("/functions/{name}/runs", tags=["functions"], summary="Its latest runs, with what they logged")
    async def runs(ctx: HttpContext, name: str):
        manage(ctx)
        query, f = ctx.query_params, service_of(ctx)
        await found(f, name)
        limit = min(200, max(1, int(query["limit"]))) if str(query.get("limit") or "").isdigit() else 50
        return {"data": await f.store.runs(name, failed={"failed": True, "ok": False}.get(query.get("result") or ""), limit=limit)}

    @r.get("/function-values", tags=["functions"], summary="The names of the values functions are given")
    async def values(ctx: HttpContext):
        manage(ctx)
        return {"data": await service_of(ctx).store.value_names()}

    @r.put("/function-values/{name}", tags=["functions"], request_model=Value, summary="Set a value. It is sealed, and never shown again")
    async def set_value(ctx: HttpContext, name: str, payload: Value):
        manage(ctx)
        if not re.match(VALUE_NAME, name) or name.startswith("PAWABASE_"):
            raise PawabaseError("A name is capital letters, digits and _, and does not begin with PAWABASE_.", status=422, code="invalid_name")
        await service_of(ctx).store.set_value(name, payload.value)
        return no_content()

    @r.delete("/function-values/{name}", tags=["functions"], summary="Remove a value")
    async def delete_value(ctx: HttpContext, name: str):
        manage(ctx)
        await service_of(ctx).store.delete_value(name)
        return no_content()


def allowed(ctx: HttpContext, function: dict[str, Any]) -> None:
    """The edge lets a call through without a key, because some functions are public; the others are refused here."""
    if function["access"] == "public":
        return
    require_context(ctx)
    if function["access"] == "user" and not current_context(ctx).is_service:
        person = require_principal(ctx)
        if function["roles"] and not any(person.has_role(role) for role in function["roles"]):
            raise PawabaseError("You are not allowed to call this function.", status=403, code="wrong_role")


def respond(answer: Answer) -> BaseResponse:
    kind = next((value for name, value in answer.headers if name == "content-type"), None)
    response = BaseResponse(body=answer.body, status_code=answer.status, content_type=kind)
    for name, value in answer.headers:
        if name != "content-type":
            response.set_header(name, value)
    return response


async def call(ctx: HttpContext, name: str, rest: str = ""):
    f = service_of(ctx)
    function = await found(f, name)
    allowed(ctx, function)
    body = await ctx.body
    if len(body) > MAX_BODY:
        return json({"error": "too_large", "message": "A function takes at most 6 MB."}, status_code=413)
    headers = {k: v for k, v in ctx.headers.items() if k not in HOP and k != "host"}
    if (current_context(ctx) is not None) and current_context(ctx).is_service:
        headers.pop("apikey", None)  # a secret key opens the whole project: code that logs its headers must not have it
    path = f"/{rest}" if rest else ""
    query = ctx.scope.get("query_string", b"").decode("latin-1")
    answer = await f.run(function, method=ctx.method, headers=headers, body=body, path=path, query=query, principal=principal_of(ctx))
    f.later(f.store.record(name, ctx.method, path or "/", answer.status, answer.failed, answer.ms, answer.logs))
    return respond(answer)


def mount(app: SilloApp, *more: Callable[[Router], None]) -> None:
    managed = Router(prefix="/functions/v1/manage")
    for registering in (register, *more):
        registering(managed)
    app.mount_router(managed)

    @public
    async def bare(ctx: HttpContext, name: str):
        return await call(ctx, name)

    @public
    async def deeper(ctx: HttpContext, name: str, rest: str):
        return await call(ctx, name, rest)

    called = Router(prefix="/functions/v1")
    called.route("/{name}", methods=METHODS, handler=bare, exclude_from_schema=True)
    called.route("/{name}/{rest:path}", methods=METHODS, handler=deeper, exclude_from_schema=True)
    app.mount_router(called)


