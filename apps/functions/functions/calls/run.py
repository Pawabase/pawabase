"""Running a function once, whoever or whatever asked for it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from gatekit import Principal

from functions.calls.running import Call
from functions.runtime.protocol import Answer
from functions.store.database import Row

if TYPE_CHECKING:
    from functions.container import Functions


def user_of(principal: Principal | None) -> dict[str, Any] | None:
    """Who is calling, as the code sees them."""
    if principal is None:
        return None
    return {
        "id": principal.identity,
        "email": principal.email,
        "roles": principal.roles,
        "permissions": principal.permissions,
        "org": principal.org_id or principal.org,
        "orgRole": principal.claims.get("org_role"),
        "orgPermissions": principal.org_permissions,
    }


async def run(
    f: Functions,
    function: Row,
    *,
    method: str,
    headers: dict[str, str],
    body: bytes,
    path: str = "",
    query: str = "",
    code: str | None = None,
    principal: Principal | None = None,
    trigger: dict[str, Any] | None = None,
    event: dict[str, Any] | None = None,
    depth: int = 0,
    patient: bool = False,
) -> Answer:
    """Run *function*, or *code* in its place. *patient* waits for a free place as long as it takes."""
    settings, name = f.settings, function["name"]
    authorization = headers.get("authorization", "") if principal else ""
    call = Call(name, principal, authorization, admin=function["admin"], sql=function["sql"], depth=depth)
    head = {
        "code": code or function["code"],
        "env": {
            "PAWABASE_URL": settings.project_url,
            "PAWABASE_KEY": settings.publishable_key,
            "PAWABASE_PROJECT": settings.project_ref,
            **await f.values.all(),
        },
        "user": user_of(principal),
        "method": method,
        "url": f"{settings.address}/functions/v1/{name}{path}{f'?{query}' if query else ''}",
        "path": path or "/",
        "headers": headers,
        "event": event,
        "trigger": trigger or {"kind": "call"},
        "bridge": {"url": f"http://127.0.0.1:{settings.port}/bridge", "word": call.word},
    }
    f.calls.running[call.word] = call
    try:
        return await f.runtime.run(head, body, patient=patient)
    finally:
        del f.calls.running[call.word]
