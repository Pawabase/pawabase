"""Several of Studio's reads in one request.

A Studio page asks for five to fifteen things as it opens. From a browser on another origin each is a request to the project's gateway and,
with its headers, a CORS preflight for each address. ``POST /studio/api/batch`` takes the list instead and answers each read on a line of its
own as soon as it is known, so a slow one holds up nothing.

It reads only. Each address passes the same allow-list a request of its own would (:mod:`.scope`), and the logs are read with the person's own token.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

from sillo import HttpContext, SilloApp
from sillo.responses import JSONResponse, stream

from control.control.services import ServiceError, decoded
from control.control.studio.bridge import BRIDGE
from control.control.studio.core import Core
from control.control.studio.gate import SESSION, token_of
from control.control.studio.scope import narrow_runtime, permitted
from control.control.studio.support import json_body

MAX_CALLS = 40
AT_ONCE = 8
LOGS = "/logs/v1/"
STUDIO = "/studio/api/"


def error_body(exc: ServiceError) -> Any:
    return exc.body if isinstance(exc.body, dict) else {"detail": exc.body}


async def read(core: Core, address: str, *, token: str, project: str | None, person: str | None) -> tuple[int, Any]:
    """One ``GET``, as the bridge (or the log service) would answer it."""
    parts = urlsplit(address)
    path, params = unquote(parts.path), dict(parse_qsl(parts.query, keep_blank_values=True)) or None
    if ".." in path.split("/"):
        return 400, {"detail": "bad path"}
    if path.startswith(LOGS):
        reply = await core.services.send("GET", path.removeprefix("/logs"), service="logs", params=params, headers={"apikey": token, "authorization": f"Bearer {token}"})
        return reply.status_code, decoded(reply)
    target, _, rest = path.removeprefix(STUDIO).partition("/")
    if not path.startswith(STUDIO) or target not in BRIDGE or not permitted(path, "GET"):
        return 403, {"error": "outside_project", "message": "This part of Studio is not available for your project."}
    actor = {"on_behalf_of": person} if target == "platform" and person else {}
    result = await core.request("GET", BRIDGE[target] + rest.lstrip("/"), params=params, **actor)
    if project and target == "platform" and rest == "runtime":
        result = narrow_runtime(result, project)
    return 200, result


def register(app: SilloApp, core: Core, opened: Callable[[str], Awaitable[dict[str, Any]]]) -> None:
    """*opened* is what ``/studio/session`` answers for a project."""

    @app.post("/studio/api/batch", exclude_from_schema=True)
    async def batch(ctx: HttpContext):
        """``{"calls": ["/studio/api/platform/…", "/logs/v1/…"]}`` → a line for each, ``{"id": 0, "status": 200, "body": …}``, in the order they finish."""
        calls = (await json_body(ctx)).get("calls")
        if not isinstance(calls, list) or not calls or len(calls) > MAX_CALLS or not all(isinstance(c, str) for c in calls):
            return JSONResponse({"detail": f"send calls: a list of 1 to {MAX_CALLS} addresses"}, status_code=400)
        who = {"token": token_of(ctx.scope), "project": ctx.scope.get("studio_project"), "person": ctx.scope.get("studio_person")}
        turns = asyncio.Semaphore(AT_ONCE)

        async def one(number: int, address: str) -> bytes:
            async with turns:
                try:
                    status, body = (200, await opened(who["project"])) if address == SESSION else await read(core, address, **who)
                except ServiceError as exc:
                    status, body = exc.status, error_body(exc)
                except Exception:  # noqa: BLE001 - one read's trouble is that read's answer, not the others'
                    status, body = 502, {"detail": "that could not be read"}
            return json.dumps({"id": number, "status": status, "body": body}, separators=(",", ":")).encode() + b"\n"

        async def answers():
            tasks = [asyncio.create_task(one(i, address)) for i, address in enumerate(calls)]
            try:
                for done in asyncio.as_completed(tasks):
                    yield await done
            finally:  # the person left the page
                for task in tasks:
                    task.cancel()

        return stream(answers(), content_type="application/x-ndjson", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
