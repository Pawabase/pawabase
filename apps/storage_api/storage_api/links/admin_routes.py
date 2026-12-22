"""Studio's routes for share links and signed URLs, under ``/storage/v1/manage/buckets/{bucket}``."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from gatekit import actor, manage
from pydantic import BaseModel, Field
from sillo import HttpContext, Router
from sillo.exceptions import HTTPException
from sillo.storage import FileNotFound, PolicyRefused, UnsafeKey

from storage_api.container import storage_api_of
from storage_api.delivery.reader import SERVICE
from storage_api.links import shares
from storage_api.links.models import ObjectShare
from storage_api.objects.admin_routes import BASE, audit, service_bucket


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


def register_manage(r: Router) -> None:
    @r.get(f"{BASE}/shares", tags=["storage"], summary="Share links for a bucket, or for one object with ?key=")
    async def list_shares(ctx: HttpContext, bucket: str):
        manage(ctx)
        storage_api = storage_api_of(ctx)
        query = ObjectShare.filter(bucket=bucket)
        if key := ctx.query_params.get("key"):
            query = query.filter(key=key)
        data = []
        for row in await query.order_by("-created_at").limit(200):
            token = shares.reveal(row, storage_api.box)
            data.append({**shares.describe(row), "url": storage_api.storage.share_url(token) if token else None})
        return {"data": data}

    @r.post(f"{BASE}/shares", tags=["storage"], request_model=ShareBody, summary="Create a temporary share link for one object")
    async def create_share(ctx: HttpContext, bucket: str, payload: ShareBody):
        _, held = await service_bucket(ctx, bucket)
        storage_api = storage_api_of(ctx)
        try:
            info = await held.stat(payload.key)
        except (FileNotFound, UnsafeKey) as exc:
            raise HTTPException(404, "no such object") from exc
        row, token = await shares.create(
            bucket,
            info.key,
            expires_in=payload.expires_in,
            permissions=payload.permissions,
            label=payload.label,
            created_by=actor(ctx) or "",
            box=storage_api.box,
        )
        await audit(ctx, "shared", f"{bucket}/{info.key}")
        return {**shares.describe(row), "token": token, "url": storage_api.storage.share_url(token)}

    @r.delete(f"{BASE}/shares/{{share_id}}", tags=["storage"], summary="Revoke a share link")
    async def revoke_share(ctx: HttpContext, bucket: str, share_id: str):
        manage(ctx)
        row = await ObjectShare.get_or_none(id=share_id, bucket=bucket)
        if row is None:
            raise HTTPException(404, "no such share link")
        if row.revoked_at is None:
            row.revoked_at = datetime.now(UTC)
            await row.save()
        await audit(ctx, "unshared", f"{bucket}/{row.key}")
        return shares.describe(row)

    @r.post(f"{BASE}/sign", tags=["storage"], request_model=SignBody, summary="A signed URL for one object")
    async def sign(ctx: HttpContext, bucket: str, payload: SignBody):
        manage(ctx)
        storage_api = storage_api_of(ctx)
        state = await storage_api.states.load()
        grant = payload.model_dump()
        try:
            url = storage_api.storage.signed_url(state, bucket, grant.pop("key"), credential=SERVICE, **grant)
        except PolicyRefused as exc:
            raise HTTPException(403, "signed access is disabled for this bucket") from exc
        except UnsafeKey as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"url": url}
