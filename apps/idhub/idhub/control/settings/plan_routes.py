"""``/platform/v1/plan``: anyone with a secret key may read the project's plan; only the platform's admin token sets it."""

from __future__ import annotations

import os
from typing import Annotated, Any, Literal

import httpx
from pydantic import BaseModel, Field, StringConstraints
from sillo import HttpContext, Router
from sillo.exceptions import HTTPException

from idhub.container import Idhub, idhub_of
from idhub.control.gate.context import require_platform, require_service
from idhub.control.settings import plan as plans
from idhub.control.settings.models import ProjectPlan
from idhub.identity.accounts.quotas import monthly_users

#: What a plan can leave out. The last eight are parts of analytics.
Part = Literal["sso", "domains", "audit", "unbranded", "alerts", "audience", "dashboards", "engines", "network", "queries", "tracing", "unusual"]


class PlanBody(BaseModel):
    model_config = {"extra": "forbid"}

    name: str = Field(min_length=1, max_length=40)
    limits: dict[Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]{2,60}$")], Annotated[int, Field(ge=0, le=2**62)]] = Field(default_factory=dict, max_length=80)
    without: list[Part] = Field(default_factory=list, max_length=40)


async def tell_logs(k: Idhub, plan: dict[str, Any]) -> None:
    url, token = os.environ.get("LOGS_URL", ""), os.environ.get("LOGS_TOKEN", "")
    if not (url and token):
        return
    try:
        async with k.http(timeout=5) as http:
            reply = await http.put(f"{url.rstrip('/')}/ingest/v1/plan", json=plan, headers={"authorization": f"Bearer {token}"})
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="The log service could not be told the plan; send it again.") from exc
    if reply.status_code >= 400 and reply.status_code != 404:  # 404: a version that knows no plans
        raise HTTPException(status_code=503, detail="The log service did not take the plan; send it again.")


def register_platform(r: Router) -> None:
    @r.get("/plan", tags=["settings"], summary="The project's plan: its limits and what it leaves out")
    async def get_plan(ctx: HttpContext):
        require_service(ctx)
        row = await ProjectPlan.all().first()
        held = {"name": row.name, "limits": row.limits or {}, "without": row.without or []} if row else {"name": None, "limits": {}, "without": []}
        return {**held, "monthly_users": await monthly_users()}

    @r.put("/plan", tags=["settings"], request_model=PlanBody, summary="Put the project on a plan (the platform's admin token only)")
    async def put_plan(ctx: HttpContext, payload: PlanBody):
        require_platform(ctx)
        k = idhub_of(ctx)
        row = await ProjectPlan.all().first() or ProjectPlan()
        row.name, row.limits, row.without = payload.name, payload.limits, sorted(set(payload.without))
        await row.save()
        k.configs.forget()
        await tell_logs(k, await plans.held())
        return {"name": row.name, "limits": row.limits, "without": row.without}
