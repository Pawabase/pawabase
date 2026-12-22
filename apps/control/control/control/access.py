"""Where control reads the project: its settings, from idhub."""

from __future__ import annotations

from typing import Any

from control.container import Control
from control.observe import registry


async def settings_of(n: Control) -> dict[str, Any]:
    """The project's settings, as idhub keeps them."""
    return await registry.settings(n)


async def project_row(n: Control) -> dict[str, Any]:
    """The project as idhub keeps it: ``{"project_name", "settings", "auth"}``."""
    return await registry.project(n)
