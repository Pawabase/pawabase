"""What observe keeps while nesto runs: its readers and the country locator. ``nesto.observe`` after ``setup``."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from nesto.container import Nesto
from nesto.delivery import state as delivery_state
from nesto.observe.activity.events import EventReader
from nesto.observe.requests.geo import CountryLocator
from nesto.observe.requests.ingest import RequestIngest

logger = logging.getLogger("nesto.observe")


class Observe:
    def __init__(self, n: Nesto) -> None:
        self.n = n
        self.started_at = datetime.now(UTC)
        self.locator = CountryLocator.from_settings(n.settings)
        self.requests = RequestIngest(n, self.locator)
        self.events = EventReader(n)

    async def fresh(self) -> None:
        """Take in the requests and events still on the streams, before answering from the tables."""
        await self.requests.drain()
        await self.events.drain()

    async def mail(self, env: str, to: list[str], subject: str, text: str) -> None:
        """Send through the environment's mail provider. Raises when it is refused."""
        mail = getattr(self.n, "mail", None)
        if mail is None:
            raise RuntimeError("mail is not set up")
        await mail.send(await delivery_state.load(self.n, env), to, subject, text=text, source="alerts")


def setup(n: Nesto) -> None:
    n.observe = Observe(n)


def every(name: str, seconds: Callable[[Nesto], float], work: Callable[[Nesto], Awaitable[Any]]) -> Callable[[Nesto], Awaitable[None]]:
    """A loop that runs *work* every so often, in one nesto process at a time. ``0`` seconds never runs it."""

    async def loop(n: Nesto) -> None:
        period = seconds(n)
        if period <= 0:
            return
        while True:
            started = time.monotonic()
            try:
                mine = n.redis is None or await n.redis.set(f"nesto:task:{name}", "1", nx=True, px=int(period * 900))
                if mine:
                    await n.in_db(lambda: work(n))
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("%s failed; it runs again in %s seconds", name, period)
            await asyncio.sleep(max(1.0, period - (time.monotonic() - started)))

    return loop
