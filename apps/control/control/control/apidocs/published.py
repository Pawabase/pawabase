"""An environment's published API reference: what its users' apps may call, for anyone the owner shares it with.

The owner switches it on with the ``public_docs`` setting and shapes it with ``api_docs`` (a title, an introduction, which parts
to show, tables to leave out). ``api_docs_password`` optionally locks it: the setting holds a hash, never the password.
Only the environment's own data API is ever published (its tables under ``/rest/v1``, plus the sign-in, storage and
realtime APIs every environment has); the management and admin APIs are never part of it.

The page itself is Pawabase Cloud's (``/docs/<org>/<project>/<environment>``); it reads :func:`reference` from this server, so
the switch and the password are checked here, where the API lives.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time
from typing import Any

from sillo.exceptions import HTTPException

#: The parts a reference can show, in the order it shows them.
SECTIONS = ("tables", "auth", "storage", "realtime")
#: Shown unless the owner chooses: everything.
DEFAULT_SECTIONS = SECTIONS
#: Parts earlier versions had: a stored choice may still name them, and they are ignored.
RETIRED_SECTIONS = {"ai", "routes", "flows"}
#: The platform's own APIs every environment has, by the part of the reference they belong to. Never /admin, /platform, /internal.
SERVICES = {
    "auth": "/auth/v1/",
    "storage": "/storage/v1/",
    "realtime": "/realtime/v1/",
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
        "ai",  # what earlier versions stored (a reader assistant): accepted and ignored
    }
    unknown = set(value) - known
    if unknown:
        raise ValueError(f"unknown option {sorted(unknown)[0]!r}")
    sections = [s for s in value.get("sections", list(DEFAULT_SECTIONS)) if s not in RETIRED_SECTIONS] if isinstance(value.get("sections"), list) else value.get("sections", list(DEFAULT_SECTIONS))
    if not isinstance(sections, list) or any(s not in SECTIONS for s in sections):
        raise ValueError(f"sections are some of {', '.join(SECTIONS)}")
    hidden = value.get("hidden") or []
    if (
        not isinstance(hidden, list)
        or len(hidden) > 500
        or any(not isinstance(h, str) or len(h) > 300 for h in hidden)
    ):
        raise ValueError(
            "hidden is a list of table names"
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
        raise ValueError("notes map a table to text of at most 4000 characters")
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
    document: dict[str, Any], chosen: dict[str, Any], prefix: str
) -> dict[str, Any]:
    """*document* with only the parts the owner publishes: their tables, minus what they hid."""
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
            if "tables" not in chosen["sections"] or _table(path, prefix) in hidden:
                continue
            kept[method] = {**operation, "x-pawabase-kind": "tables"}
        if any(isinstance(v, dict) for v in kept.values()):
            paths[path] = kept
    return {**document, "paths": paths}


def reference(
    *,
    environment: Any,
    settings: dict[str, Any],
    document: dict[str, Any],
    prefix: str,
    api_url: str,
    project_name: str | None = None,
    runtime: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Everything the public page shows. Nothing secret: no keys, no settings beyond the reference's own options."""
    chosen = options(settings)
    info = document.get("info") or {}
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
        "assistant": False,
        "document": with_services(
            published_document(document, chosen, prefix),
            runtime,
            chosen,
        ),
    }


def outline(document: dict[str, Any], prefix: str) -> dict[str, list[str]]:
    """Every table the environment has (before anything is hidden): what Studio lists to choose from."""
    found = {_table(path, prefix) for path in (document.get("paths") or {}) if path.startswith(prefix)}
    return {"tables": sorted(name for name in found if name)}


# ── the password ─────────────────────────────────────────────────────────────


def unlock(settings: dict[str, Any], given: str | None, *, address: str) -> None:
    """Let the caller in, or raise 401 (password needed or wrong) or 429 (too many wrong ones from this address)."""
    stored = settings.get("api_docs_password")
    if not stored:
        return
    key = (address)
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
