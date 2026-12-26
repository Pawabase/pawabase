"""What events are called, and the patterns that stand for several of them."""

from __future__ import annotations

from fnmatch import fnmatchcase

#: ``order.paid``
EVENT_NAME = r"^[a-z][a-zA-Z0-9_-]*(\.[a-zA-Z0-9_-]+)*$"
#: The same, or with stars: ``orders.*``
EVENT_PATTERN = r"^[a-z*][a-zA-Z0-9_*.-]{0,127}$"

#: Counted elsewhere, and there would be no end of them here.
IGNORED = {"metric.incremented", "audit.recorded"}


def matches(name: str, pattern: str) -> bool:
    return fnmatchcase(name, pattern)
