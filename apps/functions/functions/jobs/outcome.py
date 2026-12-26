"""How one try of queued work went."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Outcome:
    status: int | None = None
    #: ``None`` when it went well.
    error: str | None = None
    #: Whether trying again may help.
    again: bool = False
    #: Seconds the other side asked to be left alone for.
    after: float = 0.0
