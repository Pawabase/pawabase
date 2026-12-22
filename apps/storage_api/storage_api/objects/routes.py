"""``/storage/v1``: uploading, downloading, listing and deleting objects, each answered by the bucket's policies."""

from __future__ import annotations

from typing import Any

from gatekit import credential_context, principal_of, require_context
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException
from sillo.storage import PolicyRefused, StorageError, UnsafeKey
from sillo.storage.paths import normalise

from storage_api.buckets.state import StorageState
from storage_api.container import storage_api_of
from storage_api.delivery.delivery import error
from storage_api.delivery.reader import read
from storage_api.links import shares
from storage_api.objects import folders
from storage_api.objects.body import body_stream, limited


async def bucket_for(ctx: HttpContext, name: str) -> tuple[StorageState, Any]:
    """One of this instance's buckets, bound to the caller's credential."""
    storage_api = storage_api_of(ctx)
    state = await storage_api.states.load()
    return state, storage_api.storage.bucket(state, name, credential=credential_context(ctx))


def stored_url(ctx: HttpContext, bucket: str, key: str) -> str:
    """Where the object is read from: ``/files/…``.

    The instance's own services are given the ``/object/public/…`` form, which is how idhub recognises a picture it stored and may delete.
    """
    storage = storage_api_of(ctx).storage
    return storage.public_url(bucket, key) if require_context(ctx).is_service else storage.object_url(bucket, key)


async def download(ctx: HttpContext, bucket: str, key: str):
    state, held = await bucket_for(ctx, bucket)
    if folders.is_marker(key):
        return error(404, "Not found")
    user = principal_of(ctx)
    return await read(ctx, state, held, bucket, key, user=user, anonymous=user is None and not require_context(ctx).is_service)


async def upload(ctx: HttpContext, bucket: str, key: str):
    storage = storage_api_of(ctx).storage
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
        storage.variants.purge(bucket, stored.key)
    return created(
        {
            "bucket": bucket,
            "key": stored.key,
            "size": stored.size,
            "content_type": stored.content_type,
            "etag": stored.etag,
            "url": stored_url(ctx, bucket, stored.key),
        }
    )


def page_view(ctx: HttpContext, bucket: str, page: Any) -> dict[str, Any]:
    """One page of a listing, without the markers that hold empty folders open."""
    storage = storage_api_of(ctx).storage
    return {
        "files": [
            {
                "key": f.key,
                "size": f.size,
                "content_type": f.content_type,
                "modified": f.modified,
                "etag": f.etag,
                "url": storage.object_url(bucket, f.key),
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
        _, held = await bucket_for(ctx, bucket)
        try:
            removed = await held.delete(key, user=principal_of(ctx))
        except PolicyRefused as exc:
            raise HTTPException(status_code=403, detail="the bucket's policy refused this delete") from exc
        if not removed:
            raise HTTPException(status_code=404, detail="Not found")
        storage_api_of(ctx).storage.variants.purge(bucket, key)
        await shares.revoke_object(bucket, key)
        return no_content()

    @r.get("/list/{bucket}", summary="List objects, one page at a time")
    async def listing(ctx: HttpContext, bucket: str):
        _, held = await bucket_for(ctx, bucket)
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
        return page_view(ctx, bucket, page)
