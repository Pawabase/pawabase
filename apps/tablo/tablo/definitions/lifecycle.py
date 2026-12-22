"""What tablo does when the instance's event stream says something it cares about happened.

``versions.*`` from control: released API versions are looked up again.
"""

from __future__ import annotations

from typing import Any

from tablo.container import Tablo

GROUP = "tablo"


async def handle(tablo: Tablo, event: dict[str, Any]) -> None:
    kind = event.get("type", "")
    if kind.startswith("versions."):
        tablo.states.forget_versions()
    elif kind in ("settings.updated", "database.restored"):
        tablo.instance.forget()
        tablo.states.forget()
