"""The builder's agent, on pydantic_ai: its model, its tools, and how a change is made, described and undone.

Every change goes through the management API (``/platform/v1``) in-process, as Studio's own calls do, so the server validates it,
the audit log records it under ``builder``, and a refusal comes back as the same message a person would see. Nothing here
writes to the database directly.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator
from pydantic_ai import Agent, DeferredToolRequests, ModelRetry, RunContext, Tool
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.settings import ModelSettings

from pawabase_server.ai import providers
from pawabase_server.builder import guide, operate
from pawabase_server.core.clients import ServiceClient, ServiceError
from pawabase_server.core.ids import new_ulid

Kind = Literal[
    "resources",
    "policies",
    "flows",
    "routes",
    "buckets",
    "mail-templates",
    "schedules",
    "subscriptions",
    "webhooks",
    "schemas",
]
#: How much of an old tool result stays in the history the model is sent again (the free tier counts every token, every turn).
KEEP_RECENT = 6
TRIMMED = 300
#: Tokens of history to send at most: Groq's free tier refuses a request over about 7,000 input tokens, instructions and tools included.
BUDGET = 4500


class Change(BaseModel):
    """One definition to create, update or delete."""

    kind: Kind
    action: Literal["create", "update", "delete"]
    name: str = Field(description="The definition's name (a route's name, an inbound hook's slug).")
    definition: dict[str, Any] | None = Field(
        default=None,
        description="For create: the whole definition. For update: only the keys that change (lists such as fields are replaced whole).",
    )

    @model_validator(mode="before")
    @classmethod
    def _gather_definition(cls, value: Any) -> Any:
        """Accept the shapes models send by mistake: the definition as JSON text, or spread over ``definition_<key>`` keys.

        Some models flatten ``{"definition": {"fields": [...]}}`` into ``{"definition_fields": [...]}``. Both say the same
        thing, so they are read as the one the schema asks for rather than refused.
        """
        if not isinstance(value, dict):
            return value
        value = dict(value)
        definition = value.get("definition")
        if isinstance(definition, str) and definition.strip().startswith("{"):
            try:
                definition = json.loads(definition)
            except ValueError:
                pass
        spread = {k.removeprefix("definition_"): value.pop(k) for k in list(value) if k.startswith("definition_")}
        if spread:
            definition = {**spread, **(definition if isinstance(definition, dict) else {})}
        if definition is not None:
            value["definition"] = definition
        return value

    @model_validator(mode="after")
    def _needs_a_definition(self) -> Change:
        # Refused here, before anyone is asked to approve it: an empty create can only fail.
        if self.action != "delete" and not self.definition:
            raise ValueError(
                f"{self.action} {self.kind} {self.name!r} needs its whole definition in `definition`. "
                "If the batch is large, send fewer changes per `change` call (two or three), each with its full definition."
            )
        return self


@dataclass
class Deps:
    client: Management
    env: str
    #: Changes made during this stretch of the run, in order; the runner stores them on the session.
    made: list[dict[str, Any]]
    #: Whether it has been told once already about changes that failed and were never fixed, or left half done.
    reminded: bool = False
    mode: str = "ask"
    #: Whether it has been told once that it described changes it hadn't made.
    corrected: bool = False


class Management:
    """The management API (``/platform/v1``), called in-process as the ``builder`` service."""

    PREFIX = "/platform/v1"

    def __init__(self, service: ServiceClient) -> None:
        self.service = service

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return await self.service.get(self.PREFIX + path, params=params)

    async def patch(self, path: str, json: Any = None) -> Any:
        return await self.service.patch(self.PREFIX + path, json=json)

    async def post(self, path: str, json: Any = None) -> Any:
        return await self.service.post(self.PREFIX + path, json=json)

    async def put(self, path: str, json: Any = None) -> Any:
        return await self.service.put(self.PREFIX + path, json=json)

    async def delete(self, path: str) -> Any:
        return await self.service.delete(self.PREFIX + path)


def client(platform: Any) -> Management:
    return Management(
        ServiceClient(
            "http://builder.internal",
            secret=platform.settings.internal_secret,
            issuer="builder",
            app=platform.app,
        )
    )


def model(platform: Any) -> Any:
    """The Groq models the settings name, each tried in turn when one is out of its tokens for the minute."""
    settings = platform.settings
    names = [n.strip() for n in settings.builder_models.split(",") if n.strip()]
    built = [
        providers.chat_model(
            "groq",
            name,
            address="https://api.groq.com/openai/v1",
            custom_address="",
            key=settings.builder_groq_key.strip(),
            client=platform.outbound,
            retries=len(names) == 1,
        )
        for name in names
    ]
    if len(built) == 1:
        return built[0]
    return FallbackModel(*built, fallback_on=_worth_another)


def _worth_another(error: Exception) -> bool:
    """Another model may take it: a limit or outage on this one, or a request too big for this one's per-minute tokens (413)."""
    refused = providers.refusal(error)
    return refused.retryable or refused.status == 413


def configured(platform: Any) -> bool:
    """Whether the server has what the builder needs to run (a model key)."""
    return bool(platform.settings.builder_groq_key.strip())


def available(platform: Any) -> bool:
    """Whether people may use the builder: it is switched on (``builder_enabled``) and can run."""
    return bool(platform.settings.builder_enabled) and configured(platform)


def unavailable_reason(platform: Any) -> str:
    if not platform.settings.builder_enabled:
        return "The builder is still in development and isn't open yet."
    return "The builder isn't switched on for this server."


# ── reading ──────────────────────────────────────────────────────────────────


def _names(rows: Any, key: str = "name") -> list[str]:
    data = rows.get("data", rows) if isinstance(rows, dict) else rows
    return [
        str(r.get(key) or r.get("slug") or r.get("path") or "")
        for r in data or []
        if isinstance(r, dict)
    ]


def _field_line(field: dict[str, Any]) -> str:
    bits = [field.get("type", "string")]
    if field.get("required"):
        bits.append("required")
    if field.get("enum"):
        bits.append("one of " + "/".join(map(str, field["enum"])))
    return f"{field.get('name')} ({', '.join(bits)})"


async def overview(api: Management, env: str) -> str:
    """The environment in a few lines: each table with its columns and who may do what, then the names of everything else."""
    lines = []
    resources = await api.get(f"/envs/{env}/resources")
    for resource in resources.get("data", resources) if isinstance(resources, dict) else resources:
        fields = ", ".join(_field_line(f) for f in resource.get("fields") or [])
        ops = ", ".join(
            f"{op}:{(spec or {}).get('policy') or 'on'}"
            for op, spec in (resource.get("operations") or {}).items()
            if (spec or {}).get("enabled")
        )
        lines.append(f"table {resource['name']}: {fields or 'no columns'} | api {ops or 'off'}")
    for kind in (
        "policies",
        "flows",
        "routes",
        "buckets",
        "mail-templates",
        "schedules",
        "subscriptions",
        "webhooks",
    ):
        try:
            names = _names(await api.get(f"/envs/{env}/{kind}"))
        except ServiceError:
            continue
        if names:
            lines.append(f"{kind}: {', '.join(names)}")
    return "\n".join(lines) or "The environment is empty."


async def locate(
    api: Management, env: str, kind: str, name: str
) -> tuple[str, dict[str, Any]] | None:
    """A definition and the key its routes use: its name for most kinds; a route is reached by its id, so find it by name."""
    try:
        found = await api.get(f"/envs/{env}/{kind}/{name}")
        if isinstance(found, dict):
            return name, found
    except ServiceError as error:
        if error.status not in (404, 405, 422):
            raise
    listed = await api.get(f"/envs/{env}/{kind}")
    for row in listed.get("data", listed) if isinstance(listed, dict) else listed or []:
        if isinstance(row, dict) and name in (row.get("name"), row.get("slug")):
            return str(row.get("id") or name), row
    return None


async def definition(api: Management, env: str, kind: str, name: str) -> dict[str, Any] | None:
    found = await locate(api, env, kind, name)
    return found[1] if found else None


def tidy(kind: str, body: dict[str, Any]) -> dict[str, Any]:
    """Mend the slips models make most, before the server sees them: a flow's graph at the top level, a route's flow called "flow"."""
    body = dict(body)
    if kind == "flows" and "definition" not in body and ("nodes" in body or "edges" in body):
        body["definition"] = {"nodes": body.pop("nodes", []), "edges": body.pop("edges", [])}
    if kind == "routes" and "handler" not in body and body.get("flow"):
        body["handler"] = body.pop("flow")
    return body


# ── changing ─────────────────────────────────────────────────────────────────

#: What the API adds to a definition that isn't part of it.
NOISE = {
    "id",
    "created_at",
    "updated_at",
    "deleted_at",
    "version",
    "environment",
    "environment_id",
    "env",
}


def _clean(found: dict[str, Any] | None) -> dict[str, Any] | None:
    return None if found is None else {k: v for k, v in found.items() if k not in NOISE}


def _reason(error: ServiceError) -> str:
    body = error.body
    if isinstance(body, dict):
        detail = body.get("detail", body)
        if isinstance(detail, dict):
            return str(detail.get("message") or detail)
        if isinstance(detail, list):
            return "; ".join(
                f"{'.'.join(map(str, d.get('loc', [])[1:]))}: {d.get('msg')}"
                for d in detail
                if isinstance(d, dict)
            )
        return str(detail)
    return str(body)[:500]


async def apply(api: Management, env: str, change: Change | dict[str, Any]) -> dict[str, Any]:
    """Make one change and describe it: what it was before, what it is now, and whether it worked."""
    c = change if isinstance(change, Change) else Change(**change)
    base = f"/envs/{env}/{c.kind}"
    record: dict[str, Any] = {
        "id": new_ulid(),
        "kind": c.kind,
        "action": c.action,
        "name": c.name,
        "ok": False,
    }
    try:
        found = await locate(api, env, c.kind, c.name)
        key, before = (found[0], _clean(found[1])) if found else (c.name, None)
        record["before"] = before
        if c.action == "create":
            if before is not None:
                raise ValueError(f"{c.kind} {c.name!r} already exists: update it instead")
            body = tidy(c.kind, c.definition or {})
            body.setdefault("slug" if c.kind == "inbound-hooks" else "name", c.name)
            await api.post(base, json=body)
        elif c.action == "update":
            if before is None:
                raise ValueError(f"there is no {c.kind} {c.name!r} to update")
            await api.put(f"{base}/{key}", json={**before, **tidy(c.kind, c.definition or {})})
        else:
            if before is None:
                raise ValueError(f"there is no {c.kind} {c.name!r} to delete")
            await api.delete(f"{base}/{key}")
        if c.kind == "resources" and c.action != "delete":
            # the table, or its new columns: only safe changes; nothing is dropped or retyped
            await api.post(f"{base}/{c.name}/migrate")
        record["after"] = _clean(await definition(api, env, c.kind, c.name))
        record["ok"] = True
        if c.kind == "flows":
            record["warnings"] = flow_warnings(record["after"])
    except ServiceError as error:
        record["error"] = _reason(error)
    except ValueError as error:
        record["error"] = str(error)
    record["lines"] = describe(record) + [f"warning: {w}" for w in record.get("warnings") or []]
    return record


async def undo(api: Management, env: str, made: dict[str, Any]) -> dict[str, Any]:
    """Put a definition back as it was before *made*. A table's data stays: undoing a new table removes its definition only."""
    before, kind, name = made.get("before"), made["kind"], made["name"]
    if made["action"] == "create":
        return await apply(api, env, {"kind": kind, "action": "delete", "name": name})
    if made["action"] == "delete":
        return await apply(
            api, env, {"kind": kind, "action": "create", "name": name, "definition": before}
        )
    return await apply(
        api, env, {"kind": kind, "action": "update", "name": name, "definition": before}
    )


def flow_warnings(body: dict[str, Any] | None) -> list[str]:
    """What will make a flow misbehave though the server accepts it: one exit fanning out to several blocks, which then run on
    separate paths and can't see each other's results; and exits left unconnected."""
    graph = (body or {}).get("definition") or {}
    nodes = {n.get("id"): n for n in graph.get("nodes") or [] if isinstance(n, dict)}
    outs: dict[tuple[Any, str], list[Any]] = {}
    for edge in graph.get("edges") or []:
        if isinstance(edge, dict):
            outs.setdefault((edge.get("source"), edge.get("sourceHandle") or "next"), []).append(
                edge.get("target")
            )
    warnings = [
        f"{source} {'' if handle == 'next' else handle + ' '}leads to {', '.join(map(str, targets))} at once: they run on separate "
        "paths and can't use each other's results; chain them one after another"
        for (source, handle), targets in outs.items()
        if len(targets) > 1
    ]
    for node_id, node in nodes.items():
        block = (node.get("data") or {}).get("block")
        if block in ("resource.get", "resource.update") and (node_id, "missing") not in outs:
            warnings.append(
                f"{node_id} ({block}) has no edge for missing: a wrong id ends the run with no answer"
            )
    return warnings


def describe(record: dict[str, Any]) -> list[str]:
    """A change in a few readable lines: for a table, its columns and API; otherwise which settings changed."""
    if not record.get("ok"):
        return [record.get("error") or "it didn't work"]
    before, after, action = record.get("before") or {}, record.get("after") or {}, record["action"]
    if action == "delete":
        return [
            "removed"
            + (" (the table and its rows are kept)" if record["kind"] == "resources" else "")
        ]
    lines: list[str] = []
    if record["kind"] == "resources":
        old = {f["name"]: f for f in before.get("fields") or []}
        new = {f["name"]: f for f in after.get("fields") or []}
        lines += [f"+ {_field_line(f)}" for n, f in new.items() if n not in old]
        lines += [f"~ {_field_line(f)}" for n, f in new.items() if n in old and old[n] != f]
        lines += [f"- {n} (column kept in the database)" for n in old if n not in new]
        old_ops, new_ops = before.get("operations") or {}, after.get("operations") or {}
        for op, spec in new_ops.items():
            if (spec or {}) != (old_ops.get(op) or {}):
                lines.append(
                    f"api {op}: {'on, ' + str(spec.get('policy') or 'no policy') if spec.get('enabled') else 'off'}"
                )
        for key in ("relations", "owner_field", "realtime", "indexes"):
            if before.get(key) != after.get(key) and after.get(key):
                lines.append(f"{key.replace('_', ' ')} set")
        return lines or (["created"] if action == "create" else ["no visible change"])
    if action == "create":
        if record["kind"] == "flows":
            nodes = ((after.get("definition") or {}).get("nodes")) or []
            return [" → ".join(str((n.get("data") or {}).get("block")) for n in nodes) or "created"]
        if record["kind"] == "policies":
            return [json.dumps(after.get("condition"))[:200]]
        if record["kind"] == "routes":
            return [f"{after.get('method')} {after.get('path')} runs {after.get('handler')}"]
        return ["created"]
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    return [f"changed: {', '.join(changed)}"] if changed else ["no visible change"]


# ── the agent ────────────────────────────────────────────────────────────────


async def look(ctx: RunContext[Deps]) -> str:
    """See what the environment has: tables with their columns and API, and the names of policies, flows, routes and the rest."""
    return await overview(ctx.deps.client, ctx.deps.env)


async def read(ctx: RunContext[Deps], kind: Kind, name: str) -> Any:
    """Read one definition in full."""
    found = _clean(await definition(ctx.deps.client, ctx.deps.env, kind, name))
    return found if found is not None else f"There is no {kind} named {name!r}."


async def read_guide(ctx: RunContext[Deps], topics: list[str]) -> str:
    """How to write definitions, several topics in one call: resources, policies, flows, routes, buckets, mail-templates, schedules,
    subscriptions, webhooks, schemas; "blocks" lists every flow block; "block:<key>" gives one block's settings."""
    return "\n\n".join(guide.topic(t) for t in topics[:6])


async def change(ctx: RunContext[Deps], summary: str, changes: list[Change]) -> str:
    """Make several changes at once, in order (tables before what uses them). `summary` says in one line what they add up to."""
    results = []
    for item in changes:
        made = await apply(ctx.deps.client, ctx.deps.env, item)
        made["batch"] = summary
        ctx.deps.made.append(made)
        line = f"{item.action} {item.kind} {item.name}: " + (
            "done" if made["ok"] else f"FAILED: {made.get('error')}"
        )
        if made.get("warnings"):
            line += " BUT: " + "; ".join(made["warnings"]) + ". Update it to fix this."
        results.append(line)
    return "\n".join(results)


def instructions(mode: str) -> str:
    return guide.INSTRUCTIONS + "\n" + {"plan": guide.PLAN, "auto": guide.AUTO}.get(mode, guide.ASK)


def trim(messages: list[ModelMessage]) -> list[ModelMessage]:
    """Older tool results and change requests cut short, so a long conversation still fits the minute's tokens: the newest
    messages are kept whole, fewer of them while the history is over budget."""
    for keep in (KEEP_RECENT, 4, 2, 1):
        trimmed = _trim(messages, keep)
        if _size(trimmed) <= BUDGET:
            break
    return trimmed


def _size(messages: list[ModelMessage]) -> int:
    """Roughly how many tokens the history is (four characters to a token)."""
    return (
        len(json.dumps(ModelMessagesTypeAdapter.dump_python(messages, mode="json"), default=str))
        // 4
    )


def _trim(messages: list[ModelMessage], keep: int) -> list[ModelMessage]:
    # The guide is what it writes from: its latest answer for each set of topics stays whole (an older copy of the same is cut).
    latest_guide: dict[str, str] = {}
    for message in messages:
        for part in getattr(message, "parts", []):
            if isinstance(part, ToolReturnPart) and part.tool_name == "guide":
                latest_guide[str(part.content)[:200]] = part.tool_call_id
    keep_whole = set(latest_guide.values())
    cut = max(0, len(messages) - keep)
    out: list[ModelMessage] = []
    for index, message in enumerate(messages):
        if index >= cut:
            out.append(message)
        elif isinstance(message, ModelRequest):
            out.append(
                replace(
                    message,
                    parts=[
                        p if getattr(p, "tool_call_id", None) in keep_whole else _short_return(p)
                        for p in message.parts
                    ],
                )
            )
        elif isinstance(message, ModelResponse):
            # its earlier reasoning is not needed again, and it is most of an answer's tokens
            out.append(
                replace(
                    message,
                    parts=[
                        _short_call(p) for p in message.parts if not isinstance(p, ThinkingPart)
                    ],
                )
            )
        else:
            out.append(message)
    return out


def _short_return(part: Any) -> Any:
    # a definition it read is what it edits next, so more of it stays than of other results
    room = TRIMMED * 4 if getattr(part, "tool_name", "") == "read" else TRIMMED
    if isinstance(part, ToolReturnPart) and len(str(part.content)) > room:
        return replace(part, content=str(part.content)[:room] + " …(cut)")
    return part


@dataclass
class TrimWhatIsSent(AbstractCapability[Deps]):
    """Trim the history in what each request sends, and only there: the conversation is stored whole, so nothing it read is
    lost for good, and the next request is trimmed afresh to fit the minute's tokens."""

    async def before_model_request(self, ctx: RunContext[Deps], request_context: Any) -> Any:
        return replace(request_context, messages=trim(list(request_context.messages)))


def _short_call(part: Any) -> Any:
    if isinstance(part, ToolCallPart) and part.tool_name == "change":
        args = part.args_as_dict() or {}
        made = [
            {k: c.get(k) for k in ("kind", "action", "name")}
            for c in args.get("changes") or []
            if isinstance(c, dict)
        ]
        return replace(part, args={"summary": args.get("summary", "(earlier)"), "changes": made})
    return part


#: An answer saying it made something: checked against what it really changed.
CLAIMS = re.compile(
    r"\b(I(?:'ve|’ve| have)?|We(?:'ve| have)?)\s+(?:now\s+)?(added|created|built|set up|made|implemented)\b",
    re.I,
)
#: An answer that is a tool call written out as text: some models do this instead of calling the tool.
CALL_AS_TEXT = re.compile(r'^\s*\{?\s*"(name|tool)"\s*:\s*"(change|look|read|guide)"')


async def not_a_call_in_words(ctx: RunContext[Deps], output: Any) -> Any:
    if isinstance(output, str) and CALL_AS_TEXT.search(output):
        raise ModelRetry("You wrote a tool call as text. Call the tool itself instead.")
    if (
        isinstance(output, str)
        and ctx.deps.mode != "plan"
        and not ctx.deps.made
        and not ctx.deps.corrected
        and CLAIMS.search(output)
    ):
        ctx.deps.corrected = True
        raise ModelRetry(
            "Nothing has been changed in this turn: no `change` call was made. Call `change` to make what you described, "
            "or tell the person what you would do instead of saying it is done."
        )
    if isinstance(output, str) and not ctx.deps.reminded:
        problems = [
            f"{c['action']} {c['kind']} {c['name']} failed: {c.get('error')}"
            for c in unresolved(ctx.deps.made)
        ] + await unrouted(ctx.deps.client, ctx.deps.env, ctx.deps.made)
        if problems:
            ctx.deps.reminded = True
            raise ModelRetry(
                "Not finished: "
                + "; ".join(problems)
                + ". Fix this with `change`, or tell the person plainly what is missing and why. Don't describe it as made."
            )
    return output


async def unrouted(api: Management, env: str, made: list[dict[str, Any]]) -> list[str]:
    """Flows made in this run that wait for an HTTP request no route sends them."""
    flows = [c for c in made if c["kind"] == "flows" and c.get("ok") and c["action"] != "delete"]
    if not flows:
        return []
    listed = await api.get(f"/envs/{env}/routes")
    handled = {
        r.get("handler")
        for r in (listed.get("data", listed) if isinstance(listed, dict) else listed or [])
    }
    missing = []
    for c in flows:
        nodes = ((c.get("after") or {}).get("definition") or {}).get("nodes") or []
        paths = [
            ((n.get("data") or {}).get("config") or {}).get("path")
            for n in nodes
            if (n.get("data") or {}).get("block") == "trigger.http"
        ]
        if any(paths) and c["name"] not in handled:
            missing.append(
                f"flow {c['name']} waits for {paths[0]} but no route (kind routes) has handler {c['name']}"
            )
    return missing


def unresolved(made: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Failed changes with no later success for the same definition."""
    last: dict[tuple[str, str], dict[str, Any]] = {}
    for c in made:
        last[(c["kind"], c["name"])] = c
    return [c for c in last.values() if not c.get("ok")]


#: Pawa's own tools by name; anything else it calls is one of the project's apps.
OWN_TOOLS = frozenset({"look", "read", "guide", "change", *(fn.__name__ for fn in (*operate.READ, *operate.ACT))})


def build(platform: Any, mode: str) -> Agent[Deps, Any]:
    tools = [Tool(look), Tool(read), Tool(read_guide, name="guide"), *(Tool(fn) for fn in operate.READ)]
    if mode != "plan":
        # Acting on data and flows: each one waits for the person's yes in Ask mode, as changes do.
        tools += [Tool(fn, requires_approval=mode == "ask") for fn in operate.ACT]
        # More tries than the other tools: a large batch is where a model most often gets the shape wrong once or twice.
        tools.append(Tool(change, requires_approval=mode == "ask", max_retries=4))
    built = Agent(
        model(platform),
        deps_type=Deps,
        instructions=instructions(mode),
        tools=tools,
        output_type=[str, DeferredToolRequests],
        capabilities=[TrimWhatIsSent()],
        model_settings=ModelSettings(temperature=0.2, max_tokens=4000),
        retries=2,
    )
    built.output_validator(not_a_call_in_words)
    return built
