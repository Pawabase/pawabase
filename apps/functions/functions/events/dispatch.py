"""From an event to the functions and webhooks that wait for it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from functions.events.names import IGNORED, matches

if TYPE_CHECKING:
    from functions.container import Functions

#: How often functions may set each other off in a row.
MAX_DEPTH = 5


def is_ignored(event: dict[str, Any]) -> bool:
    """Not for functions: counters, and changes to a table whose events are off, which are only sent for realtime."""
    data = event.get("data")
    return event.get("type") in IGNORED or (isinstance(data, dict) and bool(data.get("resource")) and data.get("events") is False)


async def dispatch(f: Functions, event: dict[str, Any]) -> None:
    """Write *event* down and queue what it starts."""
    if is_ignored(event):
        return
    name = str(event.get("type") or "")
    depth, function = f.calls.behind(event)
    event = {**event, "actor": event.get("actor") or (f"function:{function}" if function else None)}
    shared = {
        "started_by": name,
        "event_id": event["id"],
        "event_type": name,
        "body": {key: event.get(key) for key in ("id", "type", "time", "actor", "subject", "data")},
        "depth": depth,
    }
    triggers = [trigger for trigger in await f.triggers.listening() if matches(name, trigger["event"])]
    webhooks = [webhook for webhook in await f.outgoing.listening() if any(matches(name, wanted) for wanted in webhook["events"])]
    note = None
    if triggers and depth > MAX_DEPTH:
        note, triggers = f"Stopped: functions set each other off {MAX_DEPTH} times in a row.", []
    work = [{"kind": "function", "target": trigger["function"], "trigger_id": trigger["id"], **shared} for trigger in triggers]
    work += [{"kind": "webhook", "target": webhook["name"], **shared} for webhook in webhooks]
    if await f.events.take(event, work, note) and work:
        f.worker.wake()
