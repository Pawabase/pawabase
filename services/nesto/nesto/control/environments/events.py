"""What control does when another service says something happened."""

from __future__ import annotations

import socket
from typing import Any

from gatekit import consume

from nesto.container import Nesto
from nesto.control.environments.routes import forget

GROUP = "nesto-control"


async def handle(n: Nesto, event: dict[str, Any]) -> None:
    if event.get("type") == "environment.deleted" and event.get("env"):
        await n.in_db(lambda: forget(n, event["env"]))


async def watch(n: Nesto) -> None:
    if n.redis is not None:
        await consume(n.redis, GROUP, socket.gethostname(), lambda event: handle(n, event))
