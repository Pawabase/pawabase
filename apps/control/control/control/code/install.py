"""Building a whole app written in ``.pwa`` into this project, while it is still empty."""

from __future__ import annotations

from typing import Any

from sillo.exceptions import HTTPException

from control.container import Control
from control.control.code import project
from control.control.definitions.client import PlatformApi, rows_of

#: Definitions that mean the project already holds an app.
APP_KINDS = ("resources", "policies", "flows", "routes", "buckets", "mail-templates", "schemas")


def refused(exc: project.DeployError) -> HTTPException:
    return HTTPException(status_code=422, detail={"message": exc.message, "code": exc.code, **(exc.details or {})})


def readable(files: dict[str, str], variables: dict[str, str]) -> dict[str, Any]:
    """What the files declare, or a 422 with their problems."""
    report = project.check(files, variables)
    if not report["ok"]:
        raise HTTPException(status_code=422, detail={"message": "the files have problems", "code": "invalid_code", "errors": report["errors"]})
    return report


async def has_definitions(n: Control) -> bool:
    api = PlatformApi(n)
    for path in APP_KINDS:
        if not api.has(path):
            continue
        if rows_of(await api.call("GET", path)):
            return True
    return False


async def into_empty(n: Control, files: dict[str, str], variables: dict[str, str], *, actor: str) -> dict[str, Any]:
    """Deploy the app here. Refused when the project already has one; the files are checked first, so a bad app changes nothing."""
    if await has_definitions(n):
        raise HTTPException(status_code=409, detail="this project already has an app in it; install into an empty project")
    try:
        return await project.deploy(n, files, variables=variables, actor=actor, note="install")
    except project.DeployError as exc:
        raise refused(exc) from exc
