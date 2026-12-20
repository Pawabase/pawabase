"""Where control reads the project: its settings, from kessi."""

from __future__ import annotations

from typing import Any

from nesto.container import Nesto
from nesto.observe import registry


async def settings_of(n: Nesto) -> dict[str, Any]:
    """The project's settings, as kessi keeps them."""
    return await registry.settings(n)


async def project_row(n: Nesto) -> dict[str, Any]:
    """The project as kessi keeps it: ``{"project_name", "settings", "auth"}``."""
    return await registry.project(n)
