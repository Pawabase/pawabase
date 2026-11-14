"""Counters and recent activity for one instance."""

from __future__ import annotations

import time
from collections import Counter, OrderedDict, deque
from typing import Any

#: Channels whose own counters are kept; the least recently active are forgotten first.
MAX_CHANNELS_TRACKED = 5000

COUNTERS = (
    "published",
    "delivered",
    "dropped",
    "failed",
    "denied",
    "rate_limited",
    "oversized",
    "presence_diffs",
    "connections_total",
    "forwarded",
    "forward_dropped",
    "forward_failed",
    "closed_for_abuse",
    "channels_revoked",
)


class Stats:
    def __init__(self) -> None:
        self.counts: Counter[str] = Counter({name: 0 for name in COUNTERS})
        self.by_env: dict[str, Counter[str]] = {}
        self.recent: deque[dict[str, Any]] = deque(maxlen=500)
        self.errors: deque[dict[str, Any]] = deque(maxlen=200)
        #: Per channel: messages published here, deliveries made here, and when it last saw traffic.
        self.channels: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
        self.started_at = time.time()

    def _channel(self, env: str, channel: str) -> dict[str, Any]:
        key = (env, channel)
        entry = self.channels.get(key)
        if entry is None:
            entry = self.channels[key] = {"published": 0, "delivered": 0, "last_at": None}
            while len(self.channels) > MAX_CHANNELS_TRACKED:
                self.channels.popitem(last=False)
        else:
            self.channels.move_to_end(key)
        return entry

    def published(self, env: str, channel: str) -> None:
        """Count a publish where it was made (once, however many instances deliver it)."""
        self.bump("published", env=env)
        entry = self._channel(env, channel)
        entry["published"] += 1
        entry["last_at"] = time.time()

    def for_channel(self, env: str, channel: str) -> dict[str, Any]:
        return dict(
            self.channels.get((env, channel)) or {"published": 0, "delivered": 0, "last_at": None}
        )

    def bump(self, name: str, amount: int = 1, *, env: str | None = None) -> None:
        self.counts[name] += amount
        if env is not None:
            self.by_env.setdefault(env, Counter())[name] += amount

    def error(self, env: str, channel: str, kind: str | None, message: str) -> None:
        self.errors.append(
            {"env": env, "channel": channel, "type": kind, "error": message, "at": time.time()}
        )

    def delivery(
        self,
        env: str,
        channel: str,
        event: str | None,
        delivered: int,
        dropped: int,
        failed: int,
        at: str | None,
    ) -> None:
        self.bump("delivered", delivered, env=env)
        self.bump("dropped", dropped, env=env)
        self.bump("failed", failed, env=env)
        entry = self._channel(env, channel)
        entry["delivered"] += delivered
        entry["last_at"] = time.time()
        self.recent.append(
            {
                "env": env,
                "channel": channel,
                "event": event,
                "delivered": delivered,
                "dropped": dropped,
                "failed": failed,
                "at": at,
            }
        )

    def for_env(self, env: str) -> dict[str, int]:
        return dict(self.by_env.get(env, {}))

    def uptime(self) -> float:
        return round(time.time() - self.started_at, 1)
