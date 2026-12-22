"""The project's settings and limits: idhub keeps them, control asks (and holds the answer for a few seconds)."""

from __future__ import annotations

import logging
import time
from typing import Any

from control.container import Control

logger = logging.getLogger("control.observe")

_TTL = 5.0


async def project(n: Control) -> dict[str, Any]:
    """``{"project_name", "settings", "auth"}`` from idhub. Empty when idhub does not answer."""
    held = n.__dict__.get("_project_row")
    if held is not None and held[0] > time.monotonic():
        return held[1]
    try:
        reply = await n.call("idhub", "GET", "/platform/v1/settings")
        reply.raise_for_status()
        row = reply.json()
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not ask idhub for the project settings: %s", exc)
        return {}
    n.__dict__["_project_row"] = (time.monotonic() + _TTL, row)
    return row


def forget(n: Control) -> None:
    n.__dict__.pop("_project_row", None)


async def settings(n: Control) -> dict[str, Any]:
    return (await project(n)).get("settings") or {}


async def limits(n: Control) -> dict[str, Any]:
    """The project's plan limits. A limit that is absent does not apply."""
    return (await settings(n)).get("project_limits") or {}


def allowance(limits: dict[str, Any] | None, name: str) -> int:
    """The limit *name*, or 0 (unlimited). Malformed values count as unlimited and are logged, never raised."""
    value = (limits or {}).get(name) or 0
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        logger.error("ignoring invalid project limit %s=%r", name, value)
        return 0
    return value
