"""Write the public API reference the docs site renders (pawabase-docs/openapi/public.json).

It is the server's own OpenAPI document cut down to what apps call (accounts, files, realtime, AI, flows, inbound webhooks, health),
with references inlined, tags named as the docs name them, and each operation's credentials stated.  Management routes are left out:
they have their own reference.

    SILLO_ENV_FILE= .venv/bin/python scripts/export_public_openapi.py ../pawabase-docs/openapi/public.json
"""

from __future__ import annotations

import copy
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from pawabase_server.app import create_app
from pawabase_server.settings import Settings

PREFIXES = (
    "/auth/v1",
    "/ai/v1",
    "/storage/v1",
    "/realtime/v1",
    "/flows/v1",
    "/hooks/v1",
    "/health/v1",
)
METHODS = ("get", "post", "put", "patch", "delete")
INFO = {
    "title": "Pawabase API",
    "version": "1",
    "description": "The HTTP API your apps call: accounts and sign-in, files, realtime, AI and agents, flows and webhooks. Send your key in the `apikey` header; calls made for a signed-in person also send `Authorization: Bearer <access token>`. Data (tables) have their own generated reference in Studio's API Explorer.",
}
SERVERS = [
    {
        "url": "{api}",
        "variables": {
            "api": {
                "default": "https://api.example.com",
                "description": "Your project's API address, shown in Studio.",
            }
        },
    }
]
SECURITY_SCHEMES = {
    "apikey": {
        "type": "apiKey",
        "in": "header",
        "name": "apikey",
        "description": "Your publishable (`pb_pk_…`) or secret (`pb_sk_…`) key.",
    },
    "bearerAuth": {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "JWT",
        "description": "The signed-in person's access token.",
    },
}
TAGS = {
    "storage": "Storage",
    "ai": "AI",
    "flows": "Flows",
    "webhooks": "Inbound webhooks",
    "health": "Health",
    "Auth": "Accounts and sign-in",
    "oauth": "Social sign-in",
    "saml": "Enterprise sign-in",
    "mfa": "Two-step verification",
    "sessions": "Sessions",
    "organizations": "Organizations and teams",
    "api-keys": "User API keys",
    "devices": "Devices",
    "realtime": "Realtime",
    "Realtime": "Realtime",
}
#: Operations named otherwise than their router's tag.
TAG_FOR = {"/auth/v1/sso/lookup": "Enterprise sign-in", "/auth/v1/captcha/": "Bot protection"}
#: Operations that need only a key: no one is signed in yet, or the caller is a server or another service.
KEY_ONLY = {
    "get /storage/v1/share/{token}",
    "post /hooks/v1/{env}/{slug}",
    "get /health/v1",
    "post /auth/v1/signup",
    "post /auth/v1/token",
    "get /auth/v1/token-keys/{env}/jwks",
    "post /auth/v1/token-profiles/issue",
    "post /auth/v1/sso/lookup",
    "post /auth/v1/captcha/challenge",
    "post /auth/v1/captcha/redeem",
    "post /auth/v1/captcha/siteverify",
    "get /auth/v1/captcha/widget.js",
}


def inline(node: Any, document: dict[str, Any], seen: tuple[str, ...] = ()) -> Any:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/"):
            if ref in seen:
                return {"type": "object"}
            target: Any = document
            for part in ref.removeprefix("#/").split("/"):
                target = target[part]
            rest = {k: v for k, v in node.items() if k != "$ref"}
            return inline({**copy.deepcopy(target), **rest}, document, (*seen, ref))
        return {k: inline(v, document, seen) for k, v in node.items()}
    if isinstance(node, list):
        return [inline(item, document, seen) for item in node]
    return node


def tag(path: str, operation: dict[str, Any]) -> list[str]:
    for prefix, name in TAG_FOR.items():
        if path.startswith(prefix):
            return [name]
    return [TAGS.get(t, t) for t in operation.get("tags") or []]


def main(out: str) -> None:
    directory = tempfile.mkdtemp()
    app = create_app(
        Settings(
            _env_file=None,
            app_env="testing",
            database_url=f"sqlite://{directory}/p.db",
            db_generate_schemas=True,
        )
    )
    document = json.loads(app.build_openapi())
    paths: dict[str, Any] = {}
    for path, item in document["paths"].items():
        if not path.startswith(PREFIXES):
            continue
        kept = {}
        for method in METHODS:
            operation = item.get(method)
            if not isinstance(operation, dict):
                continue
            operation = inline(operation, document)
            operation["tags"] = tag(path, operation)
            key_only = f"{method} {path}" in KEY_ONLY
            operation["security"] = (
                [{"apikey": []}] if key_only else [{"apikey": [], "bearerAuth": []}]
            )
            kept[method] = operation
        if kept:
            paths[path] = kept
    public = {
        "openapi": "3.1.0",  # the schemas use 3.1 (JSON Schema) forms such as "examples" and type lists
        "info": INFO,
        "servers": SERVERS,
        "paths": paths,
        "components": {"schemas": {}, "securitySchemes": SECURITY_SCHEMES},
    }
    Path(out).write_text(json.dumps(public, indent=1, ensure_ascii=False) + "\n")
    print(f"{len(paths)} paths, {sum(len(v) for v in paths.values())} operations -> {out}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "public.json")
