"""What can go wrong with a realtime request, apart from being refused (which is a :class:`PermissionError`)."""

from __future__ import annotations


class PayloadTooLarge(ValueError):
    """A publication or presence payload over its limit."""

    def __init__(self, size: int, limit: int, what: str = "payload") -> None:
        super().__init__(f"the {what} is {size} bytes; the limit is {limit}")
        self.size = size
        self.limit = limit
        self.what = what


class ChannelRateLimited(Exception):
    """A publish over the channel rule's ``publish_rate_limit``. Not a refusal: the same caller may publish again shortly."""

    def __init__(self, channel: str, rate: int) -> None:
        super().__init__(f"{channel!r} allows {rate} publishes a second from one caller")
        self.channel = channel
        self.rate = rate


class ChannelFull(Exception):
    """A subscription over the channel rule's ``subscription_limit``."""

    def __init__(self, channel: str, limit: int) -> None:
        super().__init__(f"{channel!r} is full (limit {limit} subscribers)")
        self.channel = channel
        self.limit = limit


class CapacityError(Exception):
    """A connection that would exceed what the instance or person may hold. ``scope`` is ``instance`` or ``identity``."""

    def __init__(self, scope: str, limit: int) -> None:
        super().__init__(f"too many connections for this {scope} (limit {limit})")
        self.scope = scope
        self.limit = limit
