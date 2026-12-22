"""Fixed-window rate limits for single routes, counted in Redis (or in memory without it).

A limit is ``(limit, window seconds)`` under a namespace; the key is the namespace plus the caller's address, so one client's burst
never slows another. A refused request gets the old server's 429 body and ``Retry-After``.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any

from redis.asyncio import Redis
from sillo import HttpContext, json

from idhub.platform.clientinfo import client_ip


class Limiter:
    def __init__(self, redis: Redis | None) -> None:
        self.redis = redis
        self._memory: dict[str, tuple[int, float]] = {}

    async def hit(self, key: str, limit: int, window: int) -> tuple[bool, int, int]:
        """Count one request. Returns ``(allowed, remaining, retry_after seconds)``."""
        now = time.time()
        slot = int(now // window)
        bucket = f"idhub:rl:{key}:{slot}"
        if self.redis is not None:
            count = int(await self.redis.incr(bucket))
            if count == 1:
                await self.redis.expire(bucket, window + 1)
        else:
            held = self._memory.get(bucket)
            count = (held[0] if held else 0) + 1
            self._memory[bucket] = (count, now + window)
            if len(self._memory) > 50_000:
                self._memory = {k: v for k, v in self._memory.items() if v[1] > now}
        retry_after = max(1, int((slot + 1) * window - now))
        return count <= limit, max(0, limit - count), retry_after


def limited(limiter_of: Callable[[HttpContext], Limiter], namespace: str, limit: int, window: int) -> Callable[..., Awaitable[Any]]:
    """Route middleware: refuse with 429 past *limit* requests per *window* seconds from one address."""

    async def middleware(ctx: HttpContext, call_next: Callable[[], Awaitable[Any]]) -> Any:
        allowed, remaining, retry_after = await limiter_of(ctx).hit(f"{namespace}:{client_ip(ctx)}", limit, window)
        if not allowed:
            return json(
                {"error": "rate_limit_exceeded", "message": "Too many requests. Slow down and retry later.", "retry_after": retry_after},
                status_code=429,
                headers={"Retry-After": str(retry_after), "X-RateLimit-Limit": str(limit), "X-RateLimit-Remaining": "0"},
            )
        return await call_next()

    return middleware
