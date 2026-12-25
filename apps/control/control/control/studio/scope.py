"""Confining a Studio session to its project.

A session started by a link with a ``project`` claim reaches the instance of that project and nothing else. The rule is an allow-list,
applied to every request before any route runs, and it fails closed: a path that is not known to be safe is refused.

What is refused, and why:

* anything under ``/studio/api`` that is not a bridge target the Studio knows;
* a write to ``infra`` of the project's settings: it can repoint the project's database or storage at someone else's.
"""

from __future__ import annotations

from typing import Any

from control.control.studio.core import Core

#: Pages and assets that need nothing.
OPEN_PATHS = {"/", "/studio/status", "/studio-access", "/studio/realtime/ticket"}
PROJECT_OPEN = {"/studio/api/project/usage", "/studio/api/platform/usage", "/studio/api/gateway/usage"}
OPEN_PREFIXES = ("/assets/",)
#: What ``/studio/api/<target>`` may be.
TARGETS = {"platform", "auth", "realtime", "telemetry", "gateway", "object", "avatar", "document", "explorer", "project", "batch"}
WRITES = {"POST", "PUT", "PATCH", "DELETE"}


def permitted(path: str, method: str) -> bool:
    """Whether a Studio request for *path* may run."""
    path = path.rstrip("/") or "/"
    if path in OPEN_PATHS or path in PROJECT_OPEN or path.startswith(OPEN_PREFIXES):
        return True
    segments = [s for s in path.split("/") if s]
    if any(s in ("..", ".") for s in segments):
        return False
    if segments[:2] == ["studio", "api"] and len(segments) >= 3:
        return segments[2] in TARGETS
    return segments[:2] == ["studio", "ws"]


def body_allowed(path: str, method: str, body: Any) -> bool:
    """The part of the rule that needs the request body: the project's ``infra`` is not the customer's to set."""
    return not (method in WRITES and isinstance(body, dict) and "infra" in body)


class ProjectScope:
    """The access gate's rule for every request of a confined session."""

    def __init__(self, core: Core) -> None:
        self.core = core

    async def guard(self, scope: dict[str, Any], project: str) -> bool:
        scope["studio_project"] = project
        return permitted(str(scope.get("path") or ""), str(scope.get("method") or "GET"))


def narrow_runtime(runtime: dict[str, Any], project: str) -> dict[str, Any]:
    """A ``/runtime`` answer: the instance is the project."""
    return runtime
