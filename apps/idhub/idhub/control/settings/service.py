"""Reading and writing the instance's settings row."""

from __future__ import annotations

from typing import Any

from idhub.control.settings.models import InstanceSettings


async def row() -> InstanceSettings:
    found = await InstanceSettings.all().first()
    if found is None:
        found = await InstanceSettings.create()
    return found


def view(held: InstanceSettings) -> dict[str, Any]:
    return {
        "id": held.id,
        "project_name": held.project_name,
        "settings": held.settings or {},
        "created_at": held.created_at.isoformat() if held.created_at else None,
    }
