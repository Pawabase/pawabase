"""The brand an environment shows in its emails: a primary and background colour.

Stored on the environment's auth config as ``branding``; emails read it as
``{{ brand.primary }}`` and ``{{ brand.background }}``.
"""

from __future__ import annotations

import re
from typing import Any

COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

COLORS = ("primary", "background")


def clean_branding(raw: Any, *, strict: bool = False) -> dict[str, Any]:
    """The branding that may be stored. ``strict`` raises ``ValueError`` listing every problem; otherwise bad values are dropped."""
    source = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {}
    problems: list[str] = []
    for key in COLORS:
        if key not in source or source[key] in (None, ""):
            continue
        value = source[key]
        if isinstance(value, str) and COLOR.match(value):
            out[key] = value.lower()
        else:
            problems.append(f"{key} must be a colour like #ff6b47")
    if strict and problems:
        raise ValueError("; ".join(problems))
    return out
