"""``/functions/v1/manage/functions``: Studio's side of writing, deploying and trying functions, and reading how they did."""

from __future__ import annotations

from sillo import HttpContext, Router, created, no_content

from functions.common.query import limit_of, span_of
from functions.container import managing
from functions.definitions import service
from functions.definitions.models import Change, NewFunction, Try
from functions.store.database import Row

#: How much of an answer is shown when a function is tried.
SHOWN = 200_000


def view(function: Row) -> Row:
    return {key: value for key, value in function.items() if key not in ("code", "lock")}


def register(r: Router) -> None:
    @r.get("/functions", tags=["functions"], summary="Functions, with their last day's calls")
    async def listed(ctx: HttpContext):
        f = managing(ctx)
        return {"data": await f.definitions.all(), "ready": await f.runtime.ready()}

    @r.post("/functions", tags=["functions"], request_model=NewFunction, summary="Make a function and deploy it")
    async def make(ctx: HttpContext, payload: NewFunction):
        return created(view(await service.create(managing(ctx), payload)))

    @r.get("/functions/{name}", tags=["functions"], summary="One function with its code")
    async def one(ctx: HttpContext, name: str):
        return view(await service.find(managing(ctx), name))

    @r.patch("/functions/{name}", tags=["functions"], request_model=Change, summary="Deploy new code, or change who may call it")
    async def change(ctx: HttpContext, name: str, payload: Change):
        return view(await service.change(managing(ctx), name, payload))

    @r.delete("/functions/{name}", tags=["functions"], summary="Delete a function and its history")
    async def remove(ctx: HttpContext, name: str):
        await service.delete(managing(ctx), name)
        return no_content()

    @r.post("/functions/{name}/try", tags=["functions"], request_model=Try, summary="Run it once, deployed or not, and see what it logs")
    async def attempt(ctx: HttpContext, name: str, payload: Try):
        answer = await service.attempt(managing(ctx), name, payload)
        return {
            "status": answer.status,
            "headers": dict(answer.headers),
            "body": answer.body[:SHOWN].decode("utf-8", "replace"),
            "logs": answer.logs,
            "failed": answer.failed,
            "ms": round(answer.ms, 1),
        }

    # ── versions ──

    @r.get("/functions/{name}/versions", tags=["functions"], summary="Its latest deploys")
    async def versions(ctx: HttpContext, name: str):
        f = managing(ctx)
        await service.find(f, name)
        return {"data": await f.definitions.versions(name)}

    @r.get("/functions/{name}/versions/{version:int}", tags=["functions"], summary="One deploy with its code")
    async def version(ctx: HttpContext, name: str, version: int):
        return view(await service.find_version(managing(ctx), name, version))

    @r.post(
        "/functions/{name}/versions/{version:int}/restore", tags=["functions"], summary="Deploy an earlier version again, as the next one"
    )
    async def restore(ctx: HttpContext, name: str, version: int):
        return view(await service.restore(managing(ctx), name, version))

    # ── how it did ──

    @r.get(
        "/functions/{name}/timeline", tags=["functions"], summary="How many ran and failed over the last `hours`, and how long they took"
    )
    async def over_time(ctx: HttpContext, name: str):
        f = managing(ctx)
        await service.find(f, name)
        return await f.runs.timeline(name, *span_of(ctx))

    @r.get("/functions/{name}/runs", tags=["functions"], summary="Its latest runs, with what they logged")
    async def runs(ctx: HttpContext, name: str):
        f = managing(ctx)
        await service.find(f, name)
        failed = {"failed": True, "ok": False}.get(ctx.query_params.get("result") or "")
        return {"data": await f.runs.latest(name, failed=failed, limit=limit_of(ctx, 50, 200))}
