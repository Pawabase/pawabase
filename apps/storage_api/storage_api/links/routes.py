"""Links that carry their own authority: share links and signed URLs. Opening one needs no API key."""

from __future__ import annotations

from gatekit import public
import time

from gatekit import credential_context, principal_of
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created
from sillo.exceptions import HTTPException
from sillo.storage import (
    Action,
    PolicyRefused,
    SignatureInvalid,
    StorageError,
    UnsafeKey,
)

from storage_api.container import storage_api_of
from storage_api.delivery.delivery import error
from storage_api.delivery.reader import SERVICE, read
from storage_api.links import shares
from storage_api.objects import folders
from storage_api.objects.body import body_stream, limited
from storage_api.objects.routes import bucket_for


class SignRequest(BaseModel):
    method: str = Field(default="GET", pattern="^(GET|PUT)$")
    expires_in: int = Field(default=300, ge=1, le=7 * 24 * 3600)
    content_type: str = ""
    max_bytes: int = Field(default=0, ge=0)


@public


async def share(ctx: HttpContext, token: str):
    storage_api = storage_api_of(ctx)
    row = await shares.find(token)
    if row is None:
        return error(404, "Not found")
    status = shares.status(row)
    if status != "active":
        return error(410, f"this link has {status}")
    state = await storage_api.states.load()
    if row.bucket not in state.buckets:
        return error(404, "Not found")
    query = dict(ctx.query_params)
    if row.permissions == "view" and "download" in query:
        return error(403, "this link allows viewing only")
    if row.permissions == "download":
        # A download-only link never renders in the browser: it is an attachment whatever the type.
        query["download"] = query.get("download") or "1"
    # The grant was verified above and names this one object, so the read is made as the platform for that key only.
    response = await read(
        ctx,
        state,
        storage_api.storage.bucket(state, row.bucket, credential=SERVICE),
        row.bucket,
        row.key,
        user=None,
        scope=f"share:{row.id}",
        open_access=True,
        allow_inline=row.permissions != "download",
        query=query,
    )
    if getattr(response, "status_code", 500) < 400:
        await shares.touch(row)
    return response


@public


async def signed(ctx: HttpContext, bucket: str, key: str):
    """The grant is in the token."""
    storage = storage_api_of(ctx).storage
    state = await storage_api_of(ctx).states.load()
    held = storage.bucket(state, bucket, credential={"is_service": False})
    method = ctx.scope["method"]
    try:
        grant = storage.signer(bucket).verify(ctx.query_params.get("token", ""), key=key, method="GET" if method == "HEAD" else method)
    except SignatureInvalid as exc:
        raise HTTPException(status_code=404, detail="Not found") from exc
    if method in ("GET", "HEAD"):
        return await read(ctx, state, held, bucket, key, user=None, signed=True, hide_refusal=True)
    body, declared = await body_stream(ctx)
    if grant.content_type and declared.split(";")[0].strip() != grant.content_type:
        raise HTTPException(status_code=415, detail=f"this URL accepts {grant.content_type} only")
    limits = [value for value in (grant.max_bytes, storage.upload_limit(state)) if value]
    try:
        stored = await held.put(key, limited(body, min(limits, default=0)), content_type=declared, signed=True)
    except (UnsafeKey, StorageError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    storage.variants.purge(bucket, stored.key)
    return created({"bucket": bucket, "key": stored.key, "size": stored.size, "content_type": stored.content_type})


def register(r: Router) -> None:
    r.get("/share/{token}", handler=share, summary="Open an object through a share link")
    r.head("/share/{token}", handler=share, summary="A share link's headers", exclude_from_schema=True)
    r.get("/signed/{bucket}/{key:path}", handler=signed, summary="Fetch through a signed URL", exclude_from_schema=True)
    r.head("/signed/{bucket}/{key:path}", handler=signed, summary="Headers through a signed URL", exclude_from_schema=True)
    r.put("/signed/{bucket}/{key:path}", handler=signed, summary="Upload through a signed URL", exclude_from_schema=True)

    @r.post("/sign/{bucket}/{key:path}", request_model=SignRequest, summary="Create a signed URL")
    async def sign(ctx: HttpContext, bucket: str, key: str, payload: SignRequest):
        state, held = await bucket_for(ctx, bucket)
        if folders.is_marker(key):
            raise HTTPException(status_code=404, detail="Not found")
        action = Action.READ if payload.method == "GET" else Action.WRITE
        if not held.policy.allows(action, key, principal_of(ctx)):
            raise HTTPException(status_code=403, detail="you may not grant access you do not have")
        try:
            url = storage_api_of(ctx).storage.signed_url(state, bucket, key, credential=credential_context(ctx), **payload.model_dump())
        except PolicyRefused as exc:
            raise HTTPException(status_code=403, detail="this bucket does not issue signed URLs for that") from exc
        except UnsafeKey as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"url": url, "expires_at": int(time.time()) + payload.expires_in, "method": payload.method}
