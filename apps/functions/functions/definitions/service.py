"""Making, changing and trying functions, with the reasons why not."""

from __future__ import annotations

from typing import Any

from gatekit.errors import PawabaseError

from functions.calls.run import run
from functions.common.errors import no_function, not_found, refuse
from functions.container import Functions
from functions.definitions.models import Change, NewFunction, Try
from functions.deploy.build import BuildFailed, Built, build
from functions.runtime.protocol import Answer
from functions.store.database import Row

#: Names that are this service's own addresses.
TAKEN = {"manage"}


async def find(f: Functions, name: str) -> Row:
    function = await f.definitions.get(name)
    if function is None:
        raise no_function(name)
    return function


async def find_version(f: Functions, name: str, version: int) -> Row:
    await find(f, name)
    old = await f.definitions.version(name, version)
    if old is None:
        raise not_found(f"Version {version} of {name} is not kept.")
    return old


async def build_source(f: Functions, source: str, before: Row | None = None, chosen: dict[str, str] | None = None) -> Built:
    """Build *source* with the package versions the function had *before*, except those *chosen* now."""
    pins, lock = (before["packages"], before["lock"]) if before else ({}, {})
    try:
        return await build(source, f.settings, f.packages, pins={**pins, **(chosen or {})}, lock=lock)
    except BuildFailed as exc:
        raise PawabaseError(str(exc), status=422, code="build_failed", details=exc.problems) from exc


async def create(f: Functions, asked: NewFunction) -> Row:
    built = await build_source(f, asked.source)
    if asked.name in TAKEN or not await f.definitions.create(asked.name, asked.source, built, asked.access):
        raise refuse(f"The name {asked.name} is taken.", "taken", 409)
    return await find(f, asked.name)


async def change(f: Functions, name: str, asked: Change) -> Row:
    """Deploys when there is new code or other package versions."""
    before = await find(f, name)
    if asked.source is not None or asked.packages:
        source = before["source"] if asked.source is None else asked.source
        await f.definitions.deploy(name, source, await build_source(f, source, before, asked.packages))
    await f.definitions.allow(name, asked.model_dump(include={"access", "roles", "admin", "sql"}, exclude_none=True))
    return await find(f, name)


async def restore(f: Functions, name: str, version: int) -> Row:
    """Deploy an earlier version again, as the next one. It is not built again, so it is the very same code."""
    old = await find_version(f, name, version)
    await f.definitions.deploy(name, old["source"], Built(old["code"], old["packages"], old["lock"]), back_to=version)
    return await find(f, name)


async def delete(f: Functions, name: str) -> None:
    await find(f, name)
    await f.definitions.delete(name)
    f.triggers.forget()


async def attempt(f: Functions, name: str, asked: Try) -> Answer:
    """Run it once, or the code that was sent in its place."""
    function = await find(f, name)
    code = function["code"] if asked.source is None else (await build_source(f, asked.source, function)).code
    path, _, query = asked.path.lstrip("/").partition("?")
    headers = {key.lower(): value for key, value in asked.headers.items()}
    if asked.body:
        headers.setdefault("content-type", "application/json")
    request: dict[str, Any] = {
        "method": asked.method,
        "headers": headers,
        "body": b"" if asked.method == "GET" else asked.body.encode(),
        "path": f"/{path}" if path else "",
        "query": query,
    }
    return await run(f, function, code=code, **request)
