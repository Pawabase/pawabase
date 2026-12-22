"""Routes that work without an API key, declared where the route is defined.

A browser cannot send a header when it loads an image, follows an email link or is sent back by a sign-in provider, so some routes must be
reachable without a key. Mark each one with ``@public``; the edge asks for the list instead of keeping its own. A route is still safe to open
only if it checks something else (a bucket's rule, a share token, a signature, a password), so ``@public`` belongs next to that check::

    @r.get("/share/{token}")
    @public
    async def share(ctx, token): ...
"""

from __future__ import annotations

from typing import Any, Callable, TypeVar

FLAG = "__pawabase_public__"
Handler = TypeVar("Handler", bound=Callable[..., Any])


def public(handler: Handler) -> Handler:
    """Mark *handler* as reachable without an API key. Put it under the route decorator, or wrap the handler: ``handler=public(share)``."""
    setattr(handler, FLAG, True)
    return handler


def open_routes(app: Any) -> list[str]:
    """Every ``@public`` route of *app* as ``"GET /storage/v1/share/{token}"``, with its full path. HEAD is not listed: it follows GET."""
    found: set[str] = set()

    def walk(routes: Any, prefix: str) -> None:
        for route in routes:
            inner = getattr(route, "routes", None)
            if inner is not None and not hasattr(route, "methods"):
                walk(inner, prefix + str(getattr(route, "raw_path", "") or ""))
                continue
            if not getattr(getattr(route, "handler", None), FLAG, False):
                continue
            path = prefix + str(getattr(route, "raw_path", "") or "")
            for method in getattr(route, "methods", None) or ():
                if method != "HEAD":
                    found.add(f"{method} {path or '/'}")

    walk(app.get_all_routes(), "")
    return sorted(found)
