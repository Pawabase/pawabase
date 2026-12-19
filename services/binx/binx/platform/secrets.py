"""``secret://NAME`` in a storage setting: the process environment, ``NAME`` or ``<ENV>_NAME``."""

from __future__ import annotations

import os
from typing import Any

from binx.platform.envvars import prefix_for

REFERENCE = "secret://"


class Secrets:
    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    async def resolve(self, env: str, reference: str) -> str:
        name = reference[len(REFERENCE) :]
        return os.environ.get(f"{prefix_for(env)}_{name}") or os.environ.get(name) or ""
