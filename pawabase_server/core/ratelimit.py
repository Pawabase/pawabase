"""Sillo's rate limiter, applied to single routes."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from sillo import json as json_response
from sillo.middleware.base import BaseMiddleware
from sillo.security import RateLimitConfig, RateLimitMiddleware, RedisBackend
from sillo.security.ratelimit.backends.base import RateLimitResult
from sillo.security.ratelimit.backends.redis import _LUA_SET
from sillo.security.ratelimit.strategies.token_bucket import TokenBucketStrategy

from pawabase_server.core import redis as shared_redis
from pawabase_server.core.namespace import scoped
from pawabase_server.core.telemetry import note


class RouteRateLimit(BaseMiddleware):
    """Sillo's rate limiter, applied to one route.

    Sillo's :class:`~sillo.security.RateLimitMiddleware` is application
    middleware. Its ``check`` method holds the counting and backend logic, so a
    route-level wrapper uses that and answers with the same 429 body and
    headers Sillo does.
    """

    def __init__(
        self,
        *,
        limit: int,
        window: int,
        namespace: str,
        backend: Any = "memory",
        applies: Callable[[Any], bool] | None = None,
    ) -> None:
        super().__init__()
        #: When set, only requests it says yes to are counted (and limited); the rest pass straight through.
        self.applies = applies
        self.limiter = atomic_bucket(
            RateLimitMiddleware(
                RateLimitConfig(
                    limit=limit,
                    window=window,
                    namespace=namespace,
                    backend=backend,
                    key_func=_client_key,
                )
            )
        )

    async def dispatch(self, ctx, call_next):
        if self.applies is not None and not self.applies(ctx):
            return await call_next()
        result = await self.limiter.check(ctx)
        if result is not None and not result.allowed:
            retry_after = max(int(result.retry_after), 1)
            note("rate_limited", True)
            return json_response(
                {
                    "error": "rate_limit_exceeded",
                    "message": "Too many requests. Slow down and retry later.",
                    "retry_after": retry_after,
                },
                status_code=429,
                headers={
                    "Retry-After": str(retry_after),
                    "X-RateLimit-Limit": str(result.limit),
                    "X-RateLimit-Remaining": "0",
                },
            )
        response = await call_next()
        if result is not None and response is not None and hasattr(response, "headers"):
            try:
                response.headers["X-RateLimit-Limit"] = str(result.limit)
                response.headers["X-RateLimit-Remaining"] = str(result.remaining)
            except Exception:
                pass
        return response


def _client_key(ctx) -> str:
    """Rate-limit per user when signed in, else per client address."""
    user = ctx.scope.get("user")
    if user is not None and getattr(user, "is_authenticated", False):
        return f"user:{user.identity}"
    forwarded = ctx.headers.get("x-forwarded-for")
    if forwarded:
        return f"ip:{forwarded.split(',')[0].strip()}"
    client = ctx.scope.get("client")
    return f"ip:{client[0] if client else 'unknown'}"


# The whole token-bucket step in Redis, in one call. Sillo's own Redis limiter reads the state (one round trip), works out the new
# one in Python and writes it back (a second round trip), and two requests that read before either writes both pass on the same tokens.
# This script reads, refills, takes the tokens and writes in one go, so a request costs one round trip and the count is exact.
# State is stored in the same JSON form as before ({"tokens": .., "last": ..}), so buckets already in Redis carry over.
_LUA_BUCKET = """
local limit = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local cost = tonumber(ARGV[3])
local now = tonumber(ARGV[4])
local ttl = tonumber(ARGV[5])
local rate = limit / window
local tokens = limit
local last = now
local raw = redis.call('GET', KEYS[1])
if raw then
  local ok, state = pcall(cjson.decode, raw)
  if ok and type(state) == 'table' and state.tokens and state.last then
    tokens = tonumber(state.tokens)
    last = tonumber(state.last)
  end
end
tokens = math.min(limit, tokens + (now - last) * rate)
if tokens < cost then
  return {0, tostring(tokens), tostring((cost - tokens) / rate)}
end
tokens = tokens - cost
redis.call('SET', KEYS[1], cjson.encode({tokens = tokens, last = now}), 'EX', ttl)
return {1, tostring(tokens), '0'}
"""


class AtomicTokenBucket(TokenBucketStrategy):
    """Sillo's token bucket, decided in one atomic Redis call when the backend can (``SharedRedisBackend``); otherwise unchanged."""

    async def hit(self, backend, key, limit, window, cost=1, now=None):  # noqa: ANN001
        bucket = getattr(backend, "bucket", None)
        if bucket is None:
            return await super().hit(backend, key, limit, window, cost=cost, now=now)
        now = now if now is not None else time.time()
        allowed, tokens, wait = await bucket(key, limit, window, cost, now)
        rate = limit / window
        if not allowed:
            return RateLimitResult(
                allowed=False,
                limit=limit,
                remaining=max(int(tokens), 0),
                reset_at=now + wait,
                retry_after=int(wait) + 1,
            )
        return RateLimitResult(
            allowed=True,
            limit=limit,
            remaining=max(int(tokens), 0),
            reset_at=now + (limit - tokens) / rate,
            retry_after=0,
        )


def atomic_bucket(limiter: RateLimitMiddleware) -> RateLimitMiddleware:
    """*limiter* counting with :class:`AtomicTokenBucket` (only the token-bucket strategy is replaced)."""
    if isinstance(limiter._strategy, TokenBucketStrategy):
        limiter._strategy = AtomicTokenBucket()
    return limiter


class SharedRedisBackend(RedisBackend):
    """Sillo's Redis rate-limit backend on this process's shared, bounded Redis pool.

    Sillo's own ``RedisBackend`` opens a client (and so a pool of connections) every time one is made, and Pawabase makes one for every
    limited route and resource. This one is given the shared client instead, and there is one of it per process and URL.
    """

    def __init__(self, client, prefix: str = "sillo:ratelimit:") -> None:  # noqa: ANN001 - redis.asyncio.Redis
        self._prefix = prefix
        self._client = client
        self._script = client.register_script(_LUA_SET)
        self._bucket_script = client.register_script(_LUA_BUCKET)

    async def bucket(self, key: str, limit: int, window: int, cost: int, now: float) -> tuple[bool, float, float]:
        """Take *cost* tokens from the bucket at *key*, in one Redis call: ``(allowed, tokens left, seconds until enough)``."""
        reply = await self._bucket_script(
            keys=[self._key(key)], args=[limit, window, cost, repr(now), window * 2]
        )
        return bool(int(reply[0])), float(reply[1]), float(reply[2])


_backends: dict[str, SharedRedisBackend] = {}


def shared_backend(redis_url: str) -> SharedRedisBackend:
    """The one rate-limit backend of this process for *redis_url*."""
    client = shared_redis.client(redis_url)
    found = _backends.get(redis_url)
    if found is None or found._client is not client:  # a new client: the last one was closed or replaced
        found = _backends[redis_url] = SharedRedisBackend(client)
    return found


def reset_backends() -> None:
    """Forget the shared backends (they follow the shared Redis clients, which tests replace)."""
    _backends.clear()


def rate_limit_middleware(
    settings: dict[str, Any] | None,
    namespace: str,
    redis_url: str,
    *,
    applies: Callable[[Any], bool] | None = None,
) -> list[Any]:
    if not settings or not settings.get("limit"):
        return []
    backend: Any = "memory"
    if redis_url:
        backend = shared_backend(redis_url)
    return [
        RouteRateLimit(
            limit=int(settings["limit"]),
            window=int(settings.get("window", 60)),
            namespace=scoped(namespace),
            backend=backend,
            applies=applies,
        )
    ]
