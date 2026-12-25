"""The project's own sender in the process variables: ``PAWABASE_MAIL_*`` and ``PAWABASE_SENDLY_*``. An empty variable counts as unset."""

from __future__ import annotations

import os

PREFIX = "PAWABASE"
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def get(key: str) -> str | None:
    return os.environ.get(f"{PREFIX}_{key}") or None


def values() -> list[str]:
    """Every one that is set."""
    return [value for name, value in os.environ.items() if value and name.startswith((f"{PREFIX}_MAIL_", f"{PREFIX}_SENDLY_"))]


def integer(key: str, default: int = 0) -> int:
    value = get(key)
    if value is None:
        return default
    try:
        return int(value.strip())
    except ValueError as exc:
        raise ValueError(f"{PREFIX}_{key} must be a whole number, got {value!r}") from exc


def boolean(key: str, default: bool = False) -> bool:
    value = get(key)
    if value is None:
        return default
    lowered = value.strip().lower()
    if lowered in _TRUE:
        return True
    if lowered in _FALSE:
        return False
    raise ValueError(f"{PREFIX}_{key} must be true or false, got {value!r}")
