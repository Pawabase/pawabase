"""Buckets: the management CRUD (``/storage/v1/manage/buckets``), and what applications and other services see of them."""

from __future__ import annotations

from gatekit import manage, require_context, require_service
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from storage_api.buckets.models import Bucket
from storage_api.buckets.service import BucketBody, changed, create, ensure, validate
from storage_api.container import storage_api_of
from storage_api.platform.fields import dump


async def lookup(name: str) -> Bucket:
    bucket = await Bucket.get_or_none(name=name)
    if bucket is None:
        raise HTTPException(status_code=404, detail=f"no bucket {name!r}")
    return bucket


def register(r: Router) -> None:
    @r.get("/buckets", summary="Buckets on this instance")
    async def buckets(ctx: HttpContext):
        require_context(ctx)
        held = await storage_api_of(ctx).states.buckets()
        return {"data": [{"name": b.name, "public": b.public, "accepts": b.accepts, "max_bytes": b.max_bytes} for b in held.values()]}

    @r.post("/admin/buckets/ensure", request_model=BucketBody, summary="Make a bucket if it is missing (secret key)")
    async def ensure_bucket(ctx: HttpContext, payload: BucketBody):
        require_service(ctx)
        bucket, made = await ensure(ctx, payload)
        body = {**dump(bucket), "created": made}
        return created(body) if made else body


def register_manage(r: Router) -> None:
    base = "/buckets"

    @r.get(base, tags=["buckets"], name="buckets.list", summary="List buckets")
    async def list_items(ctx: HttpContext):
        manage(ctx)
        return {"data": [dump(bucket) for bucket in await Bucket.all()]}

    @r.post(base, tags=["buckets"], name="buckets.create", request_model=BucketBody, summary="Create bucket")
    async def create_item(ctx: HttpContext, payload: BucketBody):
        manage(ctx)
        return created(dump(await create(ctx, payload)))

    @r.get(f"{base}/{{key}}", tags=["buckets"], name="buckets.get", summary="Get bucket")
    async def get_item(ctx: HttpContext, key: str):
        manage(ctx)
        return dump(await lookup(key))

    @r.put(f"{base}/{{key}}", tags=["buckets"], name="buckets.replace", request_model=BucketBody, summary="Replace bucket")
    async def replace_item(ctx: HttpContext, key: str, payload: BucketBody):
        manage(ctx)
        bucket = await lookup(key)
        for field, value in (await validate(storage_api_of(ctx), payload)).items():
            setattr(bucket, field, value)
        await bucket.save()
        await changed(ctx, "updated", key)
        return dump(bucket)

    @r.delete(f"{base}/{{key}}", tags=["buckets"], name="buckets.delete", summary="Delete bucket")
    async def delete_item(ctx: HttpContext, key: str):
        manage(ctx)
        bucket = await lookup(key)
        await bucket.delete()
        await changed(ctx, "deleted", key)
        return no_content()
