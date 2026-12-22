"""The month's realtime messages, counted for the whole project and held to the plan's ``max_realtime_messages_per_month``.

With a limit, each process leases a few units at a time from the stored counter, so a message costs a write only now and then and the
processes together never pass the limit. Without one the count is kept in memory and written every few seconds.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from tortoise.exceptions import IntegrityError
from tortoise.expressions import F

from realtime.platform.errors import QuotaExceeded, allowance
from realtime.usage.models import UsageCounter

logger = logging.getLogger("realtime.usage")

MESSAGES = "max_realtime_messages_per_month"
METERED = {MESSAGES: "realtime_messages"}
TALLY_SECONDS = 5.0


def month(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).strftime("%Y-%m")


class UsageMeter:
    def __init__(self, in_db: Callable[..., Awaitable[Any]]) -> None:
        self.in_db = in_db
        self._leased: dict[tuple[str, str], int] = {}
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._pending: dict[str, int] = {}
        self._flusher: asyncio.Task[None] | None = None

    async def consume(self, limits: dict[str, Any], limit: str) -> None:
        """Count one use of what *limit* meters, or raise :class:`QuotaExceeded` when the month is used up."""
        allowed, metric = allowance(limits, limit), METERED[limit]
        if not allowed:
            self._tally(metric)
            return
        key = (metric, month())
        async with self._locks.setdefault(key, asyncio.Lock()):
            if self._leased.get(key, 0) > 0:
                self._leased[key] -= 1
                return
            granted = await self.in_db(lambda: self._lease(*key, allowed))
            if granted <= 0:
                raise QuotaExceeded(limit, allowed, await self.used(metric))
            self._leased[key] = granted - 1
            for stale in [k for k in self._leased if k[0] == metric and k != key]:
                self._leased.pop(stale, None)
                self._locks.pop(stale, None)

    async def used(self, metric: str) -> int:
        """This month's count as stored, plus what this process has yet to write."""
        row = await self.in_db(lambda: UsageCounter.get_or_none(metric=metric, period=month()))
        return (row.value if row else 0) + self._pending.get(metric, 0)

    # ── counting without a limit ─────────────────────────────────────────

    def _tally(self, metric: str) -> None:
        self._pending[metric] = self._pending.get(metric, 0) + 1
        if self._flusher is None or self._flusher.done():
            self._flusher = asyncio.get_running_loop().create_task(self._flush_soon(), name="realtime-usage")

    async def _flush_soon(self) -> None:
        await asyncio.sleep(TALLY_SECONDS)
        await self.flush()

    async def flush(self) -> None:
        """Write the counts held in memory. What cannot be written is kept for the next time."""
        pending, self._pending = self._pending, {}
        for metric, amount in pending.items():
            try:
                await self.in_db(lambda metric=metric, amount=amount: self._add(metric, amount))
            except Exception:
                logger.exception("could not store %s usage", metric)
                self._pending[metric] = self._pending.get(metric, 0) + amount

    async def _add(self, metric: str, amount: int) -> None:
        row, _ = await UsageCounter.get_or_create(metric=metric, period=month(), defaults={"value": 0})
        await UsageCounter.filter(id=row.id).update(value=F("value") + amount)

    async def stop(self) -> None:
        if self._flusher is not None:
            self._flusher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._flusher
        await self.flush()

    # ── leasing ──────────────────────────────────────────────────────────

    @staticmethod
    def lease_size(allowed: int) -> int:
        # Small plans lease one at a time, so what a process holds never makes a real difference to the month.
        return max(1, min(16, allowed // 200))

    async def _lease(self, metric: str, period: str, allowed: int) -> int:
        row = await UsageCounter.get_or_none(metric=metric, period=period)
        if row is None:
            try:
                row = await UsageCounter.create(metric=metric, period=period, value=0)
            except IntegrityError:
                row = await UsageCounter.get(metric=metric, period=period)
        want = self.lease_size(allowed)
        for _ in range(8):
            granted = min(want, allowed - row.value)
            if granted <= 0:
                return 0
            if await UsageCounter.filter(id=row.id, value__lte=allowed - granted).update(value=F("value") + granted):
                return granted
            await row.refresh_from_db(fields=["value"])
        return 0
