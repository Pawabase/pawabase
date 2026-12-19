"""Which subscriber may see which record change: the resource's own read policy, applied to every change and every subscriber."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pingr.records.presentation import public_record

PREFIX = "resource:"


async def visible_message(
    platform: Any,
    env: str,
    channel: str,
    message: Mapping[str, Any],
    auth: Mapping[str, Any],
    credential: Mapping[str, Any],
    rows: dict[Any, Any],
) -> dict[str, Any] | None:
    """The message as *auth* may see it, or ``None``: the read policy must pass on both the changed row and the row as it is now.

    *rows* caches the current row across the subscribers of one message, so a change costs one read, not one per subscriber.
    """
    state = await platform.state(env)
    name = channel.removeprefix(PREFIX)
    resource = state.resources.get(name)
    payload = message.get("payload")
    if resource is None or not resource.realtime or not isinstance(payload, dict):
        return None
    record = payload.get("record")
    if payload.get("resource") != name or not isinstance(record, dict):
        return None
    read = resource.readable
    if not read and not credential.get("is_service"):
        return None
    policy = (read or {}).get("policy") or "authenticated"
    context = {"auth": dict(auth), "credential": dict(credential), "env": env, "settings": state.settings, "record": record, "input": None}
    if not await state.engine.check(policy, context):
        return None
    # History cannot resurrect access revoked by a later ownership change.
    if payload.get("change") != "deleted":
        key = record.get(resource.primary_key)
        if key not in rows:
            rows[key] = await platform.row(env, resource, key)
        current = rows[key]
        if current is None or not await state.engine.check(policy, {**context, "record": current}):
            return None
    return {**message, "payload": {**payload, "record": public_record(state, resource, record)}}
