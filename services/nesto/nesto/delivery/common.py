"""What every delivery route shares: recording a change, reading a page, showing a row, verifying a signature."""

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any

from gatekit import actor
from sillo import HttpContext
from sillo.exceptions import HTTPException

from nesto.container import nesto_of
from nesto.delivery.state import forget

NAME_PATTERN = r"^[a-z][a-z0-9_-]{0,62}$"
#: How far a signed delivery's timestamp may be from now, in seconds.
TIMESTAMP_TOLERANCE = 300
MAX_HOOK_BYTES = 1024 * 1024


async def audit(ctx: HttpContext, action: str, *, env: str | None = None, target: str = "", details: dict[str, Any] | None = None) -> None:
    await nesto_of(ctx).events.audit(env, action, target=target, actor=actor(ctx), details=details)


async def changed(ctx: HttpContext, env: str, action: str, target: str, details: dict[str, Any] | None = None) -> None:
    """A definition changed: drop what is held of the environment, announce it, and audit it."""
    n = nesto_of(ctx)
    forget(n, env)
    await n.events.emit(env, action, {"name": target, **(details or {})}, actor=actor(ctx), subject=target)
    await audit(ctx, action, env=env, target=target, details=details)


def page_params(ctx: HttpContext, *, default: int = 50, maximum: int = 500) -> tuple[int, int]:
    try:
        limit = max(1, min(int(ctx.query_params.get("limit", default)), maximum))
        offset = max(0, int(ctx.query_params.get("offset", 0)))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="limit and offset must be integers") from exc
    return limit, offset


def dump(instance: Any, *, exclude: tuple[str, ...] = ()) -> dict[str, Any]:
    """A model as JSON-ready data, without soft-delete bookkeeping."""
    data = {name: getattr(instance, name, None) for name in instance._meta.fields_db_projection}
    for key in ("deleted_at", *exclude):
        data.pop(key, None)
    return {key: value.isoformat() if hasattr(value, "isoformat") else value for key, value in data.items()}


async def signed_body(ctx: HttpContext) -> tuple[bytes, dict[str, str]]:
    """The raw body of a webhook and its headers by lower-case name; 413 when it is too large."""
    raw = await ctx.body
    if len(raw) > MAX_HOOK_BYTES:
        raise HTTPException(status_code=413, detail="payload too large")
    return raw, {k.lower(): v for k, v in ctx.headers.items()}


def verify_timestamped_hmac(secret: str, body: bytes, signature: str, timestamp: str, *, now: float | None = None) -> bool:
    """Check an HMAC-SHA256 of ``"<timestamp>.<body>"``, refusing a timestamp more than five minutes from now.

    ``signature`` is either a bare hex digest (the timestamp then comes from ``timestamp``) or the ``t=<timestamp>,v1=<hex>[,v1=<hex>]``
    form, which may carry several digests while a signing secret is being rotated; any one matching is enough.
    """
    digests = [signature.strip()]
    if "t=" in signature and "v1=" in signature:
        pairs = [part.strip().split("=", 1) for part in signature.split(",") if "=" in part]
        timestamp = next((v for k, v in pairs if k == "t"), timestamp)
        digests = [v for k, v in pairs if k == "v1"]
    try:
        stamped = int(timestamp)
    except (TypeError, ValueError):
        return False
    if abs((now if now is not None else time.time()) - stamped) > TIMESTAMP_TOLERANCE:
        return False
    expected = hmac.new(secret.encode(), f"{stamped}.".encode() + body, hashlib.sha256).hexdigest().encode()
    # As bytes: compare_digest refuses text that is not ASCII, and the signature is whatever the caller sent.
    return any(hmac.compare_digest(expected, digest.encode()) for digest in digests)
