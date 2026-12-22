"""Live tail: whoever is watching gets each request and log line as it is stored. A slow watcher loses lines, never slows the collector."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Iterator
from typing import Any


class Hub:
    def __init__(self, depth: int = 1_000, watchers: int = 50) -> None:
        self.depth, self.limit = depth, watchers
        self.watching: set[asyncio.Queue] = set()

    @contextlib.contextmanager
    def watch(self) -> Iterator[asyncio.Queue | None]:
        """A queue of new events, or ``None`` when too many are watching already."""
        if len(self.watching) >= self.limit:
            yield None
            return
        queue: asyncio.Queue = asyncio.Queue(self.depth)
        self.watching.add(queue)
        try:
            yield queue
        finally:
            self.watching.discard(queue)

    def wanted(self) -> bool:
        return bool(self.watching)

    def publish(self, event: dict[str, Any]) -> None:
        for queue in self.watching:
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(event)
