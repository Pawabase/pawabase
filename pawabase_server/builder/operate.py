"""What the builder can see and do in a running environment, beyond its definitions.

Reading (every mode, Plan included): logs, errors, requests and one request's trace, a table's rows, read-only SQL, flow
runs, events and background jobs. Acting (Ask and Auto; each one waits for a yes in Ask): writing rows, running a flow and
publishing an event.

Every tool calls the management API in-process, so the same checks, policies and audit apply as when a person does it in
Studio. A refusal comes back as text the model can read and react to, never as a failed tool call, and long answers are cut
to fit the model's budget.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic_ai import RunContext

from pawabase_server.core.clients import ServiceError

#: The most characters one answer hands the model; longer lists are cut and say how many were left out.
BUDGET = 6000


def short(data: Any, budget: int = BUDGET) -> str:
    """*data* as compact JSON, at most *budget* characters. A ``{"data": [...]}`` list keeps as many whole rows as fit."""
    text = json.dumps(data, default=str, separators=(",", ":"))
    if len(text) <= budget:
        return text
    rows = data.get("data") if isinstance(data, dict) else data if isinstance(data, list) else None
    if isinstance(rows, list):
        kept: list[Any] = []
        for row in rows:
            if len(json.dumps(kept + [row], default=str)) > budget - 120:
                break
            kept.append(row)
        rest = {k: v for k, v in data.items() if k != "data"} if isinstance(data, dict) else {}
        return json.dumps(
            {**rest, "data": kept, "not_shown": len(rows) - len(kept)},
            default=str,
            separators=(",", ":"),
        )
    return text[:budget] + " …(cut short)"


async def _call(request: Any) -> str:
    """Await one management call and return its answer as text, or the refusal in words."""
    try:
        return short(await request)
    except ServiceError as error:
        body = error.body.get("detail", error.body) if isinstance(error.body, dict) else error.body
        return f"FAILED ({error.status}): {json.dumps(body, default=str)[:600]}"


def _clean(params: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in params.items() if v not in (None, "", [], {})}


# ── reading ──────────────────────────────────────────────────────────────────


async def logs(ctx: RunContext[Any], query: str = "", minutes: int = 60) -> str:
    """Search the environment's logs (what flows wrote, and one access line per API request), newest first.

    `query` filters: `level:error`, `service:auth` (auth, data, storage, flows, realtime, ai, hooks, management),
    `status:5xx`, `source:flow:<name>`, `route:<pattern>`, plus plain words that must all appear. `minutes`: 1 to 20160.
    """
    params = {"q": query, "minutes": max(1, min(int(minutes), 20160)), "limit": 100}
    return await _call(ctx.deps.client.get(f"/envs/{ctx.deps.env}/logs", params=params))


async def errors(ctx: RunContext[Any], days: int = 1) -> str:
    """The environment's errors, grouped so each problem shows once with how often it happened and an example."""
    return await _call(
        ctx.deps.client.get(f"/envs/{ctx.deps.env}/observability/errors", params={"days": days})
    )


async def issues(ctx: RunContext[Any], status: str = "unresolved", service: str = "", search: str = "") -> str:
    """The environment's issues: every failure from requests, jobs, flows, webhooks and mail grouped into problems, busiest
    first, each with where it happens, how often, and its latest message. `service` is api, flows, jobs, webhooks or mail;
    `status` is unresolved, resolved, ignored or all. Use this first when someone asks what is broken."""
    params = _clean({"status": status, "service": service, "q": search, "sort": "count", "per_page": 20})
    return await _call(ctx.deps.client.get(f"/envs/{ctx.deps.env}/issues", params=params))


async def requests(
    ctx: RunContext[Any], service: str = "", status: str = "", path: str = "", minutes: int = 60
) -> str:
    """Recent API requests, newest first. Narrow by `service` (auth, data, storage, flows…), `status` (404 or 5xx), part
    of the `path`, and how many `minutes` back. Each has a request_id to open with `trace`."""
    params = _clean(
        {"area": service, "status": status, "search": path, "minutes": minutes, "limit": 40}
    )
    return await _call(ctx.deps.client.get(f"/envs/{ctx.deps.env}/requests", params=params))


async def trace(ctx: RunContext[Any], request_id: str) -> str:
    """Everything one request did: its timing, each step (database, flows, other work), what it logged and its error."""
    return await _call(ctx.deps.client.get(f"/envs/{ctx.deps.env}/requests/{request_id}"))


async def rows(
    ctx: RunContext[Any],
    table: str,
    filters: dict[str, str] | None = None,
    sort: str = "",
    search: str = "",
    page: int = 1,
    per_page: int = 20,
) -> str:
    """Read a table's rows. `filters` are `{column: "operator.value"}` (eq, neq, gt, gte, lt, lte, like, ilike, in, is),
    `sort` is columns with `-` for descending, `search` is full-text over the table's search fields."""
    params = _clean(
        {
            "page": page,
            "per_page": max(1, min(int(per_page), 100)),
            "sort": sort,
            "q": search,
            **{f"filter[{column}]": value for column, value in (filters or {}).items()},
        }
    )
    return await _call(
        ctx.deps.client.get(f"/envs/{ctx.deps.env}/resources/{table}/records", params=params)
    )


async def query(ctx: RunContext[Any], sql: str, params: list[Any] | None = None) -> str:
    """Run one read-only SQL query against the environment's database (counts, joins, checks). Writes are refused: change
    data with `write_rows`, and tables with `change`."""
    body = {"sql": sql, "params": params or [], "allow_write": False}
    return await _call(ctx.deps.client.post(f"/envs/{ctx.deps.env}/database/query", json=body))


async def flow_runs(
    ctx: RunContext[Any], flow: str = "", status: str = "", run_id: str = ""
) -> str:
    """Flow runs, newest first, narrowed to one `flow` or `status` (succeeded, failed…); or one run in full by `run_id`,
    with each step, its input and output, and its logs."""
    env = ctx.deps.env
    if run_id:
        return await _call(ctx.deps.client.get(f"/envs/{env}/flow-runs/{run_id}"))
    return await _call(
        ctx.deps.client.get(
            f"/envs/{env}/flow-runs", params=_clean({"flow": flow, "status": status})
        )
    )


async def events(ctx: RunContext[Any], name: str = "", event_id: str = "") -> str:
    """Recent events and which consumers took them, narrowed to one event `name`; or one event in full by `event_id`."""
    env = ctx.deps.env
    if event_id:
        return await _call(ctx.deps.client.get(f"/envs/{env}/events/{event_id}"))
    return await _call(
        ctx.deps.client.get(f"/envs/{env}/events", params=_clean({"name": name, "limit": 50}))
    )


async def jobs(ctx: RunContext[Any], failed: bool = False) -> str:
    """Background jobs (flow runs, emails, webhook deliveries, scheduled work), newest first; `failed` lists only the ones
    that gave up, with their errors."""
    path = "failed-jobs" if failed else "jobs"
    return await _call(ctx.deps.client.get(f"/envs/{ctx.deps.env}/{path}"))


READ = (logs, issues, errors, requests, trace, rows, query, flow_runs, events, jobs)


# ── acting ───────────────────────────────────────────────────────────────────


async def write_rows(
    ctx: RunContext[Any],
    table: str,
    action: Literal["create", "update", "delete"],
    data: dict[str, Any] | None = None,
    id: str = "",
) -> str:
    """Create, update or delete one row of a table, through its API so policies' side effects and events fire as usual.
    `create` takes `data`; `update` takes the `id` and only the columns that change in `data`; `delete` takes the `id`."""
    api, base = ctx.deps.client, f"/envs/{ctx.deps.env}/resources/{table}/records"
    if action == "create":
        return await _call(api.post(base, json=data or {}))
    if not id:
        return "FAILED: update and delete need the row's id."
    if action == "update":
        return await _call(api.patch(f"{base}/{id}", json=data or {}))
    return await _call(api.delete(f"{base}/{id}"))


async def run_flow(ctx: RunContext[Any], name: str, input: dict[str, Any] | None = None) -> str:
    """Run a flow now with `input`, as a test would, and return what it answered and how each step went."""
    return await _call(
        ctx.deps.client.post(f"/envs/{ctx.deps.env}/flows/{name}/run", json={"input": input or {}})
    )


async def publish_event(ctx: RunContext[Any], name: str, payload: Any = None) -> str:
    """Publish an event (to try the flows and webhooks that listen for it). Returns the event's id."""
    return await _call(
        ctx.deps.client.post(
            f"/envs/{ctx.deps.env}/events", json={"name": name, "payload": payload}
        )
    )


async def schedule_task(
    ctx: RunContext[Any],
    name: str,
    instructions: str,
    how: Literal["schedule", "loop"] = "schedule",
    cron: str = "",
    every_minutes: int = 0,
    until: str = "",
    max_rounds: int = 10,
    mode: Literal["ask", "auto"] = "ask",
) -> str:
    """Give yourself a task to carry out later, on your own. `how="schedule"`: run `instructions` at a `cron` time (for example
    `0 9 * * 1` for Mondays at 9:00) or every `every_minutes` (15 or more). `how="loop"`: every `every_minutes` (5 or more), do the
    next step towards `instructions` until `until` is true or `max_rounds` (up to 50) have run. `mode="ask"` keeps changes to the
    project's definitions waiting for the person's yes. Prefer a flow with a schedule for a fixed job that needs no judgement
    (copying rows every week): a task is for work that needs you each time (reading, deciding, using the project's apps)."""
    body = _clean({"name": name, "instructions": instructions, "how": how, "cron": cron, "every_minutes": every_minutes or None,
                   "until": until, "max_rounds": max_rounds if how == "loop" else None, "mode": mode})
    return await _call(ctx.deps.client.post(f"/envs/{ctx.deps.env}/builder/tasks", json=body))


async def change_task(ctx: RunContext[Any], name: str, action: Literal["pause", "resume", "remove", "run_now"]) -> str:
    """Pause, resume, remove or run now one of your tasks, when the person asks. Resuming a finished loop starts it again from round one."""
    base = f"/envs/{ctx.deps.env}/builder/tasks/{name}"
    api = ctx.deps.client
    if action == "pause":
        return await _call(api.patch(base, json={"enabled": False}))
    if action == "resume":
        return await _call(api.patch(base, json={"enabled": True, "restart": True}))
    if action == "remove":
        return await _call(api.delete(base))
    return await _call(api.post(f"{base}/run"))


async def tasks(ctx: RunContext[Any]) -> str:
    """Your tasks in this environment: each one's schedule, state and how its latest run went."""
    return await _call(ctx.deps.client.get(f"/envs/{ctx.deps.env}/builder/tasks"))


ACT = (write_rows, run_flow, publish_event, schedule_task, change_task)
READ = (*READ, tasks)


def describe(tool: str, args: dict[str, Any]) -> str:
    """One line saying what an action asked for approval will do, for the panel's yes/no."""
    if tool == "write_rows":
        what = {
            "create": "Add a row to",
            "update": "Change a row of",
            "delete": "Delete a row of",
        }.get(args.get("action"), "Write to")
        row = f" ({args['id']})" if args.get("id") else ""
        return f"{what} {args.get('table', 'a table')}{row}"
    if tool == "run_flow":
        return f"Run the flow {args.get('name', '')}"
    if tool == "publish_event":
        return f"Publish the event {args.get('name', '')}"
    if tool == "change_task":
        what = {"pause": "Pause", "resume": "Resume", "remove": "Remove", "run_now": "Run now"}.get(args.get("action"), "Change")
        return f"{what} the task {args.get('name', '')}"
    if tool == "schedule_task":
        when = args.get("cron") or (f"every {args.get('every_minutes')} minutes" if args.get("every_minutes") else "")
        kind = "Loop" if args.get("how") == "loop" else "Schedule"
        return f"{kind} the task {args.get('name', '')}" + (f" ({when})" if when else "")
    # One of the project's apps: its tool's name, and what it is given, briefly.
    given = ", ".join(f"{k}: {str(v)[:60]}" for k, v in list(args.items())[:3])
    return f"Use {tool.replace('_', ' ')}" + (f" ({given})" if given else "")
