"""Studio's routes for share links and signed URLs, under ``/platform/v1/envs/{env}/buckets/{bucket}``."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from gatekit import actor, manage
from pydantic import BaseModel, Field
from sillo import HttpContext, Router
from sillo.exceptions import HTTPException
from sillo.storage import FileNotFound, PolicyRefused, UnsafeKey

from binx.container import binx_of
from binx.delivery.reader import SERVICE
from binx.links import shares
from binx.links.models import ObjectShare
from binx.objects.admin_routes import BASE, audit, service_bucket


class SignBody(BaseModel):
    key: str
    method: Literal["GET", "PUT"] = "GET"
    expires_in: int = Field(default=300, ge=1, le=7 * 24 * 3600)
    content_type: str = ""
    max_bytes: int = Field(default=0, ge=0)


class ShareBody(BaseModel):
    key: str = Field(min_length=1, max_length=1024)
    #: Seconds until the link stops working (one minute to one year).
    expires_in: int = Field(default=3600, ge=60, le=365 * 24 * 3600)
    permissions: Literal["view", "download", "both"] = "both"
    label: str = Field(default="", max_length=120)


def register_platform(r: Router) -> None:
    @r.get(f"{BASE}/shares", tags=["storage"], summary="Share links for a bucket, or for one object with ?key=")
    async def list_shares(ctx: HttpContext, env: str, bucket: str):
        manage(ctx, env)
        binx = binx_of(ctx)
        state = await binx.states.load(env)
        query = ObjectShare.filter(env=env, bucket=bucket)
        if key := ctx.query_params.get("key"):
            query = query.filter(key=key)
        data = []
        for row in await query.order_by("-created_at").limit(200):
            token = shares.reveal(row, binx.box)
            data.append({**shares.describe(row), "url": binx.storage.share_url(state, token) if token else None})
        return {"data": data}

    @r.post(f"{BASE}/shares", tags=["storage"], request_model=ShareBody, summary="Create a temporary share link for one object")
    async def create_share(ctx: HttpContext, env: str, bucket: str, payload: ShareBody):
        state, held = await service_bucket(ctx, env, bucket)
        binx = binx_of(ctx)
        try:
            info = await held.stat(payload.key)
        except (FileNotFound, UnsafeKey) as exc:
            raise HTTPException(404, "no such object") from exc
        row, token = await shares.create(
            env,
            bucket,
            info.key,
            expires_in=payload.expires_in,
            permissions=payload.permissions,
            label=payload.label,
            created_by=actor(ctx) or "",
            box=binx.box,
        )
        await audit(ctx, "shared", env, f"{bucket}/{info.key}")
        return {**shares.describe(row), "token": token, "url": binx.storage.share_url(state, token)}

    @r.delete(f"{BASE}/shares/{{share_id}}", tags=["storage"], summary="Revoke a share link")
    async def revoke_share(ctx: HttpContext, env: str, bucket: str, share_id: str):
        manage(ctx, env)
        row = await ObjectShare.get_or_none(id=share_id, env=env, bucket=bucket)
        if row is None:
            raise HTTPException(404, "no such share link")
        if row.revoked_at is None:
            row.revoked_at = datetime.now(UTC)
            await row.save()
        await audit(ctx, "unshared", env, f"{bucket}/{row.key}")
        return shares.describe(row)

    @r.post(f"{BASE}/sign", tags=["storage"], request_model=SignBody, summary="A signed URL for one object")
    async def sign(ctx: HttpContext, env: str, bucket: str, payload: SignBody):
        manage(ctx, env)
        binx = binx_of(ctx)
        state = await binx.states.load(env)
        grant = payload.model_dump()
        try:
            url = binx.storage.signed_url(state, bucket, grant.pop("key"), credential=SERVICE, **grant)
        except PolicyRefused as exc:
            raise HTTPException(403, "signed access is disabled for this bucket") from exc
        except UnsafeKey as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"url": url}
