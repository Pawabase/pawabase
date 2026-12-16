"""Running the builder: a conversation is kept in the database and carried on in the background, so Studio can poll it from any
process and a closed tab loses nothing.

A run starts when the person sends a message, or decides on changes waiting for a yes, and stops when the model answers, asks for
approval (Ask mode), or fails. Each step it takes is written to the session as it happens.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic_ai import DeferredToolRequests, DeferredToolResults, capture_run_messages
from pydantic_ai.exceptions import ModelAPIError, UnexpectedModelBehavior, UsageLimitExceeded
from pydantic_ai.messages import (
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ModelMessagesTypeAdapter,
    ModelRequest,
    UserPromptPart,
    repair_messages,
)
from pydantic_ai.tools import ToolDenied
from pydantic_ai.usage import UsageLimits

from pawabase_server.ai import providers
from pawabase_server.ai.providers import ProviderError
from pawabase_server.builder import agent as builder
from pawabase_server.builder import apps as builder_apps
from pawabase_server.builder import operate
from pawabase_server.db.models import BuilderSession
from pawabase_server.projects import quotas

logger = logging.getLogger("pawabase.builder")

MODES = ("ask", "auto", "plan")
#: A run that has said nothing for this long died with its process.
STALE = timedelta(minutes=5)
LIMITS = UsageLimits(request_limit=30, tool_calls_limit=60)
MAX_SECONDS = 600
#: Waits for Groq's per-minute limit before giving up, and the longest one.
BUSY_RETRIES = 8
LONGEST_WAIT = 60.0
WORDS = {
    "look": "Looking at the environment",
    "read": "Reading",
    "guide": "Checking how to write",
    "logs": "Reading the logs",
    "errors": "Checking errors",
    "issues": "Looking at issues",
    "requests": "Looking at requests",
    "trace": "Opening request",
    "rows": "Reading rows of",
    "query": "Querying the database",
    "flow_runs": "Checking flow runs",
    "events": "Checking events",
    "jobs": "Checking background jobs",
    "write_rows": "Writing to",
    "run_flow": "Running flow",
    "publish_event": "Publishing event",
    "schedule_task": "Scheduling the task",
    "tasks": "Checking its tasks",
    "change_task": "Changing the task",
}

#: Runs going on in this process, held so they aren't collected before they finish.
_running: set[asyncio.Task] = set()


class BuilderError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def now() -> str:
    return datetime.now(UTC).isoformat()


def _load(raw: Any) -> list:
    return ModelMessagesTypeAdapter.validate_python(raw or [])


def _dump(messages: list) -> list:
    return ModelMessagesTypeAdapter.dump_python(messages, mode="json")


async def _say(session: BuilderSession, event: dict[str, Any]) -> None:
    session.events = [*(session.events or []), {"at": now(), **event}]
    await session.save(update_fields=["events", "updated_at"])


def view(session: BuilderSession) -> dict[str, Any]:
    status = session.status
    if (
        status == "running"
        and session.updated_at
        and datetime.now(UTC) - session.updated_at > STALE
    ):
        status = "failed"
    return {
        "id": session.id,
        "env": session.env,
        "title": session.title,
        "mode": session.mode,
        "status": status,
        "events": session.events or [],
        "changes": session.changes or [],
        "pending": session.pending or [],
        "error": session.error
        or (
            "The builder stopped answering. Send your message again."
            if status != session.status
            else ""
        ),
        "input_tokens": session.input_tokens,
        "output_tokens": session.output_tokens,
        "created_at": session.created_at.isoformat() if session.created_at else None,
        "updated_at": session.updated_at.isoformat() if session.updated_at else None,
    }


async def _claim(session: BuilderSession, *, waiting: bool = False) -> None:
    """Only one run per conversation at a time: a run that died counts as finished."""
    allowed = ["waiting"] if waiting else ["idle", "failed"]
    if (
        not waiting
        and session.status == "running"
        and datetime.now(UTC) - session.updated_at > STALE
    ):
        allowed.append("running")
    claimed = await BuilderSession.filter(id=session.id, status__in=allowed).update(
        status="running", error=""
    )
    if not claimed:
        raise BuilderError(
            409,
            "The builder is still working on the last message."
            if not waiting
            else "Nothing is waiting for a decision.",
        )
    session.status, session.error = "running", ""


def _spawn(work: Any) -> None:
    task = asyncio.get_running_loop().create_task(work)
    _running.add(task)
    task.add_done_callback(_running.discard)


async def send(
    platform: Any, session: BuilderSession, text: str, mode: str, *, background: bool = True
) -> BuilderSession:
    """The person's next message, and a run to answer it."""
    if not builder.available(platform):
        raise BuilderError(503, builder.unavailable_reason(platform))
    if mode not in MODES:
        raise BuilderError(422, f"mode is one of {', '.join(MODES)}")
    if session.status == "waiting":
        # A message instead of a decision: the waiting changes are declined, and what the person said is the reason.
        await _say(session, {"type": "user", "text": text, "mode": mode})
        return await decide(
            platform,
            session,
            {},
            note=f"The person didn't make these changes and said instead: {text}",
            mode=mode,
            background=background,
        )
    await _claim(session)
    session.mode = mode
    if not session.title:
        session.title = text.strip().splitlines()[0][:120]
    await session.save(update_fields=["mode", "title", "updated_at"])
    await _say(session, {"type": "user", "text": text, "mode": mode})
    work = _run(platform, session.id, prompt=text)
    if background:
        _spawn(work)
        return session
    await work
    return await BuilderSession.get(id=session.id)


async def decide(
    platform: Any,
    session: BuilderSession,
    decisions: dict[str, bool],
    *,
    note: str = "",
    mode: str | None = None,
    background: bool = True,
) -> BuilderSession:
    """Approve or decline the batches waiting for a yes, and carry on. A batch not named is declined."""
    await _claim(session, waiting=True)
    approvals: dict[str, Any] = {}
    for batch in session.pending or []:
        yes = bool(decisions.get(batch["id"]))
        approvals[batch["id"]] = (
            True
            if yes
            else ToolDenied(
                note or "The person declined these changes. Ask what they want instead."
            )
        )
        await _say(
            session,
            {
                "type": "decision",
                "batch": batch["id"],
                "summary": batch.get("summary", ""),
                "approved": yes,
            },
        )
    session.pending = []
    if mode in MODES:
        session.mode = mode
    await session.save(update_fields=["pending", "mode", "updated_at"])
    work = _run(platform, session.id, results=DeferredToolResults(approvals=approvals))
    if background:
        _spawn(work)
        return session
    await work
    return await BuilderSession.get(id=session.id)


async def undo(platform: Any, session: BuilderSession, change_id: str) -> dict[str, Any]:
    """Put one change back. It is the person's own call, so it runs at once and is noted in the conversation."""
    if session.status == "running":
        raise BuilderError(409, "Wait for the builder to finish before undoing a change.")
    made = next((c for c in session.changes or [] if c["id"] == change_id), None)
    if made is None:
        raise BuilderError(404, "no such change")
    if not made.get("ok") or made.get("undone"):
        raise BuilderError(
            409, "That change can't be undone: it didn't happen, or it was undone already."
        )
    result = await builder.undo(builder.client(platform), session.env, made)
    if result["ok"]:
        made["undone"] = now()
        session.changes = [made if c["id"] == change_id else c for c in session.changes]
        await session.save(update_fields=["changes", "updated_at"])
        await _say(
            session,
            {"type": "undone", "change": change_id, "kind": made["kind"], "name": made["name"]},
        )
        # The model should know, or it will build on something that is gone.
        history = _load(session.messages)
        if history:
            history.append(
                ModelRequest(
                    parts=[
                        UserPromptPart(
                            content=f"(I undid your {made['action']} of {made['kind']} {made['name']}.)"
                        )
                    ]
                )
            )
            session.messages = _dump(history)
            await session.save(update_fields=["messages"])
    return result


async def _run(
    platform: Any,
    session_id: str,
    *,
    prompt: str | None = None,
    results: DeferredToolResults | None = None,
) -> None:
    session = await BuilderSession.get(id=session_id)
    made: list[dict[str, Any]] = []
    deps = builder.Deps(
        client=builder.client(platform), env=session.env, made=made, mode=session.mode
    )

    async def handler(_ctx: Any, events: Any) -> None:
        async for event in events:
            if isinstance(event, FunctionToolCallEvent) and event.part.tool_name in WORDS:
                args = event.part.args_as_dict() or {}
                detail = (
                    ", ".join(args["topics"])
                    if isinstance(args.get("topics"), list)
                    else " ".join(
                        str(args[k])
                        for k in ("kind", "name", "table", "flow", "request_id")
                        if args.get(k)
                    )
                )
                await _say(
                    session,
                    {"type": "step", "text": f"{WORDS[event.part.tool_name]} {detail}".strip()},
                )
            elif isinstance(event, FunctionToolCallEvent) and event.part.tool_name not in builder.OWN_TOOLS:
                # One of the project's apps (notion_search, jira_create_issue…): say which, in plain words.
                await _say(session, {"type": "step", "text": f"Using {event.part.tool_name.replace('_', ' ')}"})
            elif isinstance(event, FunctionToolResultEvent) and made:
                await _keep(session, made)

    agent = builder.build(platform, session.mode)
    # The project's app connections, for this run (an app that can't be reached is left out and named).
    try:
        apps = await builder_apps.gather(platform, session.env, session.mode)
    except Exception as error:  # noqa: BLE001 - Pawa still works on the project without its apps
        logger.warning("builder run %s: apps not gathered: %s", session_id, error)
        apps = builder_apps.Apps()
    history = _load(session.messages)
    if prompt is not None and history:
        # A run that failed mid-way can leave tool calls without answers; close them so a new message is accepted.
        history = repair_messages(history)
    outcome: str | None = None
    result = None
    start = len(history)
    progress: list = history
    misses = (
        0  # waits in a row that got nothing done: a long build waits many times and that's fine
    )
    while True:
        with capture_run_messages() as captured:
            try:
                result = await asyncio.wait_for(
                    agent.run(
                        prompt,
                        message_history=history or None,
                        deferred_tool_results=results,
                        deps=deps,
                        usage_limits=LIMITS,
                        event_stream_handler=handler,
                        toolsets=apps.toolsets or None,
                        instructions=apps.note() or None,
                    ),
                    MAX_SECONDS,
                )
                outcome = None
            except UsageLimitExceeded:
                outcome = "It took too many steps and stopped. Say what to do next, or ask for a smaller part."
            except TimeoutError:
                outcome = "It ran out of time and stopped. Ask it to carry on."
            except (ProviderError, ModelAPIError, ExceptionGroup, UnexpectedModelBehavior) as error:
                logger.warning("builder run %s: %s: %s", session_id, type(error).__name__, error)
                refused = providers.refusal(error)
                kept = [
                    m for m in captured if getattr(m, "parts", None)
                ]  # a refused request leaves an empty answer behind
                if len(kept) > len(progress):
                    progress, misses = kept, 0
                if refused.status == 429 and misses < BUSY_RETRIES:
                    misses += 1
                    # The free plan's tokens for the minute are spent: wait as long as Groq says, then carry on from here.
                    wait = retry_after(error)
                    await _keep(session, made)
                    await _say(
                        session,
                        {"type": "step", "text": f"Waiting {round(wait)}s for the AI's free limit"},
                    )
                    await asyncio.sleep(wait)
                    if kept:
                        history, prompt, results = kept, None, None
                    continue
                outcome = (
                    "The builder's AI is busy (it runs on a free plan with a limit each minute). Wait a minute and send again."
                    if refused.status == 429
                    else f"The builder's AI failed: {refused.message}"
                )
            except Exception:  # never leave a conversation stuck at "running"
                logger.exception("builder run %s failed", session_id)
                outcome = "Something went wrong in the builder. Try again."
        if result is None:
            kept = [m for m in captured if getattr(m, "parts", None)]
            if len(kept) > len(progress):
                progress = kept
        break
    session = await BuilderSession.get(id=session_id)
    await _keep(session, made)
    if result is None:
        session.status, session.error, session.pending = "failed", outcome or "", []
        fields = ["status", "error", "pending", "updated_at"]
        if session.charged:
            # A run that failed doesn't count against the project's messages: give this one back.
            await _give_back(platform, session)
            fields.append("charged")
        if len(progress) > start:
            # Keep what the run got through, so "carry on" picks up from there instead of starting over.
            session.messages = _dump(repair_messages(progress))
            fields.append("messages")
        await session.save(update_fields=fields)
        await _say(session, {"type": "error", "text": session.error})
        return
    usage = result.usage
    session.messages = _dump(result.all_messages())
    session.input_tokens += usage.input_tokens or 0
    session.output_tokens += usage.output_tokens or 0
    if isinstance(result.output, DeferredToolRequests):
        session.pending = [
            {
                "id": call.tool_call_id,
                # A change to definitions lists what it adds; an action on data says in one line what it will do.
                "summary": (call.args_as_dict() or {}).get("summary", "")
                if call.tool_name == "change"
                else operate.describe(call.tool_name, call.args_as_dict() or {}),
                "changes": [
                    {**item, "lines": _proposal_lines(item)}
                    for item in (call.args_as_dict() or {}).get("changes") or []
                ]
                if call.tool_name == "change"
                else [],
                **(
                    {}
                    if call.tool_name == "change"
                    else {"action": {"tool": call.tool_name, "args": call.args_as_dict() or {}}}
                ),
            }
            for call in result.output.approvals
        ]
        session.status = "waiting"
        await session.save()
        await _say(session, {"type": "proposal", "batches": [p["id"] for p in session.pending]})
        return
    session.status = "idle"
    session.charged = None  # answered: the message is spent for good
    await session.save()
    await _say(session, {"type": "assistant", "text": str(result.output)})


async def _give_back(platform: Any, session: BuilderSession) -> None:
    """Return the message this conversation was charged for, and mark it settled. Never fails the run over it."""
    try:
        await quotas.return_builder_message(await platform.state(session.env), session.charged)
    except Exception:  # noqa: BLE001 - the refund is a courtesy; the run's own failure is what the person sees
        logger.warning("could not give back the builder message of %s", session.id, exc_info=True)
    session.charged = None


async def _keep(session: BuilderSession, made: list[dict[str, Any]]) -> None:
    """Store the changes made so far (each once), and tell the conversation about them."""
    known = {c["id"] for c in session.changes or []}
    fresh = [c for c in made if c["id"] not in known]
    if not fresh:
        return
    session.changes = [*(session.changes or []), *fresh]
    await session.save(update_fields=["changes", "updated_at"])
    for c in fresh:
        await _say(
            session,
            {
                "type": "change",
                "change": c["id"],
                "kind": c["kind"],
                "action": c["action"],
                "name": c["name"],
                "ok": c["ok"],
                "lines": c.get("lines") or [],
            },
        )


def _proposal_lines(item: dict[str, Any]) -> list[str]:
    """A proposed change in a few lines, before it is made (made changes are described by comparing before and after)."""
    definition = item.get("definition") or {}
    if item.get("action") == "delete":
        return ["remove"]
    if item.get("kind") == "resources" and definition.get("fields"):
        return [
            f"{'+' if item['action'] == 'create' else '~'} {builder._field_line(f)}"
            for f in definition["fields"]
            if isinstance(f, dict)
        ]
    if item.get("kind") == "flows":
        nodes = ((definition.get("definition") or {}).get("nodes")) or []
        if nodes:
            return [
                " → ".join(
                    str((n.get("data") or {}).get("block")) for n in nodes if isinstance(n, dict)
                )
            ]
    if item.get("kind") == "routes" and definition.get("path"):
        return [
            f"{definition.get('method', 'POST')} {definition['path']} runs {definition.get('handler', '')}"
        ]
    keys = sorted(k for k in definition if k != "name")
    return [f"settings: {', '.join(keys)}"] if keys else []


def retry_after(error: BaseException) -> float:
    """How long Groq asks to wait ("Please try again in 7.4s", "in 1m2s", "in 450ms"), within reason."""
    text = str(error)
    if isinstance(error, ExceptionGroup):
        text += " ".join(str(getattr(e, "body", "")) + str(e) for e in error.exceptions)
    text += str(getattr(error, "body", ""))
    found = re.search(r"try again in (?:(\d+)m)?([\d.]+)(ms|s)", text)
    if not found:
        return 20.0
    seconds = float(found.group(2)) / (1000 if found.group(3) == "ms" else 1) + 60 * int(
        found.group(1) or 0
    )
    return min(LONGEST_WAIT, seconds + 1)
