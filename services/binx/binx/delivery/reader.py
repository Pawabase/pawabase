"""Reading one object, whichever way the request was allowed in.

Every read goes through here: the API (``/object``, with an API key), the keyless URLs (``/files`` and ``/object/public``, for ``<img>``
and ``<video>``), a share link (``/share``) and a signed URL (``/signed``).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx
from sillo import HttpContext
from sillo.storage import FileNotFound, PolicyRefused, StorageError, UnsafeKey

from binx.buckets.state import EnvironmentState
from binx.container import binx_of
from binx.delivery.delivery import Delivery, error

ANONYMOUS = {"is_service": False, "role": "anon", "scopes": []}
SERVICE = {"is_service": True}


def refused(user: Any):
    """What a policy refusal looks like: 401 to someone who is not signed in, 403 to someone who is."""
    if user is None:
        return error(
            401,
            "sign in to read this object",
            {"www-authenticate": 'Bearer realm="pawabase"'},
        )
    return error(403, "you may not read this object")


async def read(
    ctx: HttpContext,
    state: EnvironmentState,
    held: Any,
    bucket: str,
    key: str,
    *,
    user: Any,
    signed: bool = False,
    allow_inline: bool = True,
    scope: str = "policy",
    open_access: bool = False,
    anonymous: bool = False,
    query: Mapping[str, Any] | None = None,
    hide_refusal: bool = False,
):
    """One object read through the shared delivery: ranges, validators, compression, transformations."""
    variants = binx_of(ctx).storage.variants
    model = state.buckets.get(bucket)
    try:
        info = await held.stat(key, user=user, signed=signed)
    except PolicyRefused:
        # A capability URL (a signed link) says nothing about why it stopped working.
        return error(404, "Not found") if hide_refusal else refused(user)
    except (FileNotFound, UnsafeKey):
        return error(404, "Not found")
    except (StorageError, httpx.HTTPError, OSError):
        return error(502, "the storage provider could not be reached")
    public = bool(
        anonymous and model is not None and (model.public or model.read_policy == "public")
    )
    delivery = Delivery(
        held,
        env=state.env_name,
        key=key,
        headers=ctx.headers,
        query=ctx.query_params if query is None else query,
        variants=variants,
        transforms=model.transforms if model is not None else {},
        public=public,
        max_age=int(model.cache_max_age or 0) if model is not None else 0,
        user=user,
        signed=signed,
        allow_inline=allow_inline,
        scope=scope,
        open_access=open_access,
    )
    try:
        return await delivery.response(info, head=ctx.scope["method"] == "HEAD")
    except (FileNotFound, UnsafeKey):
        return error(404, "Not found")
    except (StorageError, httpx.HTTPError, OSError):
        return error(502, "the storage provider could not be reached")
