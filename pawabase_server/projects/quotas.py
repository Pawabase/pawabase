"""A project's plan limits beyond request rates: how much it may have, and how much it may do in a month.

A project's ``limits`` (set by whoever administers the installation: the command line, or Pawabase Cloud through the runtime agent)
name the most of each thing it may hold. The request limits (``daily_request_limit``, ``rate_limit``, …) live at the edge
(``edge/limits.py``). This module enforces the rest, each where the thing is
made or used:

* **Counts** (API keys, webhooks, inbound hooks, schedules, environments, backups, users): counted across the project's environments
  when one more is made. A count is exact; making things is rare enough for the query not to matter.
* **Monthly metering** (flow runs): a :class:`UsageCounter` row per project, metric and month, seeded from the
  run records the first time it is needed. Each process leases a few units at a time with one atomic ``UPDATE``, so a busy project does
  not contend on its row; at worst a few leased units per process go unused at the end of a month.
* **Stored bytes**: a gauge, changed by the size difference of every write and delete (:class:`MeteredBucket`), and recounted from the
  storage itself when it is missing or when asked.
* **Database bytes**: the environment's measured size, cached for a minute; writes that add data are refused while it is over.

The checks read ``project_id`` and ``project_limits`` from what they are given: an environment's state, or (in identity, which
does not hold a state) its :class:`~pawabase_server.identity.environment.AuthConfig`, which carries the same two.

Zero or absent means unlimited. A refusal is :class:`QuotaExceeded`: ``403`` with the code ``quota_exceeded`` and the limit, the
allowance and the usage in ``details``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from sillo.storage import Bucket, FileNotFound, StorageError, Stored, normalise
from tortoise.exceptions import IntegrityError
from tortoise.expressions import F

from pawabase_server.core.errors import PawabaseError
from pawabase_server.db.models import (
    ApiKey,
    AuthUser,
    BackupSnapshot,
    Environment,
    InboundHook,
    JobRun,
    MailLog,
    MetricCounter,
    MfaFactor,
    Schedule,
    SessionInfo,
    UsageCounter,
    WebhookEndpoint,
)
from pawabase_server.db.models import (
    Bucket as BucketRecord,
)
from pawabase_server.db.models import FlowRun as FlowRunRecord
from pawabase_server.observability.request_metrics import BANDWIDTH_METRIC, REQUESTS_METRIC
from pawabase_server.projects.catalogue import LIMITS

logger = logging.getLogger("pawabase.quotas")

#: What a limit counts, for messages.
NOUNS = {
    "max_api_keys": "API keys",
    "max_webhooks": "webhooks",
    "max_inbound_hooks": "inbound hooks",
    "max_scheduled_jobs": "schedules",
    "max_environments": "environments",
    "max_backups": "backups",
    "max_active_users": "users",
    "max_users_per_month": "monthly active users",
    "max_auth_sessions_per_user": "sessions per user",
    "max_mfa_factors_per_user": "second factors per user",
    "max_auth_providers": "sign-in providers",
    "max_flow_runs_per_month": "flow runs this month",
    "max_storage_bytes": "bytes of storage",
    "max_upload_bytes": "bytes in one upload",
    "max_database_bytes": "bytes of database",
    "max_realtime_channels": "realtime channels in use",
    "max_buckets": "storage buckets",
    "max_user_api_keys_per_user": "API keys per user",
    "max_emails_per_month": "emails this month",
    "max_pawabase_emails_per_month": "emails this month through Pawabase mail",
    "max_realtime_messages_per_month": "realtime messages this month",
    "monthly_bandwidth_bytes": "bytes of bandwidth this month",
    "max_queued_jobs": "jobs waiting to run",
    "builder_messages_per_month": "AI builder messages this month",
    "builder_extra_per_month": "extra AI builder messages this month",
}


#: The same, for exactly one ("allows 1 environment").
ONE = {
    "max_api_keys": "API key",
    "max_webhooks": "webhook",
    "max_inbound_hooks": "inbound hook",
    "max_scheduled_jobs": "schedule",
    "max_environments": "environment",
    "max_backups": "backup",
    "max_active_users": "user",
    "max_auth_providers": "sign-in provider",
    "max_buckets": "storage bucket",
}


class QuotaExceeded(PawabaseError):
    """The project's plan does not allow this."""

    status = 403
    code = "quota_exceeded"

    def __init__(self, limit: str, allowed: int, used: int) -> None:
        noun = ONE[limit] if allowed == 1 and limit in ONE else NOUNS.get(limit, limit)
        super().__init__(
            f"This project's plan allows {allowed:,} {noun}; it has {used:,}.",
            hint="Remove some, or move the project to a larger plan.",
            details={"limit": limit, "allowed": allowed, "used": used},
        )


def allowance(limits: dict[str, Any] | None, name: str) -> int:
    """The limit *name* in *limits*, or 0 (unlimited). Malformed values count as unlimited and are logged, never raised."""
    value = (limits or {}).get(name) or 0
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        logger.error("ignoring invalid project limit %s=%r", name, value)
        return 0
    return value


def require_room(name: str, allowed: int, used: int, adding: int = 1) -> None:
    if allowed and used + adding > allowed:
        raise QuotaExceeded(name, allowed, used)


def month(now: datetime | None = None) -> tuple[str, datetime]:
    now = now or datetime.now(UTC)
    return now.strftime("%Y-%m"), datetime(now.year, now.month, 1, tzinfo=UTC)


async def environment_names(project_id: str) -> list[str]:
    return list(await Environment.filter(project_id=project_id).values_list("name", flat=True))


# ── counts ──────────────────────────────────────────────────────────────


async def _waiting_jobs(project_id: str) -> int:
    """Jobs of the project's environments not yet started (queued or delayed). Environment names are unique across the installation."""
    return await JobRun.filter(
        env__in=await environment_names(project_id), status__in=("queued", "delayed")
    ).count()


async def _definitions(model: Any, project_id: str) -> int:
    return await model.filter(environment__project_id=project_id).count()


COUNTERS: dict[str, Callable[[str], Awaitable[int]]] = {
    "max_api_keys": lambda pid: ApiKey.filter(project_id=pid, revoked_at=None).count(),
    "max_webhooks": lambda pid: _definitions(WebhookEndpoint, pid),
    "max_inbound_hooks": lambda pid: _definitions(InboundHook, pid),
    "max_scheduled_jobs": lambda pid: _definitions(Schedule, pid),
    "max_environments": lambda pid: Environment.filter(project_id=pid).count(),
    "max_buckets": lambda pid: _definitions(BucketRecord, pid),
    "max_queued_jobs": lambda pid: _waiting_jobs(pid),
}


async def check_count(state: Any, name: str, adding: int = 1) -> None:
    """Refuse making *adding* more of what *name* counts when the project would go over its plan."""
    allowed = allowance(state.project_limits, name)
    if not allowed or not state.project_id:
        return
    require_room(name, allowed, await COUNTERS[name](state.project_id), adding)


async def check_project_count(project: Any, name: str, adding: int = 1) -> None:
    """:func:`check_count` for a :class:`~pawabase_server.db.models.Project` (making an environment, before it has a state)."""
    allowed = allowance(project.limits, name)
    if allowed:
        require_room(name, allowed, await COUNTERS[name](project.id), adding)


async def check_backups(state: Any) -> None:
    allowed = allowance(state.project_limits, "max_backups")
    if not allowed or not state.project_id:
        return
    names = await environment_names(state.project_id)
    used = await BackupSnapshot.filter(env__in=names).exclude(status="failed").count()
    require_room("max_backups", allowed, used)


async def oldest_backup_to_replace(state: Any) -> Any | None:
    """For a scheduled backup at the limit: the oldest unpinned snapshot to make room with, or ``None`` when there is room."""
    allowed = allowance(state.project_limits, "max_backups")
    if not allowed or not state.project_id:
        return None
    names = await environment_names(state.project_id)
    snapshots = BackupSnapshot.filter(env__in=names).exclude(status="failed")
    if await snapshots.count() < allowed:
        return None
    oldest = await snapshots.filter(pinned=False).order_by("created_at").first()
    if oldest is None:
        raise QuotaExceeded("max_backups", allowed, await snapshots.count())
    return oldest


async def check_users(state: Any, env: str) -> None:
    allowed = allowance(state.project_limits, "max_active_users")
    if not allowed or not state.project_id:
        return
    names = await environment_names(state.project_id) or [env]
    used = await AuthUser.filter(env__in=names, deleted_at=None).count()
    require_room("max_active_users", allowed, used)


async def check_monthly_user(state: Any, user: Any) -> None:
    """A sign-in by a user not yet active this month counts against ``max_users_per_month``; one already counted is free."""
    allowed = allowance(state.project_limits, "max_users_per_month")
    if not allowed or not state.project_id:
        return
    _, start = month()
    if await SessionInfo.filter(user_id=user.id, created_at__gte=start).exists():
        return
    names = await environment_names(state.project_id)
    active = (
        await SessionInfo.filter(env__in=names, created_at__gte=start)
        .distinct()
        .values_list("user_id", flat=True)
    )
    require_room("max_users_per_month", allowed, len(set(active)))


async def check_mfa_factors(state: Any, user: Any) -> None:
    allowed = allowance(state.project_limits, "max_mfa_factors_per_user")
    if allowed:
        require_room(
            "max_mfa_factors_per_user", allowed, await MfaFactor.filter(user_id=user.id).count()
        )


def check_auth_providers(limits: dict[str, Any] | None, enabled: list[str]) -> None:
    allowed = allowance(limits, "max_auth_providers")
    if allowed and len(enabled) > allowed:
        raise QuotaExceeded("max_auth_providers", allowed, len(enabled))


# ── monthly metering ────────────────────────────────────────────────────


async def _no_history(names: list[str], start: datetime) -> int:
    return 0


SEEDS: dict[str, Callable[[list[str], datetime], Awaitable[int]]] = {
    "flow_runs": lambda names, start: FlowRunRecord.filter(
        env__in=names, created_at__gte=start
    ).count(),
    "emails": lambda names, start: MailLog.filter(
        env__in=names, status__in=["sent", "suppressed"], sent_at__gte=start
    ).count(),
    # Nothing records a published message, so the counter is the only record; it starts at zero.
    "realtime_messages": _no_history,
    # The mail log does not say which service sent a message, so this counter is the only record too.
    "pawabase_emails": _no_history,
}
METERED = {
    "max_flow_runs_per_month": "flow_runs",
    "max_emails_per_month": "emails",
    "max_pawabase_emails_per_month": "pawabase_emails",
    "max_realtime_messages_per_month": "realtime_messages",
}


#: Metrics counted for every project, limited or not, because no record of them exists to count afterwards.
TALLIED = frozenset({"realtime_messages", "pawabase_emails"})
TALLY_SECONDS = 5.0


class UsageMeter:
    """Monthly counters, leased a few units at a time (see the module docstring). One per process."""

    def __init__(self) -> None:
        self._leased: dict[tuple[str, str, str], int] = {}
        self._locks: dict[tuple[str, str, str], asyncio.Lock] = {}
        self._pending: dict[tuple[str, str], int] = {}
        self._flusher: asyncio.Task | None = None

    def _tally(self, project_id: str, metric: str) -> None:
        self._pending[(project_id, metric)] = self._pending.get((project_id, metric), 0) + 1
        if self._flusher is None or self._flusher.done():
            try:
                self._flusher = asyncio.get_running_loop().create_task(self._flush_soon())
            except RuntimeError:  # no loop: the next count schedules it
                self._flusher = None

    async def _flush_soon(self) -> None:
        await asyncio.sleep(TALLY_SECONDS)
        await self.flush()

    async def flush(self) -> None:
        """Write the counts held in memory."""
        pending, self._pending = self._pending, {}
        period, _ = month()
        for (project_id, metric), amount in pending.items():
            try:
                row, _created = await UsageCounter.get_or_create(
                    project_id=project_id, metric=metric, period=period, defaults={"value": 0}
                )
                await UsageCounter.filter(id=row.id).update(value=F("value") + amount)
            except Exception:
                logger.exception("could not store %s usage", metric)

    @staticmethod
    def lease_size(allowed: int) -> int:
        # Small plans lease one at a time, so what a process holds never makes a real difference to the month.
        return max(1, min(16, allowed // 200))

    async def consume(self, state: Any, limit: str) -> None:
        """Count one use of what *limit* meters for *state*'s project, or raise :class:`QuotaExceeded` when the month is used up.

        A project without the limit is still counted for the metrics nothing else records (:data:`TALLIED`), in memory, written
        every few seconds, so its usage page has something to show.
        """
        allowed = allowance(state.project_limits, limit)
        if not state.project_id:
            return
        if not allowed:
            if METERED[limit] in TALLIED:
                self._tally(state.project_id, METERED[limit])
            return
        metric = METERED[limit]
        period, start = month()
        key = (state.project_id, metric, period)
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            if self._leased.get(key, 0) > 0:
                self._leased[key] -= 1
                return
            granted = await self._lease(state.project_id, metric, period, start, allowed)
            if granted <= 0:
                row = await UsageCounter.get_or_none(
                    project_id=state.project_id, metric=metric, period=period
                )
                raise QuotaExceeded(limit, allowed, row.value if row else allowed)
            self._leased[key] = granted - 1
            for stale in [
                k for k in self._leased if k[0] == key[0] and k[1] == metric and k[2] != period
            ]:
                self._leased.pop(stale, None)

    async def exhausted(self, state: Any, limit: str) -> tuple[int, int] | None:
        """``(allowed, used)`` when *limit* is used up for this month, else ``None``. Uses nothing: a check before queueing work."""
        allowed = allowance(state.project_limits, limit)
        if not state.project_id or not allowed:
            return None
        metric = METERED[limit]
        period, _ = month()
        if self._leased.get((state.project_id, metric, period), 0) > 0:
            return None
        row = await UsageCounter.get_or_none(
            project_id=state.project_id, metric=metric, period=period
        )
        used = row.value if row else 0
        return (allowed, used) if used >= allowed else None

    async def _lease(
        self, project_id: str, metric: str, period: str, start: datetime, allowed: int
    ) -> int:
        row = await UsageCounter.get_or_none(project_id=project_id, metric=metric, period=period)
        if row is None:
            seed = await SEEDS[metric](await environment_names(project_id), start)
            try:
                row = await UsageCounter.create(
                    project_id=project_id, metric=metric, period=period, value=seed
                )
            except IntegrityError:
                row = await UsageCounter.get(project_id=project_id, metric=metric, period=period)
        want = self.lease_size(allowed)
        for _ in range(8):
            granted = min(want, allowed - row.value)
            if granted <= 0:
                return 0
            updated = await UsageCounter.filter(id=row.id, value__lte=allowed - granted).update(
                value=F("value") + granted
            )
            if updated:
                return granted
            await row.refresh_from_db(fields=["value"])
        return 0


# ── stored bytes ────────────────────────────────────────────────────────

STORAGE = "storage_bytes"


async def adjust_storage(project_id: str | None, delta: int) -> None:
    """Move the project's stored-bytes gauge by *delta*. Nothing is written for a project that has no gauge yet."""
    if project_id and delta:
        await UsageCounter.filter(project_id=project_id, metric=STORAGE, period="").update(
            value=F("value") + delta
        )


async def recount_storage(platform: Any, project_id: str) -> int:
    """Count every object in every bucket of the project's environments and store the gauge. Returns the total."""
    total = 0
    for name in await environment_names(project_id):
        state = await platform.state(name)
        for bucket in state.buckets:
            total += await _bucket_bytes(platform.storage.driver(state, bucket))
    row, created = await UsageCounter.get_or_create(
        project_id=project_id, metric=STORAGE, period="", defaults={"value": total}
    )
    if not created:
        row.value = total
        await row.save(update_fields=["value", "updated_at"])
    return total


async def _bucket_bytes(driver: Any) -> int:
    seen: set[str] = set()
    total = 0
    pending = [""]
    while pending:
        prefix = pending.pop()
        cursor = ""
        while True:
            page = await driver.page(prefix, cursor=cursor, limit=1000)
            for info in page.files:
                if info.key not in seen:
                    seen.add(info.key)
                    total += int(info.size or 0)
            pending.extend(p for p in page.prefixes if p != prefix)
            if not page.cursor:
                break
            cursor = page.cursor
    return total


async def storage_used(platform: Any, project_id: str) -> int:
    row = await UsageCounter.get_or_none(project_id=project_id, metric=STORAGE, period="")
    if row is None:
        return await recount_storage(platform, project_id)
    return max(0, row.value)


class MeteredBucket(Bucket):
    """A bucket that keeps the project's stored-bytes gauge and refuses writes past ``max_storage_bytes``.

    Every write path (the data API, signed uploads, Studio, flows) gets its bucket from the storage manager, so all of them are
    metered here. A replacement counts the difference; a delete gives the bytes back.
    """

    def __init__(self, *args: Any, platform: Any, state: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._platform = platform
        self._state = state

    async def _previous_size(self, key: str) -> int:
        try:
            return int((await self.driver.stat(normalise(key))).size or 0)
        except (FileNotFound, StorageError):
            return 0

    async def put(self, key: str, stream: AsyncIterator[bytes], **kwargs: Any) -> Stored:
        project_id = self._state.project_id
        if not project_id:
            return await super().put(key, stream, **kwargs)
        previous = await self._previous_size(key)
        allowed = allowance(self._state.project_limits, "max_storage_bytes")
        bucket_cap = self.max_bytes
        quota_cap = 0
        if allowed:
            used = await storage_used(self._platform, project_id)
            room = allowed - used + previous
            if room <= 0:
                raise QuotaExceeded("max_storage_bytes", allowed, used)
            quota_cap = room
            if not self.max_bytes or room < self.max_bytes:
                self.max_bytes = room
        try:
            stored = await super().put(key, stream, **kwargs)
        except StorageError as exc:
            # Sillo's stream cap ("object exceeds the bucket's limit of N bytes"), where N was the plan's room, not the bucket's.
            if (
                quota_cap
                and self.max_bytes == quota_cap
                and f"limit of {quota_cap} bytes" in str(exc)
            ):
                raise QuotaExceeded(
                    "max_storage_bytes", allowed, await storage_used(self._platform, project_id)
                ) from exc
            raise
        finally:
            self.max_bytes = bucket_cap
        await adjust_storage(project_id, int(stored.size or 0) - previous)
        return stored

    async def delete(self, key: str, **kwargs: Any) -> bool:
        project_id = self._state.project_id
        previous = await self._previous_size(key) if project_id else 0
        removed = await super().delete(key, **kwargs)
        if removed and previous:
            await adjust_storage(project_id, -previous)
        return removed


def upload_cap(state: Any, current: int) -> int:
    """The per-upload limit with the project's ``max_upload_bytes`` applied (the smaller wins; 0 is unlimited)."""
    allowed = allowance(state.project_limits, "max_upload_bytes")
    if not allowed:
        return current
    return min(current, allowed) if current else allowed


# ── bandwidth ───────────────────────────────────────────────────────────

_traffic: dict[str, tuple[float, int]] = {}
TRAFFIC_SECONDS = 30.0


async def month_totals(project_id: str, start: datetime | None = None) -> dict[str, int]:
    """Requests made and bytes sent this month across the project's environments, from the per-minute request counters."""
    start = start or month()[1]
    names = await environment_names(project_id)
    totals = {"requests": 0, "bytes_out": 0, "bytes_in": 0}
    if not names:
        return totals
    rows = await MetricCounter.filter(
        env__in=names,
        window__gte=start,
        name__in=[REQUESTS_METRIC, BANDWIDTH_METRIC],
    ).values("name", "tags", "value", "count")
    for row in rows:
        if row["name"] == REQUESTS_METRIC:
            totals["requests"] += int(row["count"] or 0)
        elif row["tags"] == "dir=out":
            totals["bytes_out"] += int(row["value"] or 0)
        elif row["tags"] == "dir=in":
            totals["bytes_in"] += int(row["value"] or 0)
    return totals


async def bandwidth_over(
    project_id: str | None, limits: dict[str, Any] | None
) -> tuple[int, int] | None:
    """``(allowed, used)`` when the project has sent more than its plan's ``monthly_bandwidth_bytes`` this month, else ``None``.

    The month's total is read from the request counters at most every :data:`TRAFFIC_SECONDS`, so a request never waits on
    the sum; a project can go over by what it sends in that time.
    """
    allowed = allowance(limits, "monthly_bandwidth_bytes")
    if not allowed or not project_id:
        return None
    now = time.monotonic()
    cached = _traffic.get(project_id)
    if cached is None or cached[0] < now:
        cached = _traffic[project_id] = (
            now + TRAFFIC_SECONDS,
            (await month_totals(project_id))["bytes_out"],
        )
    return (allowed, cached[1]) if cached[1] >= allowed else None


# ── database bytes ──────────────────────────────────────────────────────

_sizes: dict[str, tuple[float, int | None]] = {}
SIZE_SECONDS = 60.0


async def check_database(state: Any) -> None:
    """Refuse a write that adds data while the environment's database is over ``max_database_bytes``. Deleting stays possible."""
    allowed = allowance(state.project_limits, "max_database_bytes")
    if not allowed or not state.project_id:
        return
    now = time.monotonic()
    cached = _sizes.get(state.env_name)
    if cached is None or cached[0] < now:
        size = await (await state.source()).size_bytes()
        cached = _sizes[state.env_name] = (now + SIZE_SECONDS, size)
    size = cached[1]
    if size is not None and size >= allowed:
        raise QuotaExceeded("max_database_bytes", allowed, size)


def forget_database_size(env: str) -> None:
    _sizes.pop(env, None)


# ── reporting ───────────────────────────────────────────────────────────

#: Every plan limit a person sees on the usage page, in the order they see it: ``(limit, group, unit)``. The limit's label is in
#: :data:`NOUNS`' neighbour :data:`LABELS`. Limits enforced at the edge on rates (``rate_limit``…) are shown by the gateway's own card.
REPORTED = tuple((limit.key, limit.group, limit.unit) for limit in LIMITS if limit.reported)
LABELS = {limit.key: limit.label for limit in LIMITS}
#: Limits that bound one thing rather than a total, so there is nothing to measure against them.
MONTHLY = frozenset(limit.key for limit in LIMITS if limit.kind == "month")
PER_ITEM = frozenset(limit.key for limit in LIMITS if limit.kind == "item")


def live_connections(platform: Any, names: list[str]) -> int:
    realtime = getattr(platform, "realtime", None)
    held = getattr(realtime, "connections", None) or {}
    return sum(1 for connection in list(held.values()) if connection.env in names)


async def usage_report(platform: Any, state: Any) -> list[dict[str, Any]]:
    """Everything the usage page shows for the project: each limit with what it allows (``0`` when the project has none) and
    what is used now (``None`` where the limit bounds one item, not a total).

    A project without limits (the default project, made before there were plans) is reported the same way, every row unlimited, so
    its usage is still visible.
    """
    pid = state.project_id
    if not pid:
        return []
    limits = state.project_limits or {}
    names = await environment_names(pid)
    period, start = month()
    traffic = await month_totals(pid, start)

    async def monthly(metric: str) -> int:
        row = await UsageCounter.get_or_none(project_id=pid, metric=metric, period=period)
        return row.value if row else await SEEDS[metric](names, start)

    async def database() -> int | None:
        return await (await state.source()).size_bytes()

    measures: dict[str, Callable[[], Awaitable[int | None]]] = {
        **{name: (lambda counter=counter: counter(pid)) for name, counter in COUNTERS.items()},
        "max_backups": lambda: (
            BackupSnapshot.filter(env__in=names).exclude(status="failed").count()
        ),
        "max_active_users": lambda: AuthUser.filter(env__in=names, deleted_at=None).count(),
        "max_users_per_month": lambda: (
            SessionInfo.filter(env__in=names, created_at__gte=start)
            .distinct()
            .values_list("user_id", flat=True)
            .count()
        ),
        "max_flow_runs_per_month": lambda: monthly("flow_runs"),
        "max_emails_per_month": lambda: monthly("emails"),
        "max_pawabase_emails_per_month": lambda: monthly("pawabase_emails"),
        "max_realtime_messages_per_month": lambda: monthly("realtime_messages"),
        "max_storage_bytes": lambda: storage_used(platform, pid),
        "max_database_bytes": database,
    }

    async def constant(value: int) -> int:
        return value

    measures["monthly_request_limit"] = lambda: constant(traffic["requests"])
    measures["monthly_bandwidth_bytes"] = lambda: constant(traffic["bytes_out"])
    measures["max_active_connections"] = lambda: constant(live_connections(platform, names))
    report = []
    for name, group, unit in REPORTED:
        allowed = allowance(limits, name)
        used = None
        if name not in PER_ITEM and name in measures:
            try:
                used = await measures[name]()
            except Exception:
                logger.exception("could not measure %s", name)
        report.append(
            {
                "limit": name,
                "label": LABELS[name],
                "group": group,
                "unit": unit,
                "allowed": allowed,
                "used": used,
                "percent": round(100 * used / allowed, 1) if used is not None and allowed else None,
                "period": period if name in MONTHLY else None,
            }
        )
    return report


# ── the AI builder ──────────────────────────────────────────────────────

#: Messages to the builder a project may send in a month. Unlike the other limits, 0 is meaningful: the plan doesn't include the
#: builder. A project with no limits at all (a self-hosted installation) has no limit; a project whose limits don't name the
#: builder (synced before the builder existed, say) does not get it, so stale limits can never hand out free AI.
BUILDER = "builder_messages_per_month"
BUILDER_METRIC = "builder_messages"
#: Messages past the plan's, paid from the organization's balance: the most this month (set by Cloud from what the balance covers).
EXTRA = "builder_extra_per_month"
EXTRA_METRIC = "builder_extra"


class BuilderNotIncluded(PawabaseError):
    """The project's plan doesn't include the AI builder."""

    status = 403
    code = "builder_not_included"

    def __init__(self) -> None:
        super().__init__(
            "The AI builder isn't included in this project's plan.",
            hint="Move the project to a paid plan to use it.",
            details={"limit": BUILDER, "allowed": 0, "used": 0},
        )


def builder_allowance(limits: dict[str, Any] | None) -> int | None:
    """Messages a month the plan allows: None for no limit (no limits at all), 0 when the plan doesn't include the builder.

    Limits that exist but don't name the builder count as 0: only a plan that says how many messages it includes gets any.
    """
    if not limits:
        return None
    if BUILDER not in limits:
        return 0
    value = limits[BUILDER]
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        logger.error("ignoring invalid project limit %s=%r", BUILDER, value)
        return None
    return value


async def _builder_count(project_id: str, metric: str) -> int:
    row = await UsageCounter.get_or_none(project_id=project_id, metric=metric, period=month()[0])
    return row.value if row else 0


async def builder_usage(state: Any) -> dict[str, Any]:
    """What the builder panel shows: whether the plan includes it, its messages a month and how many are used, and the extra
    messages (paid from the organization's balance, when its owner turned them on) allowed and used."""
    allowed = builder_allowance(state.project_limits) if state.project_id else None
    used = extra_used = 0
    if state.project_id:
        used = await _builder_count(state.project_id, BUILDER_METRIC)
        extra_used = await _builder_count(state.project_id, EXTRA_METRIC)
    extra = allowance(state.project_limits, EXTRA) if state.project_id else 0
    left = None if allowed is None else max(0, allowed - used)
    return {"included": allowed != 0, "allowed": allowed, "used": used, "left": left,
            "extra": {"on": bool(extra), "allowed": extra, "used": extra_used, "left": max(0, extra - extra_used)}}


async def _take(project_id: str, metric: str, allowed: int) -> bool:
    """Count one against *allowed* in one statement, so two messages at once can't both take the last one."""
    period = month()[0]
    try:
        row, _ = await UsageCounter.get_or_create(project_id=project_id, metric=metric, period=period, defaults={"value": 0})
    except IntegrityError:
        row = await UsageCounter.get(project_id=project_id, metric=metric, period=period)
    return bool(await UsageCounter.filter(id=row.id, value__lt=allowed).update(value=F("value") + 1))


async def use_builder_message(state: Any) -> str | None:
    """Count one message to the builder, or refuse it: :class:`BuilderNotIncluded` on a plan without the builder,
    :class:`QuotaExceeded` when the month's messages (and any extra ones) are used up. Answers which allowance it came from
    (``"plan"`` or ``"extra"``, the extra ones are billed), or None when nothing limits it; see :func:`return_builder_message`."""
    allowed = builder_allowance(state.project_limits) if state.project_id else None
    if allowed is None:
        return None
    if allowed == 0:
        raise BuilderNotIncluded()
    if await _take(state.project_id, BUILDER_METRIC, allowed):
        return "plan"
    extra = allowance(state.project_limits, EXTRA)
    if extra and await _take(state.project_id, EXTRA_METRIC, extra):
        return "extra"
    raise QuotaExceeded(BUILDER, allowed, allowed)


async def return_builder_message(state: Any, taken: str | None) -> None:
    """Give back a message that was counted but never started (the builder was busy or refused it)."""
    if not taken:
        return
    await UsageCounter.filter(
        project_id=state.project_id, metric=EXTRA_METRIC if taken == "extra" else BUILDER_METRIC, period=month()[0], value__gt=0
    ).update(value=F("value") - 1)
