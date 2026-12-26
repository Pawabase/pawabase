"""Times as the store writes them: ISO, in UTC, to the millisecond."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta


def written(at: datetime) -> str:
    return at.astimezone(UTC).isoformat(timespec="milliseconds")


def now() -> str:
    return written(datetime.now(UTC))


def hours_ago(hours: float) -> str:
    return written(datetime.now(UTC) - timedelta(hours=hours))
