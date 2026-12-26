"""Studio's side of the public status page: its settings."""

from __future__ import annotations

from typing import Literal

from gatekit import manage
from pydantic import BaseModel, Field
from sillo import HttpContext, Router

from control.container import control_of
from control.observe.common import audit, dump
from control.observe.status import service as status_page
from control.observe.status.models import StatusPage


class Component(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    source: Literal["data", "auth", "storage", "realtime", "functions", "flows", "workers", "gateway", "api"]
    description: str = Field(default="", max_length=200)


class PageBody(BaseModel):
    enabled: bool = True
    title: str = Field(default="Status", min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    contact_url: str = Field(default="", max_length=500)
    components: list[Component] = Field(default_factory=list, max_length=30)


async def opened(ctx: HttpContext) -> None:
    manage(ctx)


def register(r: Router) -> None:
    base = ""

    @r.get(f"{base}/status-page", tags=["status"], summary="The public status page's settings and what it shows now")
    async def get_page(ctx: HttpContext):
        await opened(ctx)
        page = await StatusPage.first()
        settings = (
            dump(page)
            if page
            else {
                "enabled": True,
                "title": "Status",
                "description": "",
                "contact_url": "",
                "components": status_page.DEFAULT_COMPONENTS,
            }
        )
        sources = status_page.watched(control_of(ctx))
        settings["components"] = [part for part in status_page.normalise(settings["components"]) if part["source"] in sources]
        preview = await status_page.build(include_disabled=True) if page else None
        return {"settings": settings, "preview": preview, "sources": list(sources)}

    @r.put(f"{base}/status-page", tags=["status"], request_model=PageBody, summary="Save the status page's settings")
    async def put_page(ctx: HttpContext, payload: PageBody):
        await opened(ctx)
        values = {**payload.model_dump(), "components": [c.model_dump() for c in payload.components]}
        page = await StatusPage.first()
        if page is None:
            page = await StatusPage.create(**values)
        else:
            for key, value in values.items():
                setattr(page, key, value)
            await page.save()
        status_page.invalidate()
        await audit(ctx, "status_page.saved", target="status", details={"enabled": payload.enabled})
        return dump(page)
