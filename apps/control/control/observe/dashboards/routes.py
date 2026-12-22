"""Studio's CRUD for dashboards, and publishing one: pasting in a publishable key once, sealed and stored,
never returned. See ``control.observe.dashboards.engine`` for what a definition must look like, and
``control.observe.dashboards.public`` for how a published one is served.
"""

from __future__ import annotations

from typing import Any

from gatekit import manage
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from control.container import control_of
from control.observe.common import audit
from control.observe.dashboards.engine import validate_dashboard
from control.observe.dashboards.models import Dashboard

NAME_PATTERN = r"^[a-z0-9][a-z0-9-]{1,62}$"


class DashboardBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    title: str = Field(default="", max_length=160)
    description: str = ""
    definition: dict[str, Any] = Field(default_factory=lambda: {"pages": []})
    enabled: bool = True


class DashboardPatch(BaseModel):
    title: str | None = Field(default=None, max_length=160)
    description: str | None = None
    definition: dict[str, Any] | None = None
    enabled: bool | None = None


class PublishBody(BaseModel):
    public: bool
    #: The environment's own publishable key, pasted in once. Required when turning *public* on and no key
    #: has been sealed yet; omit to keep the one already stored (e.g. just flipping *public* off and on).
    publishable_key: str | None = Field(default=None, min_length=8)


def _validated(definition: dict[str, Any]) -> dict[str, Any]:
    problems = validate_dashboard(definition)
    if problems:
        raise HTTPException(
            status_code=422,
            detail={"message": "the dashboard cannot be published", "problems": problems},
        )
    return definition


async def opened(ctx: HttpContext) -> None:
    manage(ctx)


def register(r: Router) -> None:
    base = "/dashboards"

    async def row_of(ctx: HttpContext, dashboard_id: str) -> Dashboard:
        await opened(ctx)
        row = await Dashboard.get_or_none(id=dashboard_id)
        if row is None:
            raise HTTPException(status_code=404, detail="no such dashboard")
        return row

    @r.get(base, tags=["dashboards"], summary="Dashboards in this environment")
    async def list_dashboards(ctx: HttpContext):
        await opened(ctx)
        rows = await Dashboard.all()
        return {"data": [row.describe() for row in rows]}

    @r.post(base, tags=["dashboards"], request_model=DashboardBody, summary="Create a dashboard")
    async def add_dashboard(ctx: HttpContext, payload: DashboardBody):
        await opened(ctx)
        if await Dashboard.get_or_none(name=payload.name):
            raise HTTPException(status_code=409, detail=f"a dashboard named {payload.name!r} already exists")
        problems = validate_dashboard(payload.definition)
        if problems:
            raise HTTPException(status_code=422, detail={"message": "the dashboard is invalid", "problems": problems})
        row = await Dashboard.create(
            name=payload.name, title=payload.title, description=payload.description,
            definition=payload.definition, enabled=payload.enabled,
        )
        await audit(ctx, "dashboards.created", target=row.id, details={"name": row.name})
        return created(row.describe())

    @r.get(f"{base}/{{dashboard_id}}", tags=["dashboards"], summary="A dashboard's full definition")
    async def get_dashboard(ctx: HttpContext, dashboard_id: str):
        return (await row_of(ctx, dashboard_id)).describe()

    @r.patch(f"{base}/{{dashboard_id}}", tags=["dashboards"], request_model=DashboardPatch, summary="Change a dashboard")
    async def patch_dashboard(ctx: HttpContext, dashboard_id: str, payload: DashboardPatch):
        row = await row_of(ctx, dashboard_id)
        changes = payload.model_dump(exclude_unset=True)
        if "definition" in changes and changes["definition"] is not None:
            problems = validate_dashboard(changes["definition"])
            if problems:
                raise HTTPException(status_code=422, detail={"message": "the dashboard is invalid", "problems": problems})
        for key, value in changes.items():
            setattr(row, key, value)
        await row.save()
        await audit(ctx, "dashboards.changed", target=row.id, details={"name": row.name})
        return row.describe()

    @r.delete(f"{base}/{{dashboard_id}}", tags=["dashboards"], summary="Delete a dashboard")
    async def delete_dashboard(ctx: HttpContext, dashboard_id: str):
        row = await row_of(ctx, dashboard_id)
        name = row.name
        await row.delete()
        await audit(ctx, "dashboards.deleted", target=dashboard_id, details={"name": name})
        return no_content()

    @r.put(f"{base}/{{dashboard_id}}/publish", tags=["dashboards"], request_model=PublishBody, summary="Publish or unpublish a dashboard")
    async def publish_dashboard(ctx: HttpContext, dashboard_id: str, payload: PublishBody):
        row = await row_of(ctx, dashboard_id)
        if payload.public:
            _validated(row.definition)
            if payload.publishable_key:
                row.publishable_key_ciphertext = control_of(ctx).keys.box.seal(payload.publishable_key)
            elif not row.publishable_key_ciphertext:
                raise HTTPException(status_code=422, detail="paste in the environment's publishable key the first time you publish")
        row.public = payload.public
        await row.save()
        await audit(ctx, "dashboards.published" if payload.public else "dashboards.unpublished", target=row.id, details={"name": row.name})
        return row.describe()
