"""Which moments a project can go back to.

A **history** is one unbroken stretch: a first full copy and every change after it. A restore ends the one it was made from and begins another, and so do
a move to another database and a gap (the server was cut off from its store for too long). An ended history is kept as long as any moment in it is within
the project's days, which is why a restore can be undone: go back to the minute before it.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path


def now() -> dt.datetime:
    return dt.datetime.now(dt.UTC).replace(microsecond=0)


def parse(text: str) -> dt.datetime:
    at = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    return (at if at.tzinfo else at.replace(tzinfo=dt.UTC)).astimezone(dt.UTC)


def iso(at: dt.datetime) -> str:
    return at.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class History:
    id: str
    engine: str
    since: str | None = None  # the first moment it can go back to: when its first full copy was finished
    until: str | None = None  # the last
    ended: bool = False
    copied: str | None = None  # Postgres: when its last full copy was finished
    files: dict[str, str] = field(default_factory=dict)  # SQLite file -> when it was first kept. One made later did not exist before that

    def covers(self, at: dt.datetime) -> bool:
        return bool(self.since and self.until) and parse(self.since) <= at <= parse(self.until)


class Book:
    """Every history, written down in the container's own volume."""

    def __init__(self, folder: Path) -> None:
        self.file = folder / "histories.json"
        self.all: list[History] = [History(**h) for h in json.loads(self.file.read_text())] if self.file.exists() else []

    def save(self) -> None:
        new = self.file.with_suffix(".new")
        new.write_text(json.dumps(self.dump()))
        new.replace(self.file)

    def dump(self) -> list[dict]:
        return [asdict(h) for h in self.all]

    @property
    def open(self) -> History | None:
        return next((h for h in self.all if not h.ended), None)

    def begin(self, engine: str) -> History:
        self.end()
        at, taken = now(), {h.id for h in self.all}
        while (name := f"{at:%Y%m%dT%H%M%S}-{engine}") in taken:
            at += dt.timedelta(seconds=1)
        self.all.append(History(name, engine))
        self.save()
        return self.all[-1]

    def end(self) -> None:
        for history in self.all:
            history.ended = True
        self.save()

    def at(self, moment: dt.datetime, engine: str) -> History | None:
        """The history that holds *moment*. The newest, should two touch."""
        return next((h for h in reversed(self.all) if h.engine == engine and h.covers(moment)), None)

    def outdated(self, days: int) -> list[History]:
        """Ended, and with nothing left in it that is within *days* (or nothing at all)."""
        oldest = now() - dt.timedelta(days=days)
        return [h for h in self.all if h.ended and (not h.since or not h.until or parse(h.until) < oldest)]

    def ranges(self, days: int, engine: str) -> list[dict[str, str]]:
        oldest, found = now() - dt.timedelta(days=days), []
        for h in self.all:
            if h.engine == engine and h.since and h.until and parse(h.until) >= max(oldest, parse(h.since)):
                found.append({"from": iso(max(oldest, parse(h.since))), "to": h.until})
        return found
