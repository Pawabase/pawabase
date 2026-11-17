"""Blueprints (format 2): a whole Pawabase app as a ``.zip`` of YAML files.

* :mod:`.bundle` reads the zip: ``blueprint.yml``, its ``include:`` files, ``!file``/``!include``/``!csv`` references, ``${VARIABLES}``.
* :mod:`.document` says what each section may hold, checked with the Platform API's own request models.
* :mod:`.install` builds new environments from it; :mod:`.export` writes an environment back out as a bundle.

This replaces the single-JSON blueprint of ``pawabase_server.environments.blueprints``, which still works but is deprecated.
"""

from __future__ import annotations

from typing import Any

from pawabase_server.blueprints.bundle import Bundle, BundleError, Loaded, load, substitute
from pawabase_server.blueprints.document import (
    BlueprintError,
    Document,
    check,
    inline_credentials,
    read,
)

__all__ = [
    "Bundle",
    "BundleError",
    "BlueprintError",
    "Document",
    "Loaded",
    "load",
    "plan",
    "prepare",
    "read_zip",
]


def read_zip(data: bytes) -> Loaded:
    """A zip read into one document. Raises :class:`BundleError`."""
    return load(Bundle.from_zip(data))


def _declared(loaded: Loaded) -> dict[str, dict[str, Any]]:
    declared = loaded.document.get("variables") or {}
    if isinstance(declared, list):
        declared = {
            v if isinstance(v, str) else v.get("name"): ({} if isinstance(v, str) else v)
            for v in declared
        }
    return (
        {k: dict(v or {}) for k, v in declared.items() if isinstance(k, str)}
        if isinstance(declared, dict)
        else {}
    )


def prepare(loaded: Loaded, variables: dict[str, Any] | None = None) -> Document:
    """The document with its variables filled in, read and checked. Raises :class:`BlueprintError` (missing variables included)."""
    given = {
        **{
            k: v.get("default")
            for k, v in _declared(loaded).items()
            if v.get("default") is not None
        },
        **(variables or {}),
    }
    missing: set[str] = set()
    document = {k: v for k, v in loaded.document.items() if k != "variables"}
    filled = substitute(document, {k: v for k, v in given.items() if v is not None}, missing)
    if missing:
        raise BlueprintError(
            "variables", f"supply {', '.join(sorted(missing))} to install this blueprint"
        )
    doc = read({**filled, "variables": loaded.document.get("variables") or {}})
    check(doc)
    return doc


def plan(loaded: Loaded, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    """What installing would do, what it needs, and the first problem if there is one. Creates nothing."""
    declared = _declared(loaded)
    given = variables or {}
    names = sorted(set(declared) | loaded.variables)
    needed = []
    for name in names:
        spec = declared.get(name, {})
        needed.append({
            "name": name,
            "description": spec.get("description", ""),
            "secret": bool(spec.get("secret", True)),
            "required": spec.get("default") is None and name in loaded.variables,
            "default": spec.get("default") if not spec.get("secret") else None,
            "provided": name in given,
        })  # fmt: skip
    result: dict[str, Any] = {
        "name": str(loaded.document.get("name") or ""),
        "description": str(loaded.document.get("description") or ""),
        "version": str(loaded.document.get("version") or ""),
        "files": loaded.files,
        "variables": needed,
        "missing": [v["name"] for v in needed if v["required"] and not v["provided"]],
        "inline_credentials": inline_credentials(
            {k: v for k, v in loaded.document.items() if k not in ("variables", "data")}
        ),
        "problem": None,
    }
    # check everything that can be checked: fill the variables still missing with a stand-in so the rest is read too
    stand_in = {name: given.get(name, f"<{name}>") for name in names}
    try:
        doc = prepare(loaded, stand_in)
        result.update(environments=doc.environments, counts=doc.counts())
    except BlueprintError as exc:
        result["problem"] = {"where": exc.where, "message": exc.message}
    result["ok"] = result["problem"] is None
    return result
