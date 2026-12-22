"""Where the instance's channel rules come from, and how long they are trusted.

The API owns the rules. Asking it on every message would put it on the realtime hot path, so rules are cached for ``config_ttl`` seconds.
Three situations the plain cache gets wrong are handled here:

* many connections ask in the same instant after expiry: one request goes out and the rest wait for it;
* the API is briefly unreachable: the last good rules keep serving for ``stale_config_ttl`` seconds, so a restart of the API does not
  disconnect or freeze every client.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from realtime.channels.rules import ChannelConfig, build_config

logger = logging.getLogger("pawabase.realtime.config")


@dataclass
class _Entry:
    config: ChannelConfig
    fetched: float


class ConfigStore:
    """Cached, single-flight, stale-tolerant access to the instance's :class:`ChannelConfig`."""

    def __init__(
        self,
        fetch: Callable[[], Awaitable[Any]],
        *,
        ttl: float,
        stale_ttl: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.fetch = fetch
        self.ttl = ttl
        self.stale_ttl = stale_ttl
        self._clock = clock
        self._entry: _Entry | None = None
        self._inflight: asyncio.Future[ChannelConfig] | None = None
        self.stale_served = 0
        self.refreshes = 0

    def known(self) -> bool:
        """Whether rules are held right now."""
        return self._entry is not None

    def version(self) -> int | None:
        """The version of the rules held, or ``None`` when none are held."""
        return self._entry.config.version if self._entry else None

    def invalidate(self) -> None:
        """Forget the rules so the next ask fetches again."""
        self._entry = None

    async def get(self) -> ChannelConfig:
        now = self._clock()
        entry = self._entry
        if entry is not None and now - entry.fetched < self.ttl:
            return entry.config
        pending = self._inflight
        if pending is not None:
            return await asyncio.shield(pending)
        future: asyncio.Future[ChannelConfig] = asyncio.get_running_loop().create_future()
        self._inflight = future
        try:
            config = await self._fetch(entry)
        except BaseException as exc:
            future.set_exception(exc)
            future.exception()  # marked retrieved: waiters get it through the shield, and an unawaited one must not warn
            raise
        else:
            future.set_result(config)
            return config
        finally:
            self._inflight = None

    async def _fetch(self, previous: _Entry | None) -> ChannelConfig:
        self.refreshes += 1
        try:
            payload: Any = await self.fetch()
        except Exception as exc:
            return self._stale_or_raise(previous, exc)
        config = build_config(payload)
        self._entry = _Entry(config, self._clock())
        return config

    def _stale_or_raise(self, previous: _Entry | None, exc: BaseException) -> ChannelConfig:
        if previous is not None and self._clock() - previous.fetched < self.stale_ttl:
            self.stale_served += 1
            logger.warning("serving stale realtime rules: %s", exc)
            return previous.config
        raise exc
