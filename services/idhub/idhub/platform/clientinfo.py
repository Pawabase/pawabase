"""Who is calling: the address and user agent of a request."""

from __future__ import annotations

from typing import Any


def client_ip(ctx: Any) -> str | None:
    forwarded = ctx.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    client = getattr(ctx, "client", None)
    return client.host if client else None


def client_info(ctx: Any) -> tuple[str | None, str | None]:
    if ctx is None:
        return None, None
    return client_ip(ctx), (ctx.headers.get("user-agent") or "")[:500]
