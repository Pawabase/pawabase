"""Saved backups: taken on demand or on a schedule, kept in object storage, checked, pruned and restored.

A snapshot is the same document ``snapshots.document`` produces, gzipped into the backup bucket under ``snapshots/<env>/``. Its own
checksum covers the document; the digest kept beside it covers the stored bytes, so damage is found whether the storage or the document
went wrong.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

from sillo.storage.base import Driver

from tendo.container import Tendo
from tendo.instance import project as projects
from tendo.platform.errors import QuotaExceeded, allowance
from tendo.snapshots import document as backups
from tendo.snapshots.models import BackupSchedule, BackupSnapshot

log = logging.getLogger("tendo.snapshots")

FREQUENCIES = ("hourly", "daily", "weekly")
#: How long between scheduled snapshots, by frequency.
INTERVALS = {"hourly": timedelta(hours=1), "daily": timedelta(days=1), "weekly": timedelta(days=7)}
#: A schedule is overdue when its newest good snapshot is older than this many intervals (plus an hour for the run itself).
OVERDUE_AFTER = 2
#: Scheduled snapshots are the only ones retention removes.
PRUNED = "scheduled"


class SnapshotError(Exception):
    """A snapshot that can't be taken, read or trusted, and why."""


def _driver(t: Tendo, env: str) -> Driver:
    return t.store(f"snapshots/{env}")


async def _chunks(data: bytes) -> AsyncIterator[bytes]:
    yield data


def _key(snapshot_id: str) -> str:
    return f"{snapshot_id}.json.gz"


# ── the plan's limit ────────────────────────────────────────────────────


async def check_backups(t: Tendo) -> None:
    allowed = allowance((await projects.current(t)).limits, "max_backups")
    if not allowed:
        return
    used = await BackupSnapshot.exclude(status="failed").count()
    if used >= allowed:
        raise QuotaExceeded("max_backups", allowed, used)


async def oldest_backup_to_replace(t: Tendo) -> BackupSnapshot | None:
    """For a scheduled backup at the limit: the oldest unpinned snapshot to make room with, or ``None`` when there is room."""
    allowed = allowance((await projects.current(t)).limits, "max_backups")
    if not allowed:
        return None
    kept = BackupSnapshot.exclude(status="failed")
    if await kept.count() < allowed:
        return None
    oldest = await kept.filter(pinned=False).order_by("created_at").first()
    if oldest is None:
        raise QuotaExceeded("max_backups", allowed, await kept.count())
    return oldest


# ── taking, reading, checking ───────────────────────────────────────────


async def take(t: Tendo, env: str, *, include: list[str] | None = None, name: str = "", note: str = "", trigger: str = "manual") -> BackupSnapshot:
    replaces = None
    if trigger == "manual":
        await check_backups(t)
    else:
        # At the plan's limit a scheduled snapshot takes the place of the oldest one. That one goes only once the new one is
        # safely stored and read back: a failed run must never leave fewer backups than it found.
        replaces = await oldest_backup_to_replace(t)
    parts = backups.parse_parts(include)
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    snapshot = await BackupSnapshot.create(
        env=env, name=name or f"{trigger.replace('-', ' ').capitalize()} · {stamp}", note=note, trigger=trigger, include=parts, status="running"
    )
    try:
        document = await backups.create_backup(t, env, parts)
        raw = gzip.compress(json.dumps(document, separators=(",", ":"), default=str).encode(), 6)
        await _driver(t, env).write(_key(snapshot.id), _chunks(raw), content_type="application/gzip")
        snapshot.size_bytes = len(raw)
        snapshot.checksum = hashlib.sha256(raw).hexdigest()
        snapshot.storage_key = _key(snapshot.id)
        snapshot.counts = backups.summarise(document)
        snapshot.status = "complete"
    except Exception as exc:
        snapshot.status = "failed"
        snapshot.error = str(exc)[:500]
        log.warning("snapshot of %s failed: %s", env, exc)
    await snapshot.save()
    if snapshot.status == "complete":
        # Read it back now, the way a restore would. A file that cannot be read is found today, not on the day it is needed.
        verdict = await verify(t, snapshot)
        if not verdict["ok"]:
            snapshot.status = "failed"
            snapshot.error = f"it was stored but could not be read back: {verdict['error']}"[:500]
            await snapshot.save()
    if snapshot.status == "complete" and replaces is not None and replaces.id != snapshot.id:
        await remove(t, replaces)
    await _announce(t, snapshot)
    return snapshot


async def _announce(t: Tendo, snapshot: BackupSnapshot) -> None:
    """Tell the environment's flows and webhooks, so a failed backup reaches someone (``backup.completed`` / ``backup.failed``)."""
    name = "backup.completed" if snapshot.status == "complete" else "backup.failed"
    payload = {
        "snapshot_id": snapshot.id, "name": snapshot.name, "trigger": snapshot.trigger, "parts": snapshot.include,
        "size_bytes": snapshot.size_bytes, "error": snapshot.error,
    }  # fmt: skip
    await t.events.emit(snapshot.env, name, payload)


async def _raw(t: Tendo, snapshot: BackupSnapshot) -> bytes:
    if snapshot.status != "complete":
        raise SnapshotError(f"this snapshot is {snapshot.status}, there is nothing stored")
    try:
        raw = b"".join([chunk async for chunk in _driver(t, snapshot.env).read(snapshot.storage_key)])
    except Exception as exc:
        raise SnapshotError(f"the stored file could not be read: {exc}") from exc
    if hashlib.sha256(raw).hexdigest() != snapshot.checksum:
        raise SnapshotError("the stored file does not match its checksum: it was changed or is damaged")
    return raw


async def read(t: Tendo, snapshot: BackupSnapshot) -> dict[str, Any]:
    raw = await _raw(t, snapshot)
    try:
        document = json.loads(gzip.decompress(raw))
        backups.verify(document)
    except (OSError, ValueError, backups.BackupError) as exc:
        raise SnapshotError(f"the snapshot cannot be used: {exc}") from exc
    return document


async def verify(t: Tendo, snapshot: BackupSnapshot) -> dict[str, Any]:
    """Check it and keep the answer on the snapshot: when, and whether it was whole."""
    verdict = await check(t, snapshot)
    snapshot.verified_at = datetime.now(UTC)
    snapshot.verified_ok = bool(verdict["ok"])
    snapshot.verify_error = None if verdict["ok"] else str(verdict.get("error", ""))[:500]
    await snapshot.save(update_fields=["verified_at", "verified_ok", "verify_error"])
    return verdict


async def check(t: Tendo, snapshot: BackupSnapshot) -> dict[str, Any]:
    """Read it back and test the checksums, as a restore would."""
    try:
        document = await read(t, snapshot)
    except SnapshotError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "parts": [p for p in backups.PARTS if p in document], "contents": backups.summarise(document)}


async def remove(t: Tendo, snapshot: BackupSnapshot) -> None:
    if snapshot.storage_key:
        try:
            await _driver(t, snapshot.env).delete(snapshot.storage_key)
        except Exception as exc:
            log.warning("could not delete stored snapshot %s: %s", snapshot.id, exc)
    await snapshot.delete()


async def prune(t: Tendo, schedule: BackupSchedule) -> int:
    """Remove scheduled snapshots past ``keep_last`` or ``keep_days``. Pinned ones stay."""
    rows = await BackupSnapshot.filter(env=schedule.env, trigger=PRUNED).order_by("-id")
    cutoff = datetime.now(UTC) - timedelta(days=schedule.keep_days) if schedule.keep_days else None
    removed = 0
    for position, snapshot in enumerate(rows):
        if snapshot.pinned:
            continue
        too_many = bool(schedule.keep_last) and position >= schedule.keep_last
        too_old = cutoff is not None and snapshot.created_at < cutoff
        if too_many or too_old:
            await remove(t, snapshot)
            removed += 1
    return removed


# ── the schedule ────────────────────────────────────────────────────────


def latest_slot(schedule: BackupSchedule, now: datetime) -> datetime:
    """The most recent moment the schedule says a snapshot should have been taken."""
    slot = now.replace(minute=0, second=0, microsecond=0)
    if schedule.frequency == "hourly":
        return slot
    slot = slot.replace(hour=schedule.hour)
    if schedule.frequency == "weekly":
        slot -= timedelta(days=(slot.weekday() - schedule.weekday) % 7)
    if slot > now:
        slot -= timedelta(days=7 if schedule.frequency == "weekly" else 1)
    return slot


def is_due(schedule: BackupSchedule, now: datetime) -> bool:
    if not schedule.enabled:
        return False
    last = schedule.last_run_at
    if last is not None and last.tzinfo is None:
        last = last.replace(tzinfo=UTC)
    return last is None or last < latest_slot(schedule, now)


async def run_due(t: Tendo) -> int:
    """Take the snapshots whose time has come, then apply retention."""
    now = datetime.now(UTC)
    taken = 0
    for schedule in await BackupSchedule.filter(enabled=True):
        if not is_due(schedule, now):
            continue
        snapshot = await take(t, schedule.env, include=schedule.include or None, trigger="scheduled")
        schedule.last_run_at = now
        schedule.last_status = snapshot.status
        await schedule.save(update_fields=["last_run_at", "last_status"])
        await prune(t, schedule)
        taken += 1
    return taken


def next_slot(schedule: BackupSchedule, now: datetime) -> datetime | None:
    """When the schedule will next take a snapshot, or ``None`` when it is off."""
    if not schedule.enabled:
        return None
    return latest_slot(schedule, now) + INTERVALS[schedule.frequency]


def health(schedule: BackupSchedule | None, rows: list[BackupSnapshot], now: datetime) -> dict[str, Any]:
    """One honest reading of whether this environment can be restored: what to look at, and the plain sentence that says it.

    ``status`` is ``none`` (nothing saved, no schedule), ``ok``, ``off`` (saved, but nothing is taking more), ``overdue`` (a
    schedule that has not produced a snapshot when it should have), ``failing`` (the last scheduled run failed) or ``damaged``
    (the newest snapshot did not read back whole).
    """
    good = [row for row in rows if row.status == "complete"]
    newest = good[0] if good else None
    failed = [row for row in rows[:5] if row.status == "failed"]
    enabled = bool(schedule and schedule.enabled)

    def aware(moment: datetime) -> datetime:
        return moment if moment.tzinfo else moment.replace(tzinfo=UTC)

    age = (now - aware(newest.created_at)).total_seconds() if newest else None
    result: dict[str, Any] = {
        "last_good_at": aware(newest.created_at).isoformat() if newest else None,
        "last_good_id": newest.id if newest else None,
        "age_seconds": int(age) if age is not None else None,
        "next_at": (next_slot(schedule, now).isoformat() if enabled and schedule else None),
        "recent_failures": len(failed),
        "unverified": sum(1 for row in good if row.verified_at is None),
    }
    if newest is None and not enabled:
        return {**result, "status": "none", "message": "Nothing is saved yet, and no schedule is on."}
    if newest is not None and newest.verified_ok is False:
        return {**result, "status": "damaged", "message": "The newest backup did not read back whole. Take another before you rely on it."}
    if enabled and schedule and schedule.last_status == "failed":
        return {
            **result, "status": "failing",
            "message": "The last automatic backup failed" + (f": {failed[0].error}" if failed and failed[0].error else "."),
        }  # fmt: skip
    if enabled and schedule:
        limit = INTERVALS[schedule.frequency] * OVERDUE_AFTER + timedelta(hours=1)
        if newest is None or now - aware(newest.created_at) > limit:
            return {**result, "status": "overdue", "message": "Automatic backups are on, but none has been saved when it should have been."}
        return {**result, "status": "ok", "message": "Backups are being taken on schedule."}
    return {**result, "status": "off", "message": "The last backup was taken by hand, and nothing is taking more."}
