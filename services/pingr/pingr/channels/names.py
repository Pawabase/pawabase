"""Channel and event names.

A channel name is the room it lives in. Names are held to a small alphabet so a rule or a subscription cannot
reach beyond its own name, and so a name can never contain a glob character.
"""

from __future__ import annotations

import re

CHANNEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:_.@=+\-]{0,199}$")
EVENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:_.\-]{0,99}$")
MAX_CHANNEL = 200


class ChannelNameError(PermissionError):
    """A channel or event name that is not allowed. A :class:`PermissionError`, so callers treat it as a refusal."""


def check_channel(channel: object) -> str:
    """The channel name, or :class:`ChannelNameError`."""
    if not isinstance(channel, str) or not channel:
        raise ChannelNameError("invalid channel name")
    if not CHANNEL.match(channel):
        raise ChannelNameError("invalid channel name")
    return channel


def check_event(event: object, default: str = "message") -> str:
    """The event name (``default`` when none is given), or :class:`ChannelNameError`."""
    if event is None or event == "":
        return default
    if not isinstance(event, str) or not EVENT.match(event):
        raise ChannelNameError("invalid event name")
    return event
