"""Making and removing environments: the registry is kessi's, what they are filled with is copied here."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

from sillo.exceptions import HTTPException

from nesto.container import Nesto
from nesto.control.environments import envvars
from nesto.control.services import ServiceError, services_of

logger = logging.getLogger("nesto.control.environments")
#: Names kessi takes for a new environment.
CREATABLE = r"^[a-z][a-z0-9-]{0,62}$"


def check_name(name: str, existing: Iterable[str]) -> None:
    """Refuse a name whose ``<NAME>_*`` variables would be read by another environment."""
    problem = envvars.name_problem(name, [other for other in existing if other != name])
    if problem:
        raise HTTPException(status_code=422, detail=problem)


async def create(
    n: Nesto, name: str, *, env: str, auth: dict[str, Any] | None = None, settings: dict[str, Any] | None = None, default_keys: bool = True
) -> dict[str, Any]:
    """The new environment as kessi shows it, with its ``keys``. *env* is the environment the caller's key is for."""
    body = {"name": name, "auth": auth or {}, "settings": {"public_docs": False, **(settings or {})}, "default_keys": default_keys}
    return await services_of(n).call("POST", "/platform/v1/envs", env=env, service="kessi", json=body)


async def delete(n: Nesto, name: str) -> None:
    """Remove it from the registry; ``environment.deleted`` tells every service to clear its part. One already gone is fine."""
    try:
        await services_of(n).call("DELETE", f"/platform/v1/envs/{name}", env=name, service="kessi", params={"confirm": name})
    except ServiceError as exc:
        if exc.status not in (401, 403, 404):
            logger.error("environment %s could not be removed: %s", name, exc)
            raise
