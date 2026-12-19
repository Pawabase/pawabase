"""Per-environment configuration, read from environment variables.

Where files live and how large they may be belongs to the deployment. Every setting has one value for the instance (``BINX_*``), and an
environment overrides it with ``<ENVIRONMENT>_<KEY>``: ``PRODUCTION_STORAGE_BUCKET``, ``STAGING_MAX_UPLOAD_BYTES``,
``PRODUCTION_PUBLIC_URL``. The name is upper-cased and anything that is not a letter or a digit becomes ``_``, so ``my-env`` reads
``MY_ENV_<KEY>``.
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
    """The environment's own value for *key*, or ``None``. A variable set to an empty string counts as unset."""
    value = os.environ.get(f"{prefix_for(name)}_{key}")
    return value if value not in (None, "") else None


def integer(name: str, key: str, default: int = 0) -> int:
    """An integer setting. A value that is not a whole number is an error, not a silent default."""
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
