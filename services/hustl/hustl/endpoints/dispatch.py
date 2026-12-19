"""Handing ``/rest/<version>/*`` custom routes to the environment's compiled application.

Tablo owns resource routes under the same prefix. In this process hustl serves the custom routes and mounted Python; a request that
matches neither is answered 404. The gateway is what sends a resource path to tablo and a custom path here.
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace
from typing import Any

from gatekit.context import SCOPE_KEY
from sillo.exceptions import HTTPException

from hustl.container import Hustl

FORWARDED_KEYS = ("user", "auth", "auth_scheme", "route", "pawabase.policy", "pawabase.plan")
REST_PATH = re.compile(r"^/rest/(?P<version>v[1-9][0-9]*)(?:/|$)")
CONVERTER = re.compile(r"\{(\w+)(?::[^}]*)?\}")


def route_template(compiled: Any, scope: dict[str, Any], prefix: str) -> str | None:
    probe = dict(scope)
    for route in getattr(getattr(compiled, "router", None), "routes", ()):
        try:
            status, _ = route.match(probe)
        except Exception:
            continue
        if getattr(status, "name", "") == "FULL":
            return prefix + CONVERTER.sub(r"{\1}", route.raw_path)
    return None


async def _send_json(send, status: int, body: dict[str, Any] | str) -> None:
    payload = json.dumps(body).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(payload)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": payload})


class CustomRouteDispatcher:
    def __init__(self, app: Any, *, hustl: Hustl) -> None:
        self.app = app
        self.hustl = hustl

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        match = REST_PATH.match(path) if scope["type"] == "http" else None
        if match is None:
            await self.app(scope, receive, send)
            return
        context = scope.get(SCOPE_KEY)
        if context is None:
            await _send_json(send, 401, {"error": "missing_api_key", "message": "Send an API key in the apikey header."})
            return
        version = match.group("version")
        try:
            if version == "v1":
                state = await self.hustl.state(context.env)
            else:
                found = await self.hustl.services.version(context.env, version)
                if found is None:
                    await _send_json(send, 404, {"error": "api_version_unavailable", "message": f"no version {version}"})
                    return
                if found.get("status") == "retired":
                    await _send_json(send, 410, {"error": "api_version_unavailable", "message": f"version {version} is retired"})
                    return
                state = await self.hustl.state(context.env)
        except HTTPException as exc:
            await _send_json(send, exc.status_code, {"error": "api_version_unavailable", "message": str(exc.detail)})
            return
        prefix = f"/rest/{version}"
        compiled = await state.compiled()
        inner = dict(scope)
        rest = path[len(prefix) :] or "/"
        inner["path"] = rest
        inner["raw_path"] = rest.encode()
        inner["root_path"] = scope.get("root_path", "") + prefix
        try:
            await compiled(inner, receive, send)
        finally:
            for key in FORWARDED_KEYS:
                if key in inner:
                    scope[key] = inner[key]
            if scope.get("route") is None:
                template = route_template(compiled, inner, prefix)
                if template:
                    scope["route"] = SimpleNamespace(path=template)
