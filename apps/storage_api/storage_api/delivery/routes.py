"""Keyless URLs: what an application puts in ``<img src>``.

The read policy is evaluated for an anonymous caller (or the person whose bearer token came with the request), exactly as it would be
on ``/object``.
"""

from __future__ import annotations

from gatekit.public import public as keyless
from gatekit import TokenRejected, Unavailable, client_ip, current_context
from sillo import HttpContext, Router

from storage_api.container import storage_api_of
from storage_api.delivery.delivery import error
from storage_api.delivery.reader import ANONYMOUS, read
from storage_api.objects import folders
from storage_api.objects.routes import download


@keyless


async def files(ctx: HttpContext, bucket: str, key: str):
    storage_api = storage_api_of(ctx)
    state = await storage_api.states.load()
    if bucket not in state.buckets or folders.is_marker(key):
        return error(404, "Not found")
    user = None
    header = ctx.headers.get("authorization") or ""
    if header[:7].lower() == "bearer ":
        try:
            user = await storage_api.kit.principal(header[7:].strip(), client_ip(ctx))
        except (TokenRejected, Unavailable):
            user = None
    held = storage_api.storage.bucket(state, bucket, credential=ANONYMOUS)
    return await read(ctx, state, held, bucket, key, user=user, anonymous=user is None, open_access=True)


@keyless


async def public(ctx: HttpContext, bucket: str, key: str):
    """``/object/public/…`` is the same object. A request with a key when a bucket called ``public`` exists means that bucket."""
    context = current_context(ctx)
    if context is not None and "public" in await storage_api_of(ctx).states.buckets():
        return await download(ctx, "public", f"{bucket}/{key}")
    return await files(ctx, bucket, key)


def register(r: Router) -> None:
    r.get("/files/{bucket}/{key:path}", handler=files, summary="An object by its stable gateway URL")
    r.head("/files/{bucket}/{key:path}", handler=files, summary="An object's headers by its stable gateway URL", exclude_from_schema=True)
    r.get("/object/public/{bucket}/{key:path}", handler=public, summary="A public object, without a key")
    r.head("/object/public/{bucket}/{key:path}", handler=public, summary="A public object's headers", exclude_from_schema=True)
