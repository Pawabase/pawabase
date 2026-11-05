"""Baseline OpenAPI contracts for Pawabase's hand-written routes.

The data-plane compiler already emits precise request and response schemas from
a project's definitions.  The platform, identity and service routes are
ordinary Python handlers, however, and historically most of them returned a
plain ``dict`` without attaching its documentation metadata.  Sillo then had
no contract to publish and rendered the same placeholder response for every
operation.

This module completes that metadata after all routers have registered.  It is
documentation-only: it never enables validation or reshapes a live response.
Handlers may opt into stricter, endpoint-specific ``response_model`` contracts
over time; until then every operation truthfully advertises a JSON object and
the uniform error envelopes callers must handle.
"""

from __future__ import annotations

import inspect
import re
from typing import Any

from pydantic import BaseModel, RootModel
from sillo.core.routing import Route, Router
from sillo.core.routing.grouping import Group

from pawabase_server.apidocs.contracts import install
from pawabase_server.compiler.errors import ErrorDetail, ValidationErrors


class JsonObject(RootModel[dict[str, Any]]):
    """A JSON object returned by a hand-written Pawabase endpoint.

    Endpoint-specific response models are preferred where a stable object is
    available.  This model replaces the misleading example-only fallback for
    existing handlers whose response is assembled dynamically.
    """


# These are the API-level failures a caller can receive across the service.
# Route-specific mappings win, so a handler can document a richer response.
COMMON_ERRORS: dict[int, type[BaseModel]] = {
    400: ErrorDetail,
    401: ErrorDetail,
    403: ErrorDetail,
    404: ErrorDetail,
    409: ErrorDetail,
    422: ValidationErrors,
    429: ErrorDetail,
    500: ErrorDetail,
}

_API_INTERNAL_PREFIXES = ("/internal/v1/",)


def complete_documentation(app: Any) -> None:
    """Attach complete baseline documentation to every registered API route.

    The internal service API is intentionally included: its service-token
    security requirement stays in the document, so visibility in the Explorer
    does not make it publicly callable.
    """
    seen: set[int] = set()
    for path, route in _walk(app.router):
        if id(route) in seen:
            continue
        seen.add(id(route))

        # Internal endpoints are part of Pawabase's supported service
        # contract.  Static pages, downloads and the public docs UI retain
        # their explicit exclusion.
        if path.startswith(_API_INTERNAL_PREFIXES):
            route.exclude_from_schema = False
        if route.exclude_from_schema:
            continue

        route.summary = route.summary or _summary(route, path)
        route.description = route.description or _description(route, path)
        route.tags = route.tags or [_tag(path)]

        # Some established handlers intentionally parse a free-form JSON body
        # themselves (webhooks, function invocation and raw storage writes).
        # Publish that fact without assigning ``request_model`` and thereby
        # changing what the running endpoint accepts.
        if route.request_model is None and route.methods - {"GET", "HEAD", "DELETE", "OPTIONS"}:
            route.openapi_request_model = JsonObject

        documented = dict(route.responses or {})
        if not any(200 <= int(code) < 300 for code in documented):
            documented[200] = JsonObject
        for status, model in COMMON_ERRORS.items():
            documented.setdefault(status, model)
        route.responses = documented
    install(app)


def _walk(node: Any, prefix: str = "") -> list[tuple[str, Route]]:
    """Collect routes with their mounted paths without relying on private app state."""
    if isinstance(node, Route):
        return [(_join(prefix, node.raw_path), node)]
    if isinstance(node, Router):
        prefix = _join(prefix, node.prefix or "")
        children = node.routes
    elif isinstance(node, Group):
        prefix = _join(prefix, node.path or "")
        children = getattr(node, "routes", None)
        if children is None and isinstance(getattr(node, "_base_app", None), Router):
            children = node._base_app.routes
    else:
        children = getattr(node, "routes", ())

    routes: list[tuple[str, Route]] = []
    for child in children or ():
        routes.extend(_walk(child, prefix))
    return routes


def _join(prefix: str, path: str) -> str:
    return "/" + "/".join(part.strip("/") for part in (prefix, path) if part.strip("/"))


def _summary(route: Route, path: str) -> str:
    name = getattr(route.handler, "__name__", "endpoint").replace("_", " ")
    return f"{next(iter(route.methods), 'GET').title()} {name}"


def _description(route: Route, path: str) -> str:
    docstring = inspect.getdoc(route.handler)
    if docstring:
        return docstring
    access = (
        "Requires the documented authentication scheme." if route.security else "Public endpoint."
    )
    body = (
        " Its JSON request body is validated against the request model shown below."
        if route.request_model is not None
        else ""
    )
    return f"Pawabase API operation at `{path}`. {access}{body}"


def _tag(path: str) -> str:
    segment = next((part for part in path.split("/") if part), "api")
    return re.sub(r"[^a-z0-9]+", " ", segment, flags=re.IGNORECASE).title()
