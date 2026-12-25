"""Large libraries that few requests need (images, SSO, passkeys, reading SQL), loaded the first time one is used instead of at every start."""

from __future__ import annotations

from importlib import import_module
from typing import Any


class lazy:
    """The module *name*, imported when something on it is first asked for: ``exp = lazy("sqlglot.expressions")``."""

    def __init__(self, name: str) -> None:
        self._name = name

    def __getattr__(self, attribute: str) -> Any:
        value = getattr(import_module(self._name), attribute)
        setattr(self, attribute, value)  # asked once; after that it is a plain attribute
        return value
