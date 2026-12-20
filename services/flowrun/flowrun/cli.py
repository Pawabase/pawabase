"""The ``flowrun`` command: ``serve``, ``worker``, ``scheduler``."""

from __future__ import annotations

import sys

from flowrun.settings import Settings


def planned_children(settings: Settings) -> list[tuple[str, str]]:
    """The ``(name, command)`` of each child process ``serve`` starts."""
    if settings.worker_mode != "process":
        return []
    children = []
    if not settings.inline_worker:
        children.append(("worker", "worker"))
    if not settings.inline_scheduler:
        children.append(("scheduler", "scheduler"))
    return children


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    command = args.pop(0) if args else "serve"
    if command in ("worker", "scheduler"):
        from flowrun.__main__ import main as run_role

        sys.argv = ["flowrun", command, *args]
        run_role()
        return 0
    if command == "serve":
        return 0
    print(
        f"usage: flowrun [serve|worker|scheduler] (got {command!r})",
        file=sys.stderr,
    )
    return 64
