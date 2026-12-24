"""Several services in one process: which one is running right now, and keeping apart what a process would otherwise share.

Each service runs in a context of its own (:mod:`contextvars`), which its requests and tasks inherit, so :func:`current_service` always answers for
the code that asks. A service in a process of its own never sets it, and every function here then does nothing.
"""

from __future__ import annotations

import contextvars
from typing import Any

from tortoise.backends.base import executor

#: What the process itself is called when several services share it, where its memory and CPU are reported.
SHARED = "pawabase"
_service: contextvars.ContextVar[str] = contextvars.ContextVar("pawabase_service", default="")


def current_service() -> str:
    """The service this code runs for, or an empty string in a process that holds only one."""
    return _service.get()


def context_of(service: str) -> contextvars.Context:
    """A new context for *service*. Import and serve its app inside it."""
    context = contextvars.Context()
    context.run(_service.set, service)
    return context


class _PerService(dict[Any, Any]):
    """A cache in which each service sees only its own entries."""

    def __contains__(self, key: object) -> bool:
        return super().__contains__((_service.get(), key))

    def __getitem__(self, key: Any) -> Any:
        return super().__getitem__((_service.get(), key))

    def __setitem__(self, key: Any, value: Any) -> None:
        super().__setitem__((_service.get(), key), value)


def separate() -> None:
    """Call once, before any service of a shared process is imported.

    Tortoise remembers the statements of a table by its name. Two services have a ``pb_usage_counters`` each, with different columns: sharing the
    memory would send one's INSERT to the other's table.
    """
    if not isinstance(executor.EXECUTOR_CACHE, _PerService):
        executor.EXECUTOR_CACHE = _PerService()
