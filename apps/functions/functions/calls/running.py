"""The calls running now, and what recent ones caused."""

from __future__ import annotations

import secrets
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from gatekit import CAUSE_HEADER, Principal
from sillo import HttpContext

from functions.common.errors import refuse

#: How many calls are remembered by what they changed.
CAUSES_KEPT = 20_000


@dataclass
class Call:
    """One running call, and what it may do."""

    function: str
    principal: Principal | None = None
    #: The caller's own ``Authorization`` header.
    authorization: str = ""
    admin: bool = False
    sql: bool = False
    #: How many functions set each other off before this one.
    depth: int = 0
    #: What the code shows at the bridge. Of no use once the call is over.
    word: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    #: Goes with what the call changes, so the events of that are known to be its doing.
    cause: str = field(default_factory=lambda: secrets.token_hex(12))


class Calls:
    def __init__(self) -> None:
        self.running: dict[str, Call] = {}
        #: By the word that went with a change: how deep the call was, and whose it was.
        self.causes: OrderedDict[str, tuple[int, str]] = OrderedDict()

    def of(self, ctx: HttpContext) -> Call:
        """The call a request to the bridge comes from."""
        call = self.running.get(ctx.headers.get("x-call") or "")
        if call is None:
            raise refuse("This call is over.", "call_over", 401)
        return call

    def caused(self, call: Call) -> dict[str, str]:
        """The header for a request that may change something."""
        self.causes[call.cause] = (call.depth, call.function)
        self.causes.move_to_end(call.cause)
        while len(self.causes) > CAUSES_KEPT:
            self.causes.popitem(last=False)
        return {CAUSE_HEADER: call.cause}

    def behind(self, event: dict[str, Any]) -> tuple[int, str | None]:
        """The depth of what *event* starts, and the function that caused it: 0 and nobody unless one did."""
        depth, function = self.causes.get(event.get("cause") or "", (-1, None))
        return depth + 1, function
