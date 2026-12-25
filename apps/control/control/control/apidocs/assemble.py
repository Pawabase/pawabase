"""The instance's OpenAPI document: each service's own ``/openapi.json``, merged."""

from __future__ import annotations

import json
from typing import Any

from control.container import Control
from control.control.definitions.client import PlatformApi, rows_of
from control.control.services import DOCUMENTED, ServiceError, services_of


async def service_document(n: Control, service: str) -> dict[str, Any]:
    try:
        if service == "control":
            app = services_of(n).app
            if app is None:
                return {}
            return json.loads(app.build_openapi())
        return await services_of(n).call("GET", "/openapi.json", service=service)
    except (ServiceError, Exception):  # noqa: BLE001 - a service that is down is left out of the catalogue
        return {}


async def assembled(n: Control) -> dict[str, Any]:
    """Every documented service's paths, in one document."""
    paths: dict[str, Any] = {}
    schemas: dict[str, Any] = {}
    info = {"title": n.settings.project_name, "version": "1"}
    for service in (*filter(n.has, DOCUMENTED), "control"):
        document = await service_document(n, service)
        paths.update(document.get("paths") or {})
        schemas.update((document.get("components") or {}).get("schemas") or {})
        if document.get("info"):
            info = document["info"] if service == "control" else info
    return {"openapi": "3.1.0", "info": info, "paths": paths, "components": {"schemas": schemas}}


async def environment_state(n: Control) -> Any:
    from control.control.access import project_row
    from control.control.apidocs.state import of_rows

    found = await project_row(n)
    api = PlatformApi(n)
    resources = rows_of(await api.call("GET", "resources"))
    try:
        flows = rows_of(await api.call("GET", "flows"))
    except ServiceError:
        flows = []
    try:
        routes = rows_of(await api.call("GET", "routes"))
    except ServiceError:
        routes = []
    return of_rows(
        project_ref=n.settings.project_ref,
        settings=found.get("settings") or {},
        project_name=found.get("project_name") or n.settings.project_name,
        resources=resources,
        flows=flows,
        routes=routes,
    )


async def environment_openapi(n: Control, version: str = "v1") -> dict[str, Any]:
    """tablo's compiled document, completed with examples and every possible response."""
    from control.control.apidocs.environment import environment_document

    state = await environment_state(n)
    try:
        document = await PlatformApi(n).call("GET", "openapi", params={"version": version})
    except ServiceError:
        document = {"openapi": "3.1.0", "info": {"title": f"{n.settings.project_name} API", "version": version}, "paths": {}, "components": {"schemas": {}}}
    if not isinstance(document, dict):
        document = {}
    return environment_document(document, state, f"/rest/{version}")
