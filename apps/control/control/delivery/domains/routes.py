"""Custom domains: the hostnames the project answers on."""

from __future__ import annotations

from gatekit import manage, plan
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from control.container import control_of
from control.delivery.common import audit
from control.delivery.domains import service
from control.delivery.domains.models import Domain
from control.observe import registry


class DomainBody(BaseModel):
    hostname: str = Field(min_length=3, max_length=253)


def register(r: Router) -> None:
    base = "/domains"

    async def domain_of(domain_id: str) -> Domain:
        row = await Domain.get_or_none(id=domain_id)
        if row is None:
            raise HTTPException(status_code=404, detail="no such domain")
        return row

    @r.get(base, tags=["networking"], summary="Domains this project answers on")
    async def list_domains(ctx: HttpContext):
        manage(ctx)
        return {"data": [service.view(d) for d in await Domain.all()]}

    @r.post(base, tags=["networking"], request_model=DomainBody, summary="Add a domain; prove it with a DNS record")
    async def add_domain(ctx: HttpContext, payload: DomainBody):
        manage(ctx)
        plan.require(await registry.limits(control_of(ctx)), "domains")
        try:
            hostname = service.check_hostname(payload.hostname)
        except service.DomainError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if await Domain.filter(hostname=hostname).exists():
            raise HTTPException(status_code=409, detail=f"{hostname} is already registered")
        row = await Domain.create(hostname=hostname, token=service.new_token())
        await audit(ctx, "domain.added", target=hostname)
        return created(service.view(row))

    @r.post(f"{base}/{{domain_id}}/verify", tags=["networking"], summary="Check the DNS record now")
    async def verify_domain(ctx: HttpContext, domain_id: str):
        manage(ctx)
        row = await service.verify(await domain_of(domain_id))
        await audit(ctx, "domain.checked", target=row.hostname, details={"status": row.status})
        return service.view(row)

    @r.delete(f"{base}/{{domain_id}}", tags=["networking"], summary="Remove a domain")
    async def delete_domain(ctx: HttpContext, domain_id: str):
        manage(ctx)
        row = await domain_of(domain_id)
        await row.delete()
        await audit(ctx, "domain.removed", target=row.hostname)
        return no_content()
