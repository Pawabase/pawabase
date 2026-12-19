"""Studio's side of the public status page: its settings, and the incidents written for it."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from gatekit import manage
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from nesto.container import nesto_of
from nesto.observe import registry
from nesto.observe.common import audit, dump
from nesto.observe.status import service as status_page
from nesto.observe.status.models import StatusIncident, StatusPage


class Component(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    source: Literal["gateway", "api", "auth", "realtime", "workers", "manual"] = "manual"
    description: str = Field(default="", max_length=200)


class PageBody(BaseModel):
    enabled: bool = False
    title: str = Field(default="Status", min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    contact_url: str = Field(default="", max_length=500)
    components: list[Component] = Field(default_factory=list, max_length=30)


class IncidentBody(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    status: Literal["investigating", "identified", "monitoring", "resolved"] = "investigating"
    impact: Literal["none", "minor", "major", "critical"] = "minor"
    components: list[str] = Field(default_factory=list, max_length=30)
    message: str = Field(default="", max_length=2000)


class UpdateBody(BaseModel):
    status: Literal["investigating", "identified", "monitoring", "resolved"]
    message: str = Field(min_length=1, max_length=2000)
    impact: Literal["none", "minor", "major", "critical"] | None = None


def _incident(row: StatusIncident) -> dict[str, Any]:
    return dump(row)


async def opened(ctx: HttpContext, env: str) -> None:
    manage(ctx, env)
    await registry.known(nesto_of(ctx), env)


def register(r: Router) -> None:
    base = "/envs/{env}"

    @r.get(f"{base}/status-page", tags=["status"], summary="The public status page's settings and what it shows now")
    async def get_page(ctx: HttpContext, env: str):
        await opened(ctx, env)
        page = await StatusPage.get_or_none(env=env)
        settings = (
            dump(page)
            if page
            else {
                "env": env,
                "enabled": False,
                "title": "Status",
                "description": "",
                "contact_url": "",
                "components": status_page.DEFAULT_COMPONENTS,
            }
        )
        if page and not settings["components"]:
            settings["components"] = status_page.DEFAULT_COMPONENTS
        preview = await status_page.build(env, include_disabled=True) if page else None
        return {"settings": settings, "preview": preview, "sources": list(status_page.SOURCES)}

    @r.put(f"{base}/status-page", tags=["status"], request_model=PageBody, summary="Save the status page's settings")
    async def put_page(ctx: HttpContext, env: str, payload: PageBody):
        await opened(ctx, env)
        values = {**payload.model_dump(), "components": [c.model_dump() for c in payload.components]}
        page = await StatusPage.get_or_none(env=env)
        if page is None:
            page = await StatusPage.create(env=env, **values)
        else:
            for key, value in values.items():
                setattr(page, key, value)
            await page.save()
        await audit(ctx, "status_page.saved", env=env, target="status", details={"enabled": payload.enabled})
        return dump(page)

    @r.get(f"{base}/incidents", tags=["status"], summary="Incidents written for the status page")
    async def incidents(ctx: HttpContext, env: str):
        await opened(ctx, env)
        return {"data": [_incident(row) for row in await StatusIncident.filter(env=env).order_by("-id").limit(100)]}

    @r.post(f"{base}/incidents", tags=["status"], request_model=IncidentBody, summary="Open an incident")
    async def open_incident(ctx: HttpContext, env: str, payload: IncidentBody):
        await opened(ctx, env)
        now = datetime.now(UTC).isoformat()
        row = await StatusIncident.create(
            env=env, title=payload.title, status=payload.status, impact=payload.impact, components=payload.components,
            updates=[{"at": now, "status": payload.status, "message": payload.message or "We are looking into this."}],
            resolved_at=datetime.now(UTC) if payload.status == "resolved" else None,
        )
        await audit(ctx, "incident.opened", env=env, target=row.id, details={"title": payload.title})
        return created(_incident(row))

    @r.post(f"{base}/incidents/{{incident_id}}/updates", tags=["status"], request_model=UpdateBody, summary="Post an update, and resolve if it says so")
    async def post_update(ctx: HttpContext, env: str, incident_id: str, payload: UpdateBody):
        manage(ctx, env)
        row = await StatusIncident.get_or_none(id=incident_id, env=env)
        if row is None:
            raise HTTPException(status_code=404, detail="no such incident")
        row.updates = [*(row.updates or []), {"at": datetime.now(UTC).isoformat(), "status": payload.status, "message": payload.message}]
        row.status = payload.status
        if payload.impact:
            row.impact = payload.impact
        row.resolved_at = datetime.now(UTC) if payload.status == "resolved" else None
        await row.save()
        await audit(ctx, "incident.updated", env=env, target=row.id, details={"status": payload.status})
        return _incident(row)

    @r.delete(f"{base}/incidents/{{incident_id}}", tags=["status"], summary="Delete an incident")
    async def delete_incident(ctx: HttpContext, env: str, incident_id: str):
        manage(ctx, env)
        row = await StatusIncident.get_or_none(id=incident_id, env=env)
        if row is None:
            raise HTTPException(status_code=404, detail="no such incident")
        await row.delete()
        await audit(ctx, "incident.deleted", env=env, target=incident_id)
        return no_content()
