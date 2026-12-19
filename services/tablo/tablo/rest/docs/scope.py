"""Documents apikey auth, and the optional project and environment hints, on an
OpenAPI spec built by Sillo (``compiled.build_openapi(...)``).

An API key belongs to a project and reaches all of its environments or only
some. A request names its project (``x-project-id`` or ``?project=``) and,
when it is not the project's default, its environment (``x-environment`` or
``?environment=``) by its name in the project. The gateway refuses a key of
another project, or one that does not reach the environment named (kessi decides). This module is the single place
that documents it, so the generated OpenAPI specs can't drift from what the
gateway enforces.
"""

from __future__ import annotations

from typing import Any

#: Accepted on every apikey-authenticated operation.
SCOPE_QUERY_PARAMS: list[dict[str, Any]] = [
    {
        "name": "project",
        "in": "query",
        "required": False,
        "schema": {"type": "string"},
        "description": "The project's id, as the x-project-id header does. A key of another project is refused.",
    },
    {
        "name": "environment",
        "in": "query",
        "required": False,
        "schema": {"type": "string"},
        "description": "The environment by its name in the project (production), as the x-environment header does. Left out, the project's default environment; one the key does not reach is refused.",
    },
]


def add_apikey_security(spec_dict: dict[str, Any]) -> dict[str, Any]:
    """Add the apikey security scheme, and the optional environment query
    param, to every operation in an OpenAPI spec."""
    if "components" not in spec_dict:
        spec_dict["components"] = {}
    if "securitySchemes" not in spec_dict["components"]:
        spec_dict["components"]["securitySchemes"] = {}

    spec_dict["components"]["securitySchemes"]["apikey"] = {
        "type": "apiKey",
        "in": "header",
        "name": "apikey",
        "description": (
            "A key of the project: secret (pb_sk_) or publishable (pb_pk_). Include as: apikey: <your_key>, with "
            "x-project-id: <project id> and, for an environment other than the project's default, x-environment: <name>."
        ),
    }

    spec_dict["components"]["securitySchemes"].setdefault(
        "bearer",
        {"type": "http", "scheme": "bearer", "bearerFormat": "JWT", "description": "A signed-in person's access token."},
    )

    both_auth = [{"apikey": []}, {"bearer": []}]
    spec_dict["security"] = both_auth

    for path_item in spec_dict.get("paths", {}).values():
        if not isinstance(path_item, dict):
            continue
        for operation in path_item.values():
            if not (isinstance(operation, dict) and "operationId" in operation):
                continue
            operation["security"] = both_auth
            params = operation.setdefault("parameters", [])
            existing = {p.get("name") for p in params if isinstance(p, dict)}
            for scope_param in SCOPE_QUERY_PARAMS:
                if scope_param["name"] not in existing:
                    params.append(scope_param)

    return spec_dict
