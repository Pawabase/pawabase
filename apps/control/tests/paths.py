"""Test paths written as ``/platform/v1/envs/<env>/<area>`` (the shape before environments went away), in today's shape."""

from __future__ import annotations

import re

from control import manage

_PLATFORM = re.compile(r"^/platform/v1/envs/[^/?]+(/[^?]*)?(\?.*)?$")
_ADMIN = re.compile(r"^/admin/v1/envs/[^/?]+(/[^?]*)?(\?.*)?$")
_STUDIO = re.compile(r"^/studio/api/(platform|auth)/envs/[^/?]+(/[^?]*)?(\?.*)?$")
_STUDIO_TICKET = re.compile(r"^/studio/envs/[^/?]+/realtime/ticket(\?.*)?$")


def current(path: str) -> str:
    """*path* with the environment taken out, and a management area given its owner's prefix."""
    found = _STUDIO.match(path)
    if found:
        rest = found.group(2) or ""
        return f"/studio/api/{found.group(1)}{rest or ('/settings' if found.group(1) == 'platform' else '')}{found.group(3) or ''}"
    found = _STUDIO_TICKET.match(path)
    if found:
        return f"/studio/realtime/ticket{found.group(1) or ''}"
    found = _ADMIN.match(path)
    if found:
        return f"/admin/v1{found.group(1) or ''}{found.group(2) or ''}"
    logical = area(path)
    if logical:
        return manage.real_path(manage.owner_of(logical) or "control", logical)
    return path


def area(path: str) -> str | None:
    """``/platform/v1/<area>`` for a ``/platform/v1/envs/<env>/<area>`` path; ``None`` for any other."""
    found = _PLATFORM.match(path)
    if not found:
        return path if path.startswith("/platform/v1/") else None
    return "/platform/v1" + (found.group(1) or "/settings") + (found.group(2) or "")


def for_control(path: str) -> str:
    """*path* in today's shape when control serves it, unchanged when another service does (its stand-in still reads the old shape)."""
    logical = area(path)
    if logical and manage.owner_of(logical) != "control":
        return path
    return current(path)
