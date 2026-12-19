"""When an environment is removed, drop the snapshots and the schedule tendo kept for it."""

from __future__ import annotations

from typing import Any

from tendo.container import Tendo
from tendo.snapshots.models import BackupSchedule, BackupSnapshot

GROUP = "tendo"


async def handle(t: Tendo, event: dict[str, Any]) -> None:
    if event.get("type") != "environment.deleted":
        return
    env = (event.get("data") or {}).get("environment") or event.get("env")
    if not env:
        return
    await t.in_db(lambda: _drop(str(env)))


async def _drop(env: str) -> None:
    await BackupSnapshot.filter(env=env).delete()
    await BackupSchedule.filter(env=env).delete()
