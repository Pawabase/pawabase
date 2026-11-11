"""Several server processes acting as one server.

``serve`` can run one server process per CPU (``server_processes``). They share the listening sockets, so the kernel spreads
connections between them, and each keeps its own in-memory caches and counters. This module is what keeps them one server:

* :func:`announce` tells the other processes something changed (an environment's definitions, mounted code, channel rules), so a
  change made through one process is seen by the next request whichever process takes it.
* :func:`gather` asks every process the same question and returns all the answers, for what Studio inspects: realtime connections,
  gateway counters, a flush of request metrics before they are read.
* :meth:`Cluster.acquire` / :meth:`Cluster.release` count plan limits (connections per environment, per person, per project) across
  every process, so N processes never allow N times a limit. A process that dies stops counting: its holdings are dropped as soon
  as its heartbeat lapses.

With one process (the default, and always without Redis) the cluster is inert: :func:`announce` does nothing, :func:`gather` asks only
this process, and the counters are never used. Nothing here runs or costs anything then.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import secrets
import socket
from collections.abc import Awaitable, Callable
from typing import Any

import redis.asyncio as aioredis

logger = logging.getLogger("pawabase.cluster")

Handler = Callable[[dict[str, Any]], Awaitable[Any] | Any]

#: What a kind of message does in any process, for module-level state (the environment caches). Anything that belongs to one
#: application (its realtime, its Studio scope) registers on that application's cluster with :meth:`Cluster.on` instead.
HANDLERS: dict[str, Handler] = {}

HEARTBEAT_SECONDS = 3.0
ALIVE_SECONDS = 10
GATHER_TIMEOUT = 1.5

# Count one more holder of a limit unless the live holders already reach the ceiling. Holders whose process has stopped beating are
# dropped first, so a crashed process cannot keep capacity taken. KEYS[1]: the limit's hash of member -> count. ARGV: member, ceiling,
# the prefix of the members' heartbeat keys.
_ACQUIRE = """
local total = 0
local holders = redis.call('HGETALL', KEYS[1])
for i = 1, #holders, 2 do
  if redis.call('EXISTS', ARGV[3] .. holders[i]) == 1 then
    total = total + tonumber(holders[i + 1])
  else
    redis.call('HDEL', KEYS[1], holders[i])
  end
end
local ceiling = tonumber(ARGV[2])
if ceiling > 0 and total >= ceiling then
  return 0
end
redis.call('HINCRBY', KEYS[1], ARGV[1], 1)
return 1
"""

_RELEASE = """
local left = redis.call('HINCRBY', KEYS[1], ARGV[1], -1)
if left <= 0 then
  redis.call('HDEL', KEYS[1], ARGV[1])
end
return left
"""

_HELD = """
local total = 0
local holders = redis.call('HGETALL', KEYS[1])
for i = 1, #holders, 2 do
  if redis.call('EXISTS', ARGV[1] .. holders[i]) == 1 then
    total = total + tonumber(holders[i + 1])
  end
end
return total
"""


def handles(kind: str) -> Callable[[Handler], Handler]:
    """Register what every process does when another one announces *kind*, for module-level state."""

    def register(handler: Handler) -> Handler:
        HANDLERS[kind] = handler
        return handler

    return register


async def _run(handler: Handler | None, payload: dict[str, Any]) -> Any:
    if handler is None:
        return None
    result = handler(payload)
    if asyncio.iscoroutine(result) or isinstance(result, Awaitable):
        result = await result
    return result


class Cluster:
    """This process's place among the server processes. Inert unless there are several and Redis connects them.

    Args:
        size: How many server processes ``serve`` runs.
        index: This process's place among them, from 0. Process 0 does what must happen once (see :attr:`primary`).
        redis_url: Where the processes meet. Without it the cluster stays inert whatever *size* says.
        namespace: Keeps one deployment's processes apart from another's on a shared Redis.
    """

    def __init__(
        self,
        *,
        size: int = 1,
        index: int = 0,
        redis_url: str = "",
        namespace: str = "pawabase",
        client: Any = None,
    ) -> None:
        self.size = max(1, size)
        self.index = index
        self.active = self.size > 1 and bool(redis_url or client is not None)
        self.redis_url = redis_url
        #: A Redis client to use instead of connecting to *redis_url* (tests hand in a fake one).
        self._client = client
        self.member = f"{socket.gethostname()}-{os.getpid()}-{secrets.token_hex(3)}"
        self.prefix = f"{namespace}:cluster"
        self._redis: Any = None
        self._pubsub: Any = None
        self._tasks: list[asyncio.Task] = []
        self._replies: dict[str, tuple[asyncio.Future, list[Any], int]] = {}
        self._scripts: dict[str, Any] = {}
        self.handlers: dict[str, Handler] = {}

    def on(self, kind: str, handler: Handler | None = None) -> Any:
        """Register what this process does for *kind*, announced or gathered. Usable as a decorator."""

        def register(fn: Handler) -> Handler:
            self.handlers[kind] = fn
            return fn

        return register(handler) if handler is not None else register

    def handler(self, kind: str) -> Handler | None:
        return self.handlers.get(kind) or HANDLERS.get(kind)

    @property
    def primary(self) -> bool:
        """Whether this process does the once-per-server work: the default environment, the configuration audit, status probes."""
        return self.index == 0

    # ── lifecycle ────────────────────────────────────────────────────────

    async def start(self) -> None:
        if not self.active:
            return
        self._redis = self._client or aioredis.from_url(self.redis_url, decode_responses=True)
        self._scripts = {
            "acquire": self._redis.register_script(_ACQUIRE),
            "release": self._redis.register_script(_RELEASE),
            "held": self._redis.register_script(_HELD),
        }
        await self._beat()
        self._pubsub = self._redis.pubsub(ignore_subscribe_messages=True)
        await self._pubsub.subscribe(self._bus, self._inbox(self.member))
        self._tasks = [
            asyncio.create_task(self._listen(), name="cluster-listen"),
            asyncio.create_task(self._heartbeat(), name="cluster-heartbeat"),
        ]
        logger.info("server process %d of %d joined as %s", self.index + 1, self.size, self.member)

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
            with contextlib.suppress(BaseException):
                await task
        self._tasks = []
        if self._redis is not None:
            with contextlib.suppress(Exception):
                await self._redis.delete(self._alive(self.member))
                await self._redis.srem(self._members, self.member)
            if self._pubsub is not None:
                with contextlib.suppress(Exception):
                    await self._pubsub.aclose()
            if self._client is None:
                with contextlib.suppress(Exception):
                    await self._redis.aclose()
        self._redis = self._pubsub = None

    @property
    def _bus(self) -> str:
        return f"{self.prefix}:bus"

    @property
    def _members(self) -> str:
        return f"{self.prefix}:members"

    def _inbox(self, member: str) -> str:
        return f"{self.prefix}:inbox:{member}"

    def _alive(self, member: str) -> str:
        return f"{self.prefix}:alive:{member}"

    async def _beat(self) -> None:
        await self._redis.set(self._alive(self.member), "1", ex=ALIVE_SECONDS)
        await self._redis.sadd(self._members, self.member)

    async def _heartbeat(self) -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            try:
                await self._beat()
            except Exception:  # noqa: BLE001 - Redis can blink; the next beat tries again
                logger.warning("cluster heartbeat failed", exc_info=True)

    async def others(self) -> list[str]:
        """The other server processes that are alive now."""
        if not self.active or self._redis is None:
            return []
        members = await self._redis.smembers(self._members)
        others = [m for m in members if m != self.member]
        if not others:
            return []
        alive = await self._redis.mget([self._alive(m) for m in others])
        dead = [m for m, flag in zip(others, alive, strict=True) if flag is None]
        if dead:
            await self._redis.srem(self._members, *dead)
        return [m for m, flag in zip(others, alive, strict=True) if flag is not None]

    # ── messages ─────────────────────────────────────────────────────────

    async def _listen(self) -> None:
        while True:
            try:
                async for message in self._pubsub.listen():
                    if message.get("type") != "message":
                        continue
                    try:
                        data = json.loads(message["data"])
                    except (TypeError, ValueError):
                        continue
                    if "reply_to" in data:
                        self._receive_reply(data)
                    elif data.get("from") != self.member:
                        asyncio.create_task(self._answer(data))
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - reconnect and keep listening
                logger.warning("cluster bus lost; reconnecting", exc_info=True)
                await asyncio.sleep(1.0)
                with contextlib.suppress(Exception):
                    await self._pubsub.subscribe(self._bus, self._inbox(self.member))

    async def _answer(self, data: dict[str, Any]) -> None:
        kind, payload = data.get("kind", ""), data.get("payload") or {}
        try:
            result = await _run(self.handler(kind), payload)
            error = None
        except Exception as exc:  # noqa: BLE001 - one process failing must not silence the others' answers
            logger.exception("cluster %s failed", kind)
            result, error = None, str(exc)
        if data.get("id"):
            reply = {
                "reply_to": data["id"],
                "member": self.member,
                "result": result,
                "error": error,
            }
            with contextlib.suppress(Exception):
                await self._redis.publish(self._inbox(data["from"]), json.dumps(reply, default=str))

    def _receive_reply(self, data: dict[str, Any]) -> None:
        pending = self._replies.get(data["reply_to"])
        if pending is None:
            return
        future, results, expected = pending
        if data.get("error") is None:
            results.append(data.get("result"))
        else:
            results.append(None)
        if len(results) >= expected and not future.done():
            future.set_result(None)

    def announce(self, kind: str, payload: dict[str, Any] | None = None) -> None:
        """Tell the other processes *kind* happened. Returns at once; callable from sync code. Inert with one process."""
        if not self.active or self._redis is None:
            return
        message = json.dumps(
            {"kind": kind, "payload": payload or {}, "from": self.member}, default=str
        )
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.create_task(self._publish(self._bus, message))

    async def _publish(self, channel: str, message: str) -> None:
        try:
            await self._redis.publish(channel, message)
        except Exception:  # noqa: BLE001 - the others still see the change within env_state_ttl
            logger.warning("cluster announce failed", exc_info=True)

    async def gather(
        self,
        kind: str,
        payload: dict[str, Any] | None = None,
        *,
        here: bool = True,
        timeout: float = GATHER_TIMEOUT,
    ) -> list[Any]:
        """Run *kind* in every other server process, and in this one unless *here* is off, and return the answers (this process's
        first)."""
        payload = payload or {}
        mine = await _run(self.handler(kind), payload) if here else None
        if not self.active or self._redis is None:
            return [mine] if here else []
        alone = [mine] if here else []
        try:
            others = await self.others()
        except Exception:  # noqa: BLE001
            logger.warning(
                "cluster gather could not list processes; answering alone", exc_info=True
            )
            return alone
        if not others:
            return alone
        request_id = secrets.token_hex(8)
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        results: list[Any] = []
        self._replies[request_id] = (future, results, len(others))
        try:
            message = {"kind": kind, "payload": payload, "from": self.member, "id": request_id}
            await self._redis.publish(self._bus, json.dumps(message, default=str))
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(future, timeout)
        except Exception:  # noqa: BLE001
            logger.warning(
                "cluster gather %s failed; answering with what arrived", kind, exc_info=True
            )
        finally:
            self._replies.pop(request_id, None)
        return [*alone, *[r for r in results if r is not None]]

    # ── counted limits ───────────────────────────────────────────────────

    def _limit(self, key: str) -> str:
        return f"{self.prefix}:held:{key}"

    async def acquire(self, key: str, ceiling: int) -> bool | None:
        """Take one of *ceiling* slots of *key* across every process. ``None`` when Redis did not answer (the caller counts alone)."""
        try:
            taken = await self._scripts["acquire"](
                keys=[self._limit(key)], args=[self.member, ceiling, f"{self.prefix}:alive:"]
            )
        except Exception:  # noqa: BLE001
            logger.warning("cluster limit %s could not be counted", key, exc_info=True)
            return None
        return bool(taken)

    async def release(self, key: str) -> None:
        with contextlib.suppress(Exception):
            await self._scripts["release"](keys=[self._limit(key)], args=[self.member])

    async def held(self, key: str) -> int | None:
        """How many slots of *key* the live processes hold together, or ``None`` when Redis did not answer."""
        try:
            return int(
                await self._scripts["held"](keys=[self._limit(key)], args=[f"{self.prefix}:alive:"])
            )
        except Exception:  # noqa: BLE001
            return None


_current = Cluster()


def current() -> Cluster:
    """This process's cluster (inert until a server process sets its own)."""
    return _current


def use(cluster: Cluster) -> Cluster:
    global _current
    _current = cluster
    return cluster


def announce(kind: str, payload: dict[str, Any] | None = None) -> None:
    _current.announce(kind, payload)


async def gather(
    kind: str, payload: dict[str, Any] | None = None, *, here: bool = True
) -> list[Any]:
    return await _current.gather(kind, payload, here=here)


def of(app: Any) -> Cluster:
    """The cluster of *app*, or this process's when it has none."""
    found = app.state.get("cluster") if app is not None else None
    return found if isinstance(found, Cluster) else _current


async def flush_metrics(app: Any) -> None:
    """Write the request metrics every server process is still holding, so a report read now includes the last few seconds."""
    rollup = app.state.get("request_rollup") if app is not None else None
    if rollup is not None:
        await rollup.flush()
    await of(app).gather("metrics.flush", here=False)


# ── merging answers ──────────────────────────────────────────────────────


def merge_sum(answers: list[Any]) -> Any:
    """Combine reports from several processes: numbers add up, nested reports merge the same way, lists of names are unioned,
    flags are true when any is, and anything else keeps this process's value."""
    answers = [a for a in answers if a is not None]
    if not answers:
        return None
    first = answers[0]
    if isinstance(first, bool):
        return any(bool(a) for a in answers)
    if isinstance(first, (int, float)):
        return sum(a for a in answers if isinstance(a, (int, float)) and not isinstance(a, bool))
    if isinstance(first, dict):
        keys: list[str] = []
        for answer in answers:
            for key in answer if isinstance(answer, dict) else ():
                if key not in keys:
                    keys.append(key)
        return {
            key: merge_sum([a.get(key) for a in answers if isinstance(a, dict)]) for key in keys
        }
    if isinstance(first, list) and all(
        isinstance(x, str) for a in answers if isinstance(a, list) for x in a
    ):
        return sorted({x for a in answers if isinstance(a, list) for x in a})
    return first


def process_count(settings: Any) -> int:
    """How many server processes ``serve`` should run: ``server_processes``, with 0 meaning one per CPU this machine gives us. More
    than one needs Redis (where the processes meet) and PostgreSQL; without them it is one, with a warning saying why."""
    wanted = int(getattr(settings, "server_processes", 1) or 0)
    if wanted == 1:
        return 1
    if wanted <= 0:
        wanted = available_cpus()
    if wanted <= 1:
        return 1
    if not getattr(settings, "redis_url", ""):
        logger.warning(
            "server_processes=%s needs redis_url to keep the processes in step; running one process",
            wanted,
        )
        return 1
    if not str(getattr(settings, "database_url", "")).startswith(("postgres://", "postgresql://")):
        logger.warning("server_processes=%s needs PostgreSQL; running one process", wanted)
        return 1
    return min(wanted, 64)


def available_cpus() -> int:
    """The CPUs this process may use: its affinity, and the container's CPU quota when there is one."""
    count = os.cpu_count() or 1
    if hasattr(os, "sched_getaffinity"):
        with contextlib.suppress(OSError):
            count = len(os.sched_getaffinity(0))
    with contextlib.suppress(OSError, ValueError):
        with open("/sys/fs/cgroup/cpu.max") as handle:
            quota, period = handle.read().split()[:2]
        if quota != "max":
            count = min(count, max(1, -(-int(quota) // int(period))))
    return max(1, count)
