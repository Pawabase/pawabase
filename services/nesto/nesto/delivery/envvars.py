"""An environment's own settings in the process environment: ``<ENVIRONMENT>_<KEY>`` (``PRODUCTION_MAIL_HOST``).

The name is upper-cased and anything that is not a letter or digit becomes ``_``. The deployment-wide value is nesto's own setting
(``NESTO_MAIL_HOST``), which the caller falls back to. An empty variable counts as unset.
"""

from __future__ import annotations

import os
import re

_NOT_ALNUM = re.compile(r"[^A-Za-z0-9]")
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def prefix_for(name: str) -> str:
    """The variable prefix of an environment: ``my-env`` becomes ``MY_ENV``."""
    return _NOT_ALNUM.sub("_", name).upper()


def get(name: str, key: str) -> str | None:
    return os.environ.get(f"{prefix_for(name)}_{key}") or None


def integer(name: str, key: str, default: int = 0) -> int:
    value = get(name, key)
    if value is None:
        return default
    try:
        return int(value.strip())
    except ValueError as exc:
        raise ValueError(f"{prefix_for(name)}_{key} must be a whole number, got {value!r}") from exc


def boolean(name: str, key: str, default: bool = False) -> bool:
    value = get(name, key)
    if value is None:
        return default
    lowered = value.strip().lower()
    if lowered in _TRUE:
        return True
    if lowered in _FALSE:
        return False
    raise ValueError(f"{prefix_for(name)}_{key} must be true or false, got {value!r}")
