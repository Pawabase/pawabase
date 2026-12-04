"""One bounded, measured Redis connection pool per server process and per kind of client.

Before this, every part of the server that talked to Redis built a client of its own: the key cache, the platform cache, quotas, the
cluster, the captcha store, and a new rate-limit backend for *every* limited route and resource. Each client owns a pool, and redis-py's
default pool refuses a request with ``MaxConnectionsError`` at 100 connections instead of making it wait. So connections multiplied with the
number of limiters, and the one pool every request goes through (the key lookup) turned a busy moment into HTTP errors.

Now there is one pool per process for raw (bytes) clients and one for text clients (``decode_responses``), each

* **bounded** (``redis_pool_max``): a process can never hold more than that many connections to Redis, however many limiters it has;
* **blocking** (``redis_pool_timeout``): when every connection is busy a call waits for one, up to that many seconds, and only then fails;
* **measured**: connections in use, waiting callers, wait time, and acquisition failures, for :func:`stats`;
* **bounded in time** (socket and connect timeouts) and **checked** while idle (``health_check_interval``), so a dead connection is replaced
  before a request meets it.

``configure`` is called once at startup with the settings; clients made before that use the defaults below. ``close_all`` is called at
shutdown. Nothing here changes what the server asks Redis for.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

import redis.asyncio as aioredis
from redis.asyncio import BlockingConnectionPool
from redis.exceptions import ConnectionError as RedisConnectionError

logger = logging.getLogger("pawabase.redis")


@dataclass(slots=True)
class Limits:
    """How a process's Redis pools are sized and timed. All of it comes from the settings (``redis_*``)."""

    pool_max: int = 40
    pool_timeout: float = 2.0
    socket_timeout: float = 5.0
    connect_timeout: float = 2.0
    health_check_seconds: int = 30


_limits = Limits()
_pools: dict[tuple[str, bool], MeteredPool] = {}
_clients: dict[tuple[str, bool], aioredis.Redis] = {}


class MeteredPool(BlockingConnectionPool):
    """A blocking pool that counts how it is used: who is waiting, how long, and who gave up."""

    def __init__(self, *args: Any, label: str = "redis", **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.label = label
        self.waiting = 0
        self.acquired = 0
        self.failed = 0
        self.wait_seconds = 0.0
        self.longest_wait = 0.0

    async def get_connection(self, *args: Any, **kwargs: Any) -> Any:
        started = time.perf_counter()
        self.waiting += 1
        try:
            connection = await super().get_connection(*args, **kwargs)
        except RedisConnectionError:
            self.failed += 1
            raise
        finally:
            self.waiting -= 1
            waited = time.perf_counter() - started
            self.wait_seconds += waited
            self.longest_wait = max(self.longest_wait, waited)
        self.acquired += 1
        return connection

    def snapshot(self) -> dict[str, Any]:
        in_use = len(getattr(self, "_in_use_connections", ()))
        created = getattr(self, "_connection_count", None)
        if created is None:  # a redis-py that keeps the list instead of a count
            created = in_use + len(getattr(self, "_available_connections", ()))
        return {
            "pool": self.label,
            "max": self.max_connections,
            "open": created,
            "in_use": in_use,
            "waiting": self.waiting,
            "acquired": self.acquired,
            "acquire_failures": self.failed,
            "avg_wait_ms": round(1000 * self.wait_seconds / self.acquired, 3) if self.acquired else 0.0,
            "longest_wait_ms": round(1000 * self.longest_wait, 1),
        }


def configure(settings: Any) -> Limits:
    """Read the pool limits from the settings. Pools made later use them; pools already made keep theirs."""
    global _limits
    _limits = Limits(
        pool_max=max(1, int(getattr(settings, "redis_pool_max", 40))),
        pool_timeout=max(0.05, float(getattr(settings, "redis_pool_timeout", 2.0))),
        socket_timeout=max(0.1, float(getattr(settings, "redis_socket_timeout", 5.0))),
        connect_timeout=max(0.1, float(getattr(settings, "redis_connect_timeout", 2.0))),
        health_check_seconds=max(0, int(getattr(settings, "redis_health_check_seconds", 30))),
    )
    return _limits


def limits() -> Limits:
    return _limits


def client(url: str, *, decode_responses: bool = False) -> aioredis.Redis:
    """This process's shared client for *url*: the same object, and so the same bounded pool, however often it is asked for."""
    key = (url, decode_responses)
    found = _clients.get(key)
    if found is not None:
        return found
    pool = MeteredPool.from_url(
        url,
        label="text" if decode_responses else "raw",
        max_connections=_limits.pool_max,
        timeout=_limits.pool_timeout,
        socket_timeout=_limits.socket_timeout,
        socket_connect_timeout=_limits.connect_timeout,
        health_check_interval=_limits.health_check_seconds,
        decode_responses=decode_responses,
    )
    _pools[key] = pool
    _clients[key] = aioredis.Redis(connection_pool=pool)
    return _clients[key]


def stats() -> list[dict[str, Any]]:
    """Where every pool of this process stands right now."""
    return [pool.snapshot() for pool in _pools.values()]


async def close_all() -> None:
    """Close every client and pool of this process. Safe to call twice."""
    clients = list(_clients.values())
    pools = list(_pools.values())
    _clients.clear()
    _pools.clear()
    for item in clients:
        try:
            await item.aclose()
        except Exception as exc:  # noqa: BLE001 - shutting down: nothing useful to do with a failed close
            logger.debug("closing a Redis client failed: %s", exc)
    for pool in pools:
        try:
            await pool.aclose()
        except Exception as exc:  # noqa: BLE001
            logger.debug("closing a Redis pool failed: %s", exc)


def reset() -> None:
    """Forget every client without closing it. For tests that build a fresh app."""
    _clients.clear()
    _pools.clear()
