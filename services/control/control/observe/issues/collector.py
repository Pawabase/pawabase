"""The sweep that keeps issues current, run every minute by the leading scheduler (once per platform database).

For each source it reads failures whose rows changed since its last position, records them (``store``), moves the position on, and
tells people about new issues and regressions (``alerts``). Two margins keep it honest:

* it stops short of now by :data:`SETTLE`, because buffered writes (request logs go out in batches) can land a moment after the time on
  them, and a row written behind the position would never be read;
* each pass starts :data:`OVERLAP` before the saved position, so a row that did land late is still read. Reading a failure twice is
  harmless: occurrences are unique per source row.

A brand-new platform starts :data:`FIRST_LOOK` back, so recent failures show at once without replaying a year of history.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from control.container import Control
from control.observe.issues import alerts, store
from control.observe.issues.models import IssueCursor
from control.observe.issues.sources import SOURCES, Source

logger = logging.getLogger("pawabase.issues")

SETTLE = timedelta(seconds=10)
OVERLAP = timedelta(minutes=2)
FIRST_LOOK = timedelta(days=1)
#: Rows read in one go, and the most one source reads in one pass (the rest wait for the next minute).
BATCH = 500
MAX_PER_PASS = 5000


async def _position(source: str, now: datetime) -> datetime:
    cursor = await IssueCursor.get_or_none(source=source)
    if cursor is None:
        return now - FIRST_LOOK
    position = cursor.position
    return position if position.tzinfo else position.replace(tzinfo=UTC)


async def _save(source: str, position: datetime) -> None:
    updated = await IssueCursor.filter(source=source).update(position=position)
    if not updated:
        await IssueCursor.create(source=source, position=position)


async def _drain(n: Control, source: Source, now: datetime) -> store.Changes:
    """Read one source from its position up to ``now - SETTLE`` in batches, and record what it finds."""
    saved = await _position(source.name, now)
    end = now - SETTLE
    if end <= saved:
        return store.Changes()
    start = saved - OVERLAP
    changes = store.Changes()
    read = 0
    reached = saved
    while read < MAX_PER_PASS:
        batch = await source.read(n, start, end, BATCH)
        if not batch:
            reached = end
            break
        changes.merge(await store.record(batch))
        read += len(batch)
        last = batch[-1]["changed"]
        reached = max(reached, last)
        if len(batch) < BATCH:
            reached = end
            break
        if last <= start:  # a whole batch on one instant: step past it rather than read it again for ever
            last = start + timedelta(microseconds=1)
        start = last
    await _save(source.name, max(saved, reached))
    return changes


async def collect(n: Control, *, now: datetime | None = None) -> dict[str, int]:
    """One pass over every source. A failing source is logged and retried next time from where it was."""
    now = now or datetime.now(UTC)
    total = store.Changes()
    for source in SOURCES:
        try:
            total.merge(await _drain(n, source, now))
        except Exception:  # noqa: BLE001
            logger.exception("issues: reading %s failed", source.name)
    if total.new or total.regressed:
        try:
            await alerts.send(n, new=total.new, regressed=total.regressed)
        except Exception:  # noqa: BLE001 - issues are recorded either way; a mail failure is logged
            logger.exception("issues: alerts failed")
    return {"recorded": total.recorded, "new": len(total.new), "regressed": len(total.regressed)}
