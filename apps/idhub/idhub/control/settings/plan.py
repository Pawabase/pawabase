"""The project's plan: set by the platform with the instance's admin token, read by every service, never written by the project's owner.

Services read it as ``project_limits`` in the settings: the numbers, with ``plan`` (its name) and ``without`` (what it leaves out) beside them.
The log service has no way to ask, so it is told.
"""

from __future__ import annotations

from typing import Any

from idhub.control.settings.models import ProjectPlan

KEY = "project_limits"


async def held() -> dict[str, Any]:
    """The plan as services read it, or ``{}`` when there is none."""
    row = await ProjectPlan.all().first()
    return {**(row.limits or {}), "plan": row.name, "without": row.without or []} if row else {}


def stripped(values: dict[str, Any]) -> dict[str, Any]:
    """*values* without the plan: a settings page may send back what it read, and it is never the owner's to write."""
    return {key: value for key, value in values.items() if key != KEY}
