"""Inbound webhook calls: a record of each one, and handing a verified one to its event or flow.

Every call to ``/hooks/v1/{env}/{slug}`` for a hook that exists is kept (accepted, rejected or failed), so Studio can show what a
provider sent, why a call was refused, and send an accepted one through again. The signature is never kept, only whether one came;
sign-in headers are dropped. Each hook keeps its newest :data:`KEEP_PER_HOOK` calls.
"""

from __future__ import annotations

import json
import logging
import random
from typing import Any

from pawabase_server.db.models import InboundCall, InboundHook
from pawabase_server.projects import quotas

logger = logging.getLogger("pawabase.inbound")

#: The most of a body that is kept. A longer call is still handled; its record says it was cut and it cannot be replayed.
BODY_KEPT = 256 * 1024
#: How many calls each hook keeps.
KEEP_PER_HOOK = 500
#: Headers that are never written down.
HIDDEN = {"authorization", "proxy-authorization", "cookie", "x-api-key", "apikey"}


def kept_headers(headers: dict[str, str], signature_header: str | None) -> dict[str, str]:
    """The headers worth reading later: no credentials, and the signature replaced by whether it came."""
    signature = (signature_header or "").lower()
    out: dict[str, str] = {}
    for name, value in headers.items():
        key = name.lower()
        if key in HIDDEN:
            continue
        out[key] = "(present)" if signature and key == signature else str(value)[:500]
    if signature and signature not in out:
        out[signature] = "(missing)"
    return out


def envelope(slug: str, headers: dict[str, str], body: bytes, signature_header: str | None) -> dict[str, Any]:
    """What the event or flow receives: the hook, the caller's descriptive headers, and the body (JSON when it is JSON)."""
    try:
        payload: Any = json.loads(body) if body else None
    except ValueError:
        payload = {"raw": body.decode("utf-8", "replace")}
    passed = {
        k: v
        for k, v in headers.items()
        if k.lower().startswith(("x-", "user-agent", "content-type")) and k.lower() != (signature_header or "").lower()
    }
    return {"hook": slug, "headers": passed, "body": payload}


async def start(platform: Any, state: Any, env: str, hook: InboundHook, given: dict[str, Any]) -> dict[str, Any]:
    """Run the hook's flow, or emit its event, with *given*. Returns ``{"job_id"}`` or ``{"event_id"}``."""
    if hook.target_type == "flow":
        from pawabase_server.automation.jobs.flows import RunFlowJob

        await quotas.check_count(state, "max_queued_jobs")
        job_id = await platform.dispatch(
            RunFlowJob,
            env=env,
            target=hook.target,
            source="webhook",
            flow=hook.target,
            input=given,
            trigger="webhook",
            auth={"authenticated": False, "kind": "webhook"},
        )
        return {"job_id": job_id}
    event_id = await platform.emit(state, hook.target, given, actor=f"hook:{given.get('hook')}")
    return {"event_id": event_id}


async def record(
    env: str,
    hook: InboundHook,
    *,
    status: str,
    http_status: int,
    headers: dict[str, str],
    body: bytes,
    error: str | None = None,
    result: dict[str, Any] | None = None,
    ip: str | None = None,
    replay_of: str | None = None,
) -> str | None:
    """Keep one call. Never raises: a call is answered whether or not it could be written down."""
    try:
        row = await InboundCall.create(
            env=env,
            hook=hook.slug,
            status=status,
            http_status=http_status,
            error=(error or None) and str(error)[:2000],
            headers=kept_headers(headers, hook.signature_header if hook.verification != "none" else None),
            body=body[:BODY_KEPT].decode("utf-8", "replace") if body else None,
            body_bytes=len(body or b""),
            truncated=len(body or b"") > BODY_KEPT,
            target_type=hook.target_type,
            target=hook.target,
            result=result,
            ip=ip,
            replay_of=replay_of,
        )
        if random.random() < 0.05:  # noqa: S311 - when to tidy up, not a secret
            await prune(env, hook.slug)
        return row.id
    except Exception as error:  # noqa: BLE001 - the record is for looking back; the caller still gets its answer
        logger.warning("could not keep a call to %s/%s: %s", env, hook.slug, error)
        return None


async def prune(env: str, slug: str) -> int:
    """Drop all but the newest :data:`KEEP_PER_HOOK` calls of one hook. ULIDs sort by time, so the cut is one id."""
    cut = await InboundCall.filter(env=env, hook=slug).order_by("-id").offset(KEEP_PER_HOOK).limit(1).values_list("id", flat=True)
    if not cut:
        return 0
    return await InboundCall.filter(env=env, hook=slug, id__lte=cut[0]).delete()
