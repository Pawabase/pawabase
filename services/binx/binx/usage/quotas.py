"""The plan's storage limits: how many buckets, how many bytes in all, how many bytes in one upload.

An environment's limits are ``project_limits`` in its settings. Zero or absent means unlimited. The stored-bytes gauge is changed by the
size difference of every write and delete (:class:`MeteredBucket`) and recounted from the store when it is missing. A refusal is
:class:`QuotaExceeded`: ``403`` with the code ``quota_exceeded`` and the limit, the allowance and the usage in ``details``.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any

from gatekit import PawabaseError
from sillo.storage import Bucket, FileNotFound, StorageError, Stored, normalise
from tortoise.expressions import F

from binx.buckets.models import Bucket as BucketRecord
from binx.usage.models import UsageCounter

logger = logging.getLogger("binx.quotas")

STORAGE = "storage_bytes"
NOUNS = {"max_storage_bytes": "bytes of storage", "max_upload_bytes": "bytes in one upload", "max_buckets": "storage buckets"}
#: The same, for exactly one ("allows 1 storage bucket").
ONE = {"max_buckets": "storage bucket"}


class QuotaExceeded(PawabaseError):
    """The project's plan does not allow this."""

    def __init__(self, limit: str, allowed: int, used: int) -> None:
        noun = ONE[limit] if allowed == 1 and limit in ONE else NOUNS.get(limit, limit)
        super().__init__(
            f"This project's plan allows {allowed:,} {noun}; it has {used:,}.",
            status=403,
            code="quota_exceeded",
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


async def check_buckets(limits: dict[str, Any]) -> None:
    """Refuse one more bucket when the project, across its environments, is at its plan's limit."""
    allowed = allowance(limits, "max_buckets")
    if allowed and (used := await BucketRecord.all().count()) + 1 > allowed:
        raise QuotaExceeded("max_buckets", allowed, used)


def upload_cap(limits: dict[str, Any], current: int) -> int:
    """The per-upload limit with the plan's ``max_upload_bytes`` applied (the smaller wins; 0 is unlimited)."""
    allowed = allowance(limits, "max_upload_bytes")
    if not allowed:
        return current
    return min(current, allowed) if current else allowed


async def bucket_bytes(driver: Any) -> int:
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


async def adjust_storage(project_id: str, delta: int) -> None:
    """Move the stored-bytes gauge by *delta*. Nothing is written while the project has no gauge yet."""
    if delta:
        await UsageCounter.filter(project_id=project_id, metric=STORAGE, period="").update(value=F("value") + delta)


async def recount_storage(binx: Any) -> int:
    """Count every object in every bucket of the project and store the gauge. Returns the total."""
    total = 0
    for env in sorted(set(await BucketRecord.all().values_list("env", flat=True))):
        state = await binx.states.load(env)
        for bucket in state.buckets:
            total += await bucket_bytes(binx.storage.driver(state, bucket))
    row, made = await UsageCounter.get_or_create(project_id=binx.settings.project_ref, metric=STORAGE, period="", defaults={"value": total})
    if not made:
        row.value = total
        await row.save(update_fields=["value", "updated_at"])
    return total


async def storage_used(binx: Any) -> int:
    row = await UsageCounter.get_or_none(project_id=binx.settings.project_ref, metric=STORAGE, period="")
    if row is None:
        return await recount_storage(binx)
    return max(0, row.value)


class MeteredBucket(Bucket):
    """A bucket that keeps the stored-bytes gauge and refuses writes past ``max_storage_bytes``.

    Every write path (the data API, signed uploads, Studio) gets its bucket from the storage manager, so all of them are metered here. A
    replacement counts the difference; a delete gives the bytes back.
    """

    def __init__(self, *args: Any, binx: Any, limits: dict[str, Any], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._binx = binx
        self._limits = limits

    async def _previous_size(self, key: str) -> int:
        try:
            return int((await self.driver.stat(normalise(key))).size or 0)
        except (FileNotFound, StorageError):
            return 0

    async def put(self, key: str, stream: AsyncIterator[bytes], **kwargs: Any) -> Stored:
        previous = await self._previous_size(key)
        allowed = allowance(self._limits, "max_storage_bytes")
        bucket_cap = self.max_bytes
        quota_cap = 0
        if allowed:
            used = await storage_used(self._binx)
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
            if quota_cap and self.max_bytes == quota_cap and f"limit of {quota_cap} bytes" in str(exc):
                raise QuotaExceeded("max_storage_bytes", allowed, await storage_used(self._binx)) from exc
            raise
        finally:
            self.max_bytes = bucket_cap
        await adjust_storage(self._binx.settings.project_ref, int(stored.size or 0) - previous)
        return stored

    async def delete(self, key: str, **kwargs: Any) -> bool:
        previous = await self._previous_size(key)
        removed = await super().delete(key, **kwargs)
        if removed and previous:
            await adjust_storage(self._binx.settings.project_ref, -previous)
        return removed
