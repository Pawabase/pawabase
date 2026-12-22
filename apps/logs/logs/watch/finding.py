"""What a check reports."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Finding:
    kind: str
    severity: str  # critical | warning | info
    title: str
    subject: str = ""
    detail: dict[str, Any] = field(default_factory=dict)
