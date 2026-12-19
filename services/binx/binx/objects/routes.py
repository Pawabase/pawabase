"""``/storage/v1``: uploading, downloading, listing and deleting objects, each answered by the bucket's policies."""

from __future__ import annotations

from typing import Any

from gatekit import credential_context, principal_of, require_context
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException
from sillo.storage import PolicyRefused, StorageError, UnsafeKey
from sillo.storage.paths import normalise

from binx.buckets.state import EnvironmentState
from binx.container import binx_of
from binx.delivery.delivery import error
from binx.delivery.reader import read
from binx.links import shares
from binx.objects import folders
from binx.objects.body import body_stream, limited


async def bucket_for(ctx: HttpContext, name: str) -> tuple[EnvironmentState, Any]:
    """The request's environment and one of its buckets, bound to the caller's credential."""
    binx = binx_of(ctx)
    state = await binx.states.load(require_context(ctx).env)
    return state, binx.storage.bucket(state, name, credential=credential_context(ctx))


def stored_url(ctx: HttpContext, state: EnvironmentState, bucket: str, key: str) -> str:
    """Where the object is read from: ``/files/…``.

    The instance's own services name the environment in ``x-pawabase-env``. They are given the ``/object/public/…`` form, which is how
    kessi recognises a picture it stored and may delete.
    """
    storage = binx_of(ctx).storage
    internal = require_context(ctx).is_service and ctx.headers.get("x-pawabase-env")
    return storage.public_url(state, bucket, key) if internal else storage.object_url(state, bucket, key)


async def download(ctx: HttpContext, bucket: str, key: str):
    state, held = await bucket_for(ctx, bucket)
    if folders.is_marker(key):
        return error(404, "Not found")
    user = principal_of(ctx)
    return await read(ctx, state, held, bucket, key, user=user, anonymous=user is None and not require_context(ctx).is_service)


async def upload(ctx: HttpContext, bucket: str, key: str):
    storage = binx_of(ctx).storage
    state, held = await bucket_for(ctx, bucket)
    # An upload to a key that exists is a replacement and answers to the update policy; a new key to the upload policy.
    try:
        replacing = await held.driver.exists(normalise(key))
    except (UnsafeKey, StorageError):
        replacing = False
    if replacing:
        held = storage.bucket(state, bucket, credential=credential_context(ctx), overwrite=True)
    body, declared = await body_stream(ctx)
    try:
        stored = await held.put(key, limited(body, storage.upload_limit(state)), content_type=declared, user=principal_of(ctx))
    except PolicyRefused as exc:
        what = "replacement" if replacing else "upload"
        raise HTTPException(status_code=403, detail=f"the bucket's policy refused this {what}") from exc
    except (UnsafeKey, StorageError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if replacing:
        storage.variants.purge(state.env_name, bucket, stored.key)
    return created(
        {
            "bucket": bucket,
            "key": stored.key,
            "size": stored.size,
            "content_type": stored.content_type,
            "etag": stored.etag,
            "url": stored_url(ctx, state, bucket, stored.key),
        }
    )


def page_view(ctx: HttpContext, state: EnvironmentState, bucket: str, page: Any) -> dict[str, Any]:
    """One page of a listing, without the markers that hold empty folders open."""
    storage = binx_of(ctx).storage
    return {
        "files": [
            {
                "key": f.key,
                "size": f.size,
                "content_type": f.content_type,
                "modified": f.modified,
                "etag": f.etag,
                "url": storage.object_url(state, bucket, f.key),
            }
            for f in page.files
            if not folders.is_marker(f.key)
        ],
        "prefixes": list(page.prefixes),
        "cursor": page.cursor,
    }


def register(r: Router) -> None:
    r.get("/object/{bucket}/{key:path}", handler=download, summary="Download an object")
    r.head("/object/{bucket}/{key:path}", handler=download, summary="An object's headers", exclude_from_schema=True)
    r.put("/object/{bucket}/{key:path}", handler=upload, summary="Upload an object (raw body or multipart 'file')")
    r.post("/object/{bucket}/{key:path}", handler=upload, summary="Upload an object (multipart 'file')", exclude_from_schema=True)

    @r.delete("/object/{bucket}/{key:path}", summary="Delete an object")
    async def delete(ctx: HttpContext, bucket: str, key: str):
        state, held = await bucket_for(ctx, bucket)
        try:
            removed = await held.delete(key, user=principal_of(ctx))
        except PolicyRefused as exc:
            raise HTTPException(status_code=403, detail="the bucket's policy refused this delete") from exc
        if not removed:
            raise HTTPException(status_code=404, detail="Not found")
        binx_of(ctx).storage.variants.purge(state.env_name, bucket, key)
        await shares.revoke_object(state.env_name, bucket, key)
        return no_content()

    @r.get("/list/{bucket}", summary="List objects, one page at a time")
    async def listing(ctx: HttpContext, bucket: str):
        state, held = await bucket_for(ctx, bucket)
        q = ctx.query_params
        try:
            page = await held.page(
                q.get("prefix", ""),
                cursor=q.get("cursor", ""),
                limit=min(int(q.get("limit", 100)), 1000),
                user=principal_of(ctx),
            )
        except PolicyRefused as exc:
            raise HTTPException(status_code=403, detail="the bucket's policy refused this listing") from exc
        return page_view(ctx, state, bucket, page)
