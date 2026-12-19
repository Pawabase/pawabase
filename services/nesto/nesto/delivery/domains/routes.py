"""Custom domains: the hostnames an environment answers on."""

from __future__ import annotations

from gatekit import manage
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from nesto.delivery.common import audit
from nesto.delivery.domains import service
from nesto.delivery.domains.models import Domain


class DomainBody(BaseModel):
    hostname: str = Field(min_length=3, max_length=253)


def register(r: Router) -> None:
    base = "/envs/{env}/domains"

    async def domain_of(env: str, domain_id: str) -> Domain:
        row = await Domain.get_or_none(id=domain_id, env=env)
        if row is None:
            raise HTTPException(status_code=404, detail="no such domain")
        return row

    @r.get(base, tags=["networking"], summary="Domains this environment answers on")
    async def list_domains(ctx: HttpContext, env: str):
        manage(ctx, env)
        return {"data": [service.view(d) for d in await Domain.filter(env=env)]}

    @r.post(base, tags=["networking"], request_model=DomainBody, summary="Add a domain; prove it with a DNS record")
    async def add_domain(ctx: HttpContext, env: str, payload: DomainBody):
        manage(ctx, env)
        try:
            hostname = service.check_hostname(payload.hostname)
        except service.DomainError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if await Domain.filter(hostname=hostname).exists():
            raise HTTPException(status_code=409, detail=f"{hostname} is already registered")
        row = await Domain.create(env=env, hostname=hostname, token=service.new_token())
        await audit(ctx, "domain.added", env=env, target=hostname)
        return created(service.view(row))

    @r.post(f"{base}/{{domain_id}}/verify", tags=["networking"], summary="Check the DNS record now")
    async def verify_domain(ctx: HttpContext, env: str, domain_id: str):
        manage(ctx, env)
        row = await service.verify(await domain_of(env, domain_id))
        await audit(ctx, "domain.checked", env=env, target=row.hostname, details={"status": row.status})
        return service.view(row)

    @r.delete(f"{base}/{{domain_id}}", tags=["networking"], summary="Remove a domain")
    async def delete_domain(ctx: HttpContext, env: str, domain_id: str):
        manage(ctx, env)
        row = await domain_of(env, domain_id)
        await row.delete()
        await audit(ctx, "domain.removed", env=env, target=row.hostname)
        return no_content()
