"""What happens after a Resource record changes.

Every write, from the REST API, a flow, a function or a transaction, goes
through :func:`after_write`: cached reads are invalidated by tag, a
``<resource>.<change>`` event goes onto the instance's stream, saying whether the
Resource publishes ``events`` (flows, webhooks: nesto and hustl) and ``realtime``
(the ``resource:<name>`` channel: pingr).
"""

from __future__ import annotations

import logging
from typing import Any

from redis.exceptions import RedisError

from tablo.capture import cdc
from tablo.container import Tablo
from tablo.definitions.state import EnvironmentState
from tablo.rest.presentation import public_record

logger = logging.getLogger("pawabase.resources")


def resource_tag(name: str) -> str:
    return f"resource:{name}"


async def after_write(
    platform: Tablo,
    state: EnvironmentState,
    resource: str,
    change: str,
    record: dict[str, Any],
    *,
    actor: str | None = None,
) -> None:
    """What follows a write the API made: invalidate cached reads, then announce it (events and realtime).

    A resource with ``capture`` on lets the database announce its changes instead (the triggers see this write too, and every
    other one), so the announcement is not made twice: the capture poller is nudged to deliver it at once.
    """
    definition = state.resources.get(resource)
    await platform.cache_invalidate(state, [resource_tag(resource)])
    if definition is None:
        return
    if definition.capture and await _captured(state):
        capture = getattr(platform, "capture", None)
        if capture is not None:
            capture.kick()
        return
    await announce(
        platform,
        state,
        resource,
        change,
        record,
        actor=actor,
        invalidate=False,
    )


async def _captured(state: EnvironmentState) -> bool:
    """Whether this environment's database can capture changes (so a resource's ``capture`` flag is in force)."""
    return cdc.supported((await state.source()).dialect)


async def announce(
    platform: Tablo,
    state: EnvironmentState,
    resource: str,
    change: str,
    record: dict[str, Any],
    *,
    actor: str | None = None,
    extra: dict[str, Any] | None = None,
    invalidate: bool = True,
) -> None:
    """Tell the platform a record changed: one ``<resource>.<change>`` event with what it is for.

    *extra* rides along (a captured change says which columns changed and that it came from the
    database). Cached reads are invalidated first unless the caller already did.
    """
    definition = state.resources.get(resource)
    if invalidate:
        await platform.cache_invalidate(state, [resource_tag(resource)])
    if definition is None:
        return
    if not (definition.events or definition.realtime):
        return
    try:
        await platform.events.emit(
            state.env_name,
            f"{resource}.{change}",
            {
                "resource": resource,
                "change": change,
                "record": public_record(state, definition, record),
                "events": bool(definition.events),
                "realtime": bool(definition.realtime),
                **(extra or {}),
            },
            actor=actor,
            subject=str(record.get(state.specs[resource].primary_key, "")),
        )
    except RedisError as exc:  # the write already happened; losing its announcement must not fail it
        logger.warning("could not announce %s.%s: %s", resource, change, exc)
