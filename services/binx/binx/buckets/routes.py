"""Buckets: the management CRUD (``/platform/v1/envs/{env}/buckets``), and what applications and other services see of them."""

from __future__ import annotations

from gatekit import manage, require_context, require_service
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from binx.buckets.models import Bucket
from binx.buckets.service import BucketBody, changed, create, ensure, validate
from binx.container import binx_of
from binx.platform.fields import dump


async def lookup(env: str, name: str) -> Bucket:
    bucket = await Bucket.get_or_none(env=env, name=name)
    if bucket is None:
        raise HTTPException(status_code=404, detail=f"no bucket {name!r}")
    return bucket


def register(r: Router) -> None:
    @r.get("/buckets", summary="Buckets in this environment")
    async def buckets(ctx: HttpContext):
        held = await binx_of(ctx).states.buckets(require_context(ctx).env)
        return {"data": [{"name": b.name, "public": b.public, "accepts": b.accepts, "max_bytes": b.max_bytes} for b in held.values()]}

    @r.post("/admin/buckets/ensure", request_model=BucketBody, summary="Make a bucket if it is missing (secret key)")
    async def ensure_bucket(ctx: HttpContext, payload: BucketBody):
        bucket, made = await ensure(ctx, require_service(ctx).env, payload)
        body = {**dump(bucket), "created": made}
        return created(body) if made else body


def register_platform(r: Router) -> None:
    base = "/envs/{env}/buckets"

    @r.get(base, tags=["buckets"], name="buckets.list", summary="List buckets")
    async def list_items(ctx: HttpContext, env: str):
        manage(ctx, env)
        return {"data": [dump(bucket) for bucket in await Bucket.filter(env=env)]}

    @r.post(base, tags=["buckets"], name="buckets.create", request_model=BucketBody, summary="Create bucket")
    async def create_item(ctx: HttpContext, env: str, payload: BucketBody):
        manage(ctx, env)
        return created(dump(await create(ctx, env, payload)))

    @r.get(f"{base}/{{key}}", tags=["buckets"], name="buckets.get", summary="Get bucket")
    async def get_item(ctx: HttpContext, env: str, key: str):
        manage(ctx, env)
        return dump(await lookup(env, key))

    @r.put(f"{base}/{{key}}", tags=["buckets"], name="buckets.replace", request_model=BucketBody, summary="Replace bucket")
    async def replace_item(ctx: HttpContext, env: str, key: str, payload: BucketBody):
        manage(ctx, env)
        bucket = await lookup(env, key)
        for field, value in (await validate(binx_of(ctx), env, payload)).items():
            setattr(bucket, field, value)
        await bucket.save()
        await changed(ctx, env, "updated", key)
        return dump(bucket)

    @r.delete(f"{base}/{{key}}", tags=["buckets"], name="buckets.delete", summary="Delete bucket")
    async def delete_item(ctx: HttpContext, env: str, key: str):
        manage(ctx, env)
        bucket = await lookup(env, key)
        await bucket.delete()
        await changed(ctx, env, "deleted", key)
        return no_content()
