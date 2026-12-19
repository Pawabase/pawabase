"""An environment's published API reference: what its users' apps may call, for anyone the owner shares it with.

The owner switches it on with the ``public_docs`` setting and shapes it with ``api_docs`` (a title, an introduction, which parts
to show, tables and routes to leave out). ``api_docs_password`` optionally locks it: the setting holds a hash, never the password.
Only the environment's own data API is ever published (its tables and routes under ``/rest/v1``, plus the sign-in, storage and
realtime APIs every environment has); the management and admin APIs are never part of it.

The page itself is Pawabase Cloud's (``/docs/<org>/<project>/<environment>``); it reads :func:`reference` from this server, so
the switch and the password are checked here, where the API lives.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from typing import Any

from sillo.exceptions import HTTPException

#: The parts a reference can show, in the order it shows them.
SECTIONS = ("tables", "routes", "flows", "auth", "storage", "realtime", "ai")
#: Shown unless the owner chooses: everything but AI, which only helps once the environment has models.
DEFAULT_SECTIONS = ("tables", "routes", "flows", "auth", "storage", "realtime")
#: The platform's own APIs every environment has, by the part of the reference they belong to. Never /admin, /platform, /internal.
SERVICES = {
    "auth": "/auth/v1/",
    "storage": "/storage/v1/",
    "realtime": "/realtime/v1/",
    "ai": "/ai/v1/",
}
#: The languages a reader can pick; the SDKs first.
LANGUAGES = (
    "js-sdk",
    "python-sdk",
    "curl",
    "js",
    "python",
    "go",
    "php",
    "ruby",
    "dart",
    "swift",
    "kotlin",
    "csharp",
)
#: A stored password: ``scrypt$<n>$<r>$<p>$<salt>$<hash>``, base64 without padding.
HASHED = re.compile(r"^scrypt\$\d+\$\d+\$\d+\$[A-Za-z0-9+/]+\$[A-Za-z0-9+/]+$")
SCRYPT = {"n": 2**14, "r": 8, "p": 1}
MIN_PASSWORD = 6
MAX_PASSWORD = 200
#: Wrong passwords one address may try against one environment in a window.
MAX_MISSES = 10
MISS_WINDOW = 600.0

_misses: dict[tuple[str, str], list[float]] = {}


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text + "=" * (-len(text) % 4))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **SCRYPT, dklen=32)
    return f"scrypt${SCRYPT['n']}${SCRYPT['r']}${SCRYPT['p']}${_b64(salt)}${_b64(digest)}"


def check_password(password: str, stored: str) -> bool:
    if not HASHED.match(stored or ""):
        return False
    _, n, r, p, salt, digest = stored.split("$")
    expected = _unb64(digest)
    found = hashlib.scrypt(
        password.encode()[:MAX_PASSWORD],
        salt=_unb64(salt),
        n=int(n),
        r=int(r),
        p=int(p),
        dklen=len(expected),
    )
    return hmac.compare_digest(found, expected)


# ── settings ─────────────────────────────────────────────────────────────────


def _text(value: Any, name: str, limit: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"{name} is text of at most {limit} characters")
    return value.strip()


def _clean_ai(value: Any) -> dict[str, Any]:
    """The reader's assistant: on or off, the owner's words for it, and how many questions an hour. Readers bring the model and key."""
    if value in (None, {}):
        return {"enabled": False, "instructions": "", "per_hour": 60}
    if not isinstance(value, dict):
        raise ValueError("ai must be an object")
    unknown = set(value) - {
        "enabled",
        "model",
        "instructions",
        "per_hour",
    }  # "model": what earlier versions stored, now unused
    if unknown:
        raise ValueError(f"unknown ai option {sorted(unknown)[0]!r}")
    per_hour = value.get("per_hour", 60)
    if not isinstance(per_hour, int) or isinstance(per_hour, bool) or not 1 <= per_hour <= 10_000:
        raise ValueError("ai.per_hour is a whole number from 1 to 10000")
    return {
        "enabled": bool(value.get("enabled")),
        "instructions": _text(value.get("instructions"), "ai.instructions", 2000),
        "per_hour": per_hour,
    }


def clean_options(value: Any) -> dict[str, Any]:
    """``api_docs``: what the reference says and shows, how readers use it, and its assistant. Raises ``ValueError`` with the reason."""
    if not isinstance(value, dict):
        raise ValueError("must be an object")
    known = {
        "title",
        "intro",
        "sections",
        "hidden",
        "notes",
        "default_language",
        "try_it",
        "support",
        "ai",
    }
    unknown = set(value) - known
    if unknown:
        raise ValueError(f"unknown option {sorted(unknown)[0]!r}")
    sections = value.get("sections", list(DEFAULT_SECTIONS))
    if not isinstance(sections, list) or any(s not in SECTIONS for s in sections):
        raise ValueError(f"sections are some of {', '.join(SECTIONS)}")
    hidden = value.get("hidden") or []
    if (
        not isinstance(hidden, list)
        or len(hidden) > 500
        or any(not isinstance(h, str) or len(h) > 300 for h in hidden)
    ):
        raise ValueError(
            "hidden is a list of table names, routes like 'GET /items/{id}' and flows like 'flow:checkout'"
        )
    notes = value.get("notes") or {}
    if (
        not isinstance(notes, dict)
        or len(notes) > 500
        or any(
            not isinstance(k, str) or len(k) > 300 or not isinstance(v, str) or len(v) > 4000
            for k, v in notes.items()
        )
    ):
        raise ValueError("notes map a table, route or flow to text of at most 4000 characters")
    language = value.get("default_language") or "js-sdk"
    if language not in LANGUAGES:
        raise ValueError(f"default_language is one of {', '.join(LANGUAGES)}")
    return {
        "title": _text(value.get("title"), "title", 80),
        "intro": _text(value.get("intro"), "intro", 4000),
        "sections": [s for s in SECTIONS if s in sections],
        "hidden": sorted(set(hidden)),
        "notes": {k: v.strip() for k, v in notes.items() if v.strip()},
        "default_language": language,
        "try_it": bool(value.get("try_it", True)),
        "support": _text(value.get("support"), "support", 300),
        "ai": _clean_ai(value.get("ai")),
    }


def clean_password(value: Any) -> str:
    """``api_docs_password``: a new password is hashed; a stored hash (a whole settings object sent back) is kept as it is."""
    if not isinstance(value, str):
        raise ValueError("must be text")
    if HASHED.match(value):
        return value
    if not MIN_PASSWORD <= len(value) <= MAX_PASSWORD:
        raise ValueError(f"must be {MIN_PASSWORD} to {MAX_PASSWORD} characters")
    return hash_password(value)


def options(settings: dict[str, Any]) -> dict[str, Any]:
    try:
        return clean_options(settings.get("api_docs") or {})
    except ValueError:
        return clean_options({})


# ── the reference ────────────────────────────────────────────────────────────


class Shape:
    """What an environment really has: its routes (by ``"METHOD /path"``, and the group each belongs to) and its tables.

    A path in the document is a route when a route defines it, part of the data API when it sits under a table, and a route
    otherwise: never a table made up from a path's first word (an app with only routes once showed as dozens of "tables").
    """

    def __init__(self, routes: list[Any] | None = None, tables: Any = None) -> None:
        self.groups: dict[str, str] = {}
        for route in routes or []:
            if not getattr(route, "enabled", True):
                continue
            key = f"{str(route.method).upper()} {route.path}"
            tags = [
                t for t in (getattr(route, "tags", None) or []) if isinstance(t, str) and t.strip()
            ]
            name = str(getattr(route, "name", "") or "")
            first = route.path.strip("/").split("/", 1)[0]
            self.groups[key] = (
                tags[0] if tags else name.split(".", 1)[0] if "." in name else first or "routes"
            )
        self.tables = set(tables or ())
        self.known = routes is not None or tables is not None

    def kind(self, method: str, local: str, operation: dict[str, Any]) -> str:
        if self.known:
            if f"{method.upper()} {local}" in self.groups:
                return "routes"
            return "tables" if local.strip("/").split("/", 1)[0] in self.tables else "routes"
        tags = [str(t).lower() for t in operation.get("tags") or []]
        if "routes" in tags or str(operation.get("operationId") or "").startswith("route."):
            return "routes"
        return "tables"

    def group(self, method: str, local: str, operation: dict[str, Any]) -> str:
        found = self.groups.get(f"{method.upper()} {local}")
        if found:
            return found
        tags = [str(t) for t in operation.get("tags") or [] if str(t).lower() != "routes"]
        return tags[0] if tags else local.strip("/").split("/", 1)[0] or "routes"


def _table(path: str, prefix: str) -> str:
    return path[len(prefix) :].strip("/").split("/", 1)[0]


def with_services(
    document: dict[str, Any], runtime: dict[str, Any] | None, chosen: dict[str, Any]
) -> dict[str, Any]:
    """*document* plus the sign-in, storage, realtime and AI endpoints of the server's own document, for the parts the owner shows."""
    if not runtime:
        return document
    paths = dict(document.get("paths") or {})
    for path, item in (runtime.get("paths") or {}).items():
        part = next((name for name, start in SERVICES.items() if path.startswith(start)), None)
        if part is None or part not in chosen["sections"]:
            continue
        kept = {
            method: {**operation, "x-pawabase-kind": part}
            for method, operation in item.items()
            if isinstance(operation, dict) and method.lower() != "head"
        }
        if kept:
            paths[path] = kept
    components = dict(document.get("components") or {})
    schemas = {
        **((runtime.get("components") or {}).get("schemas") or {}),
        **(components.get("schemas") or {}),
    }
    return {**document, "paths": paths, "components": {**components, "schemas": schemas}}


def published_document(
    document: dict[str, Any], chosen: dict[str, Any], prefix: str, shape: Shape | None = None
) -> dict[str, Any]:
    """*document* with only the parts the owner publishes: their tables and routes, minus what they hid."""
    hidden = set(chosen["hidden"])
    paths: dict[str, Any] = {}
    for path, item in (document.get("paths") or {}).items():
        if not path.startswith(prefix):
            continue  # only the data API, whatever else a document ever grows
        kept: dict[str, Any] = {}
        for method, operation in item.items():
            if not isinstance(operation, dict):
                kept[method] = operation
                continue
            if method.lower() == "head":
                continue  # every GET's automatic twin: noise in a reference
            local = path[len(prefix) :] or "/"
            shape = shape or Shape()
            kind = shape.kind(method, local, operation)
            if kind not in chosen["sections"]:
                continue
            if kind == "tables" and _table(path, prefix) in hidden:
                continue
            if kind == "routes" and f"{method.upper()} {local}" in hidden:
                continue
            extra = (
                {"x-pawabase-group": shape.group(method, local, operation)}
                if kind == "routes"
                else {}
            )
            kept[method] = {**operation, "x-pawabase-kind": kind, **extra}
        if any(isinstance(v, dict) for v in kept.values()):
            paths[path] = kept
    return {**document, "paths": paths}


INPUT_REF = re.compile(r"(?:\{\{\s*input|\$input)\.([A-Za-z_][A-Za-z0-9_]*)")


def flow_endpoints(flows: dict[str, Any]) -> list[dict[str, Any]]:
    """Flows anyone with a key may run at ``POST /flows/v1/<name>``: an HTTP trigger without a path (a path makes it a route).

    The input fields are the ones the flow reads (``{{ input.x }}`` and ``$input.x``), so an example sends what it uses.
    """
    found: list[dict[str, Any]] = []
    for name, flow in sorted(flows.items()):
        if not getattr(flow, "enabled", True):
            continue
        definition = getattr(flow, "definition", None) or {}
        trigger = next(
            (
                (n.get("data") or {}).get("config") or {}
                for n in definition.get("nodes") or []
                if (n.get("data") or {}).get("block") == "trigger.http"
                and not ((n.get("data") or {}).get("config") or {}).get("path")
            ),
            None,
        )
        if trigger is None:
            continue
        policy = trigger.get("policy") or "authenticated"
        reads = sorted(set(INPUT_REF.findall(json.dumps(definition))))
        found.append(
            {
                "name": name,
                "description": getattr(flow, "description", "") or "",
                "method": "POST",
                "path": f"/flows/v1/{name}",
                "policy": policy if isinstance(policy, str) else "custom",
                "input": reads,
            }
        )
    return found


BODY_REF = re.compile(r"(?:\{\{\s*input|\$input)\.body\.([A-Za-z_][A-Za-z0-9_]*)")


def route_inputs(routes: list[Any], flows: dict[str, Any]) -> dict[str, list[str]]:
    """For routes that declare no input: the body fields their flow reads (``{{ input.body.x }}``), keyed ``"POST /orders/{id}/pay"``."""
    found: dict[str, list[str]] = {}
    for route in routes or []:
        if getattr(route, "input_fields", None) or getattr(route, "input_schema", None):
            continue
        flow = (
            flows.get(getattr(route, "handler", ""))
            if getattr(route, "handler_type", "flow") == "flow"
            else None
        )
        if flow is None:
            continue
        reads = sorted(set(BODY_REF.findall(json.dumps(getattr(flow, "definition", None) or {}))))
        if reads:
            found[f"{str(route.method).upper()} {route.path}"] = reads
    return found


def reference(
    *,
    environment: Any,
    settings: dict[str, Any],
    document: dict[str, Any],
    prefix: str,
    api_url: str,
    project_name: str | None = None,
    flows: dict[str, Any] | None = None,
    routes: list[Any] | None = None,
    runtime: dict[str, Any] | None = None,
    tables: Any = None,
) -> dict[str, Any]:
    """Everything the public page shows. Nothing secret: no keys, no settings beyond the reference's own options."""
    chosen = options(settings)
    info = document.get("info") or {}
    hidden = set(chosen["hidden"])
    shown_flows = (
        [f for f in flow_endpoints(flows or {}) if f"flow:{f['name']}" not in hidden]
        if "flows" in chosen["sections"]
        else []
    )
    return {
        "title": chosen["title"] or f"{project_name or environment.slug or environment.name} API",
        "intro": chosen["intro"],
        "sections": chosen["sections"],
        "environment": environment.slug or environment.name,
        "full_environment": environment.name,
        "project": getattr(environment, "project_id", None) or "",
        "api_url": api_url.rstrip("/"),
        "version": info.get("version", ""),
        "notes": chosen["notes"],
        "default_language": chosen["default_language"],
        "try_it": chosen["try_it"],
        "support": chosen["support"],
        # Whether readers can ask (with their own AI key); the owner's instructions stay on the server.
        "assistant": bool(chosen["ai"]["enabled"]),
        "flows": shown_flows,
        "route_inputs": route_inputs(routes or [], flows or {}),
        "document": with_services(
            published_document(
                document,
                chosen,
                prefix,
                Shape(routes, tables) if routes is not None or tables is not None else None,
            ),
            runtime,
            chosen,
        ),
    }


def outline(
    document: dict[str, Any],
    prefix: str,
    flows: dict[str, Any] | None = None,
    routes: list[Any] | None = None,
    tables: Any = None,
) -> dict[str, list[str]]:
    """Every table, route and flow endpoint the environment has (before anything is hidden): what Studio lists to choose from."""
    shape = Shape(routes, tables) if routes is not None or tables is not None else Shape()
    found_tables: set[str] = set()
    found_routes: set[str] = set()
    for path, item in (document.get("paths") or {}).items():
        if not path.startswith(prefix):
            continue
        for method, operation in item.items():
            if not isinstance(operation, dict) or method.lower() == "head":
                continue
            local = path[len(prefix) :] or "/"
            if shape.kind(method, local, operation) == "routes":
                found_routes.add(f"{method.upper()} {local}")
            else:
                found_tables.add(_table(path, prefix))
    return {
        "tables": sorted(t for t in found_tables if t),
        "routes": sorted(found_routes),
        "flows": [f["name"] for f in flow_endpoints(flows or {})],
    }


# ── the password ─────────────────────────────────────────────────────────────


def unlock(settings: dict[str, Any], given: str | None, *, env: str, address: str) -> None:
    """Let the caller in, or raise 401 (password needed or wrong) or 429 (too many wrong ones from this address)."""
    stored = settings.get("api_docs_password")
    if not stored:
        return
    key = (env, address)
    now = time.monotonic()
    recent = [t for t in _misses.get(key, []) if now - t < MISS_WINDOW]
    if len(recent) >= MAX_MISSES:
        raise HTTPException(
            status_code=429,
            detail="Too many wrong passwords. Try again in a few minutes.",
            headers={"retry-after": str(int(MISS_WINDOW))},
        )
    if given and check_password(given, stored):
        _misses.pop(key, None)
        return
    if given:
        recent.append(now)
        if len(_misses) > 10_000:
            _misses.clear()
        _misses[key] = recent
    raise HTTPException(
        status_code=401,
        detail={
            "protected": True,
            "message": "Wrong password." if given else "This API reference needs a password.",
        },
    )
