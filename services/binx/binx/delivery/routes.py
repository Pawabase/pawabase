"""Keyless URLs: what an application puts in ``<img src>``.

The environment is in the path, as it is for other browser navigations. The read policy is evaluated for an anonymous caller (or the
person whose bearer token came with the request), exactly as it would be on ``/object``.
"""

from __future__ import annotations

from gatekit import TokenRejected, Unavailable, client_ip, current_context
from sillo import HttpContext, Router

from binx.container import binx_of
from binx.delivery.delivery import error
from binx.delivery.reader import ANONYMOUS, read
from binx.objects import folders
from binx.objects.routes import download


async def files(ctx: HttpContext, env: str, bucket: str, key: str):
    binx = binx_of(ctx)
    env = await binx.registry.full_name(env)
    state = await binx.states.load(env)
    if bucket not in state.buckets or folders.is_marker(key):
        return error(404, "Not found")
    user = None
    header = ctx.headers.get("authorization") or ""
    if header[:7].lower() == "bearer ":
        try:
            user = await binx.kit.principal(header[7:].strip(), env, client_ip(ctx))
        except (TokenRejected, Unavailable):
            user = None
    held = binx.storage.bucket(state, bucket, credential=ANONYMOUS)
    return await read(ctx, state, held, bucket, key, user=user, anonymous=user is None, open_access=True)


async def public(ctx: HttpContext, env: str, bucket: str, key: str):
    """``/object/public/…`` is the same object. A request with a key for an environment that has a bucket called ``public`` means that bucket."""
    context = current_context(ctx)
    if context is not None and "public" in await binx_of(ctx).states.buckets(context.env):
        return await download(ctx, "public", f"{env}/{bucket}/{key}")
    return await files(ctx, env, bucket, key)


def register(r: Router) -> None:
    r.get("/files/{env}/{bucket}/{key:path}", handler=files, summary="An object by its stable gateway URL")
    r.head("/files/{env}/{bucket}/{key:path}", handler=files, summary="An object's headers by its stable gateway URL", exclude_from_schema=True)
    r.get("/object/public/{env}/{bucket}/{key:path}", handler=public, summary="A public object, without a key")
    r.head("/object/public/{env}/{bucket}/{key:path}", handler=public, summary="A public object's headers", exclude_from_schema=True)
