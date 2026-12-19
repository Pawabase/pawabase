"""The published API reference, and Studio's view of it."""

from __future__ import annotations

import json
import re
from typing import Any

from sillo import HttpContext, Router
from sillo.exceptions import HTTPException
from sillo.responses import BaseResponse

from nesto.container import nesto_of
from nesto.control.access import get_environment, open_environment
from nesto.control.apidocs import assistant, contracts, published
from nesto.control.apidocs.assemble import (
    assembled,
    environment_openapi,
    environment_state,
)

REST_PREFIX = "/rest/v1"
_held: dict[str, Any] = {}


def _headers(ctx: HttpContext) -> dict[str, str]:
    return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in ctx.scope["headers"]}


async def _public(n, env: str) -> tuple[dict[str, Any], dict[str, Any]]:
    found = await get_environment(n, env)
    settings = found.get("settings") or {}
    if not settings.get("public_docs"):
        raise HTTPException(status_code=404, detail="Not found")
    return found, settings


def _let_in(ctx: HttpContext, env: str, settings: dict[str, Any]) -> None:
    headers = _headers(ctx)
    published.unlock(settings, headers.get("x-docs-password"), env=env, address=headers.get("x-forwarded-for") or "")


async def _reference(n, env: str, settings: dict[str, Any], *, version: str = "v1", view: str = "readers") -> dict[str, Any]:
    state = await environment_state(n, env)
    prefix = f"/rest/{version}"
    document = await environment_openapi(n, env, version)
    chosen = settings
    if view == "all":
        options = dict(settings.get("api_docs") or {})
        options.update(sections=list(published.SECTIONS), hidden=[])
        chosen = {**settings, "api_docs": options}
    if "runtime" not in _held:
        _held["runtime"] = await assembled(n)
    found = published.reference(
        environment=state.environment,
        settings=chosen,
        document=document,
        prefix=prefix,
        api_url=n.settings.public_url,
        project_name=state.project_name,
        flows=state.flows,
        routes=state.routes,
        runtime=_held["runtime"],
        tables=state.resources.keys(),
    )
    return found


def register(r: Router) -> None:
    base = "/envs/{env}/api-docs"

    @r.get(base, tags=["resources"], summary="The published API reference: whether it is on, its options, and the tables and routes it can show")
    async def api_docs_outline(ctx: HttpContext, env: str):
        n = nesto_of(ctx)
        await open_environment(ctx, n, env)
        state = await environment_state(n, env)
        document = await environment_openapi(n, env)
        return {
            "published": bool(state.settings.get("public_docs")),
            "protected": bool(state.settings.get("api_docs_password")),
            "options": published.options(state.settings),
            "sections": list(published.SECTIONS),
            "outline": published.outline(document, REST_PREFIX, state.flows, routes=state.routes, tables=state.resources.keys()),
            "languages": list(published.LANGUAGES),
        }

    @r.get(f"{base}/reference", tags=["resources"], summary="The API reference as Studio shows it")
    async def api_docs_reference(ctx: HttpContext, env: str):
        n = nesto_of(ctx)
        await open_environment(ctx, n, env)
        version = ctx.query_params.get("version") or "v1"
        view = ctx.query_params.get("as") or "all"
        if not re.fullmatch(r"v\d{1,4}", version) or view not in ("all", "readers"):
            raise HTTPException(status_code=422, detail="version is like v1, and as is all or readers")
        settings = (await get_environment(n, env)).get("settings") or {}
        found = await _reference(n, env, settings, version=version, view=view)
        return {**found, "published": bool(settings.get("public_docs"))}


def mount(app) -> None:
    contracts.install(app)

    @app.get("/openapi.json", exclude_from_schema=True, priority=10)
    async def instance_openapi(ctx: HttpContext):
        """Every documented service's paths, merged."""
        return await assembled(nesto_of(ctx))

    d = Router(prefix="/docs/v1", tags=["docs"], exclude_from_schema=True)

    @d.get("/{env}/reference")
    async def public_reference(ctx: HttpContext, env: str):
        n = nesto_of(ctx)
        found, settings = await _public(n, env)
        _let_in(ctx, found["name"], settings)
        return await _reference(n, found["name"], settings)

    @d.post("/{env}/ask")
    async def public_ask(ctx: HttpContext, env: str):
        n = nesto_of(ctx)
        found, settings = await _public(n, env)
        _let_in(ctx, found["name"], settings)
        try:
            body = json.loads(await ctx.body or b"null")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="send JSON") from exc
        question, history = assistant.clean_question(body)
        kind, key, model = assistant.clean_credentials(body)
        reference = await _reference(n, found["name"], settings)
        return await assistant.ask(
            n,
            env=found["name"],
            ai=published.options(settings)["ai"],
            reference=reference,
            question=question,
            history=history,
            address=_headers(ctx).get("x-forwarded-for") or "",
            kind=kind,
            key=key,
            model=model,
        )

    @d.get("/{env}/ask/providers")
    async def public_ask_providers(ctx: HttpContext, env: str):
        n = nesto_of(ctx)
        found, settings = await _public(n, env)
        _let_in(ctx, found["name"], settings)
        if not published.options(settings)["ai"]["enabled"]:
            raise HTTPException(status_code=404, detail="This reference has no assistant.")
        return {"data": assistant.providers_offered()}

    @d.post("/{env}/ask/models")
    async def public_ask_models(ctx: HttpContext, env: str):
        n = nesto_of(ctx)
        found, settings = await _public(n, env)
        _let_in(ctx, found["name"], settings)
        if not published.options(settings)["ai"]["enabled"]:
            raise HTTPException(status_code=404, detail="This reference has no assistant.")
        try:
            body = json.loads(await ctx.body or b"null")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="send JSON") from exc
        kind, key, _ = assistant.clean_credentials(body, model=False)
        return {"data": await assistant.models(n, found["name"], kind, key)}

    @d.get("/{env}/openapi.json")
    async def public_openapi(ctx: HttpContext, env: str):
        n = nesto_of(ctx)
        found, settings = await _public(n, env)
        _let_in(ctx, found["name"], settings)
        document = await environment_openapi(n, found["name"])
        spec = published.published_document(document, published.options(settings), REST_PREFIX)
        return BaseResponse(body=json.dumps(spec).encode(), content_type="application/json")

    @d.get("/{env}")
    async def public_docs(ctx: HttpContext, env: str):
        n = nesto_of(ctx)
        found, settings = await _public(n, env)
        if settings.get("api_docs_password"):
            raise HTTPException(status_code=401, detail="This API reference needs a password.")
        document = await environment_openapi(n, found["name"])
        info = document.get("info", {})
        return {"title": info.get("title", "API"), "openapi_url": f"/docs/v1/{env}/openapi.json"}

    app.mount_router(d)
