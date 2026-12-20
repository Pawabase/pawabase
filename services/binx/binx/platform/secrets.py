"""``secret://NAME`` in a storage setting: the process environment variable ``NAME``."""

from __future__ import annotations

import os
from typing import Any

REFERENCE = "secret://"


class Secrets:
    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    async def resolve(self, reference: str) -> str:
        name = reference[len(REFERENCE) :]
        return os.environ.get(name) or ""
