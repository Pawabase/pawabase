"""The published API reference, and Studio's view of it."""

from __future__ import annotations

from gatekit import public
import json
import re
from typing import Any

from gatekit import manage
from sillo import HttpContext, Router
from sillo.exceptions import HTTPException
from sillo.responses import BaseResponse

from control.container import control_of
from control.control.access import project_row
from control.control.apidocs import contracts, published
from control.control.apidocs.assemble import (
    assembled,
    environment_openapi,
    environment_state,
)

REST_PREFIX = "/rest/v1"
_held: dict[str, Any] = {}


def _headers(ctx: HttpContext) -> dict[str, str]:
    return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in ctx.scope["headers"]}


async def _public(n) -> dict[str, Any]:
    settings = (await project_row(n)).get("settings") or {}
    if not settings.get("public_docs"):
        raise HTTPException(status_code=404, detail="Not found")
    return settings


def _let_in(ctx: HttpContext, settings: dict[str, Any]) -> None:
    headers = _headers(ctx)
    published.unlock(settings, headers.get("x-docs-password"), address=headers.get("x-forwarded-for") or "")


async def _reference(n, settings: dict[str, Any], *, version: str = "v1", view: str = "readers") -> dict[str, Any]:
    state = await environment_state(n)
    prefix = f"/rest/{version}"
    document = await environment_openapi(n, version)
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
    base = "/api-docs"

    @r.get(base, tags=["resources"], summary="The published API reference: whether it is on, its options, and the tables and routes it can show")
    async def api_docs_outline(ctx: HttpContext):
        n = control_of(ctx)
        manage(ctx)
        state = await environment_state(n)
        document = await environment_openapi(n)
        return {
            "published": bool(state.settings.get("public_docs")),
            "protected": bool(state.settings.get("api_docs_password")),
            "options": published.options(state.settings),
            "sections": list(published.SECTIONS),
            "outline": published.outline(document, REST_PREFIX, state.flows, routes=state.routes, tables=state.resources.keys()),
            "languages": list(published.LANGUAGES),
        }

    @r.get(f"{base}/reference", tags=["resources"], summary="The API reference as Studio shows it")
    async def api_docs_reference(ctx: HttpContext):
        n = control_of(ctx)
        manage(ctx)
        version = ctx.query_params.get("version") or "v1"
        view = ctx.query_params.get("as") or "all"
        if not re.fullmatch(r"v\d{1,4}", version) or view not in ("all", "readers"):
            raise HTTPException(status_code=422, detail="version is like v1, and as is all or readers")
        settings = (await project_row(n)).get("settings") or {}
        found = await _reference(n, settings, version=version, view=view)
        return {**found, "published": bool(settings.get("public_docs"))}


def mount(app) -> None:
    contracts.install(app)

    @app.get("/openapi.json", exclude_from_schema=True, priority=10)
    async def instance_openapi(ctx: HttpContext):
        """Every documented service's paths, merged."""
        return await assembled(control_of(ctx))

    d = Router(prefix="/docs/v1", tags=["docs"], exclude_from_schema=True)

    @d.get("/reference")
    @public
    async def public_reference(ctx: HttpContext):
        n = control_of(ctx)
        settings = await _public(n)
        _let_in(ctx, settings)
        return await _reference(n, settings)

    @d.get("/openapi.json")
    @public
    async def public_openapi(ctx: HttpContext):
        n = control_of(ctx)
        settings = await _public(n)
        _let_in(ctx, settings)
        document = await environment_openapi(n)
        spec = published.published_document(document, published.options(settings), REST_PREFIX)
        return BaseResponse(body=json.dumps(spec).encode(), content_type="application/json")

    @d.get("")
    @public
    async def public_docs(ctx: HttpContext):
        n = control_of(ctx)
        settings = await _public(n)
        if settings.get("api_docs_password"):
            raise HTTPException(status_code=401, detail="This API reference needs a password.")
        document = await environment_openapi(n)
        info = document.get("info", {})
        return {"title": info.get("title", "API"), "openapi_url": "/docs/v1/openapi.json"}

    app.mount_router(d)
