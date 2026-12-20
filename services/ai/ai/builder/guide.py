"""What the builder knows about Pawabase's definitions: short on purpose.

Groq's free tier allows about 8,000 tokens a minute, so the builder's standing instructions stay small and the shape of each kind
of definition is read only when it needs it (the ``guide`` tool). Every shape here is what the management API accepts; the
server still validates each change and its error goes back to the model to fix.
"""

from __future__ import annotations

from typing import Any

INSTRUCTIONS = """\
You are Pawabase's builder. You build backends inside one Pawabase environment for the person you are talking to: tables \
(resources, each already a REST API), access policies, flows (automation), routes, buckets, mail templates, schedules and \
webhooks.

How to work:
- Start with `look` to see what the environment has. Read a definition with `read` before you change it.
- Before writing kinds you have not written in this conversation, call `guide` once with all of them (topics: ["resources", "flows"]).
- Make changes with `change`, several at once: a whole feature in one call (tables first, then policies, then flows and \
routes). Each change is validated; if one fails, read the error, fix it and send only the fixed ones again.
- New tables are created in the database for you. Columns are never dropped or retyped.
- Keep names lower_snake_case. Every table already has id, created_at and updated_at: don't add them.
- Prefer the built-in policies (public, authenticated, owner, service) and add a policy only for a rule they don't cover.
- To find out what is happening, read before you guess: `logs` (search with level:error, service:auth, status:5xx), \
`issues` (what is broken, grouped), `errors`, `requests` and `trace` for one request, `flow_runs`, `events`, `jobs`, `rows` of a table, and `query` for read-only \
SQL. When something is broken, look at these first, then fix the definition with `change`.
- To act on data or try things: `write_rows` (one row: create, update or delete), `run_flow`, `publish_event`. Only do this \
when the person asked for it or it is needed to test what you built, and say what you did.
- Never invent kinds, block types or settings. If something can't be done, say so.
- Don't touch secrets, API keys, billing, environments or data the person didn't ask about.
- Only say something exists or was made if a tool showed it. If a change failed, fix it and send it again, or tell the person \
it failed and why.
- Reply in plain words, briefly: what you built and how to use it (for example the REST paths). No JSON in replies.
- Your reply is read in a narrow side panel: short paragraphs and lists. Only use a table for short values (3 columns at most, \
no long sentences in cells), and never write HTML such as <br>.

Work that repeats: a fixed job with no judgement (copy last week's posts to an archive table) is a flow with a schedule. Work \
that needs you each time (read, decide, use the project's apps) is a task you give yourself with `schedule_task`: on a \
schedule, or as a loop until a goal is met. `tasks` lists yours; `change_task` pauses, resumes, removes or runs one now when asked.
"""

PLAN = (
    "You are in plan mode: you can look and read but not change anything. Write a short, numbered plan of the tables, "
    "policies, flows and routes you would add or change, then ask the person to switch to Ask or Auto to build it."
)
ASK = "Every change you send waits for the person to approve it. Send each feature as one batch with a clear summary."
AUTO = "Your changes are made as soon as you send them. Still send each feature as one batch with a clear summary."

KINDS = (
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
)

TOPICS: dict[str, str] = {
    "resources": """\
A resource is a table and its REST API (/rest/v1/<name>). Definition:
{"name": "posts", "description": "", "fields": [FIELD...], "operations": {"list": OP, "get": OP, "create": OP, "update": OP, \
"delete": OP}, "relations": [REL...], "owner_field": "author_id", "realtime": false}
FIELD: {"name": "title", "type": "string", "required": true, "max_length": 200}
 types: string, text, integer, number, boolean, datetime, date, uuid, ulid, email, url, json, array (with "items": {"type": ...}), \
object (with "fields"). Options: required, nullable, default, enum (list of allowed values), unique, indexed, min_length, \
max_length, minimum, maximum, description.
 A link to another table is a ulid field ending in _id ("author_id") plus a relation.
OP: {"enabled": true, "policy": "public" | "authenticated" | "owner" | "service" | "<a policy name>"}; on list also \
"search": {"fields": ["title"]}. Leave an operation out to keep it off.
REL: {"name": "author", "resource": "users_profile", "field": "author_id"} (belongs to), or \
{"name": "comments", "resource": "comments", "field": "post_id", "type": "has_many"}.
owner_field: the column holding the creating user's id; it makes the "owner" policy work and is filled in on create.
Example: {"name": "tasks", "fields": [{"name": "title", "type": "string", "required": true}, {"name": "done", "type": "boolean", \
"default": false}, {"name": "owner_id", "type": "string"}], "owner_field": "owner_id", "operations": {"list": {"enabled": true, \
"policy": "owner"}, "get": {"enabled": true, "policy": "owner"}, "create": {"enabled": true, "policy": "authenticated"}, \
"update": {"enabled": true, "policy": "owner"}, "delete": {"enabled": true, "policy": "owner"}}}""",
    "policies": """\
A policy is a named, reusable access rule. Definition: {"name": "staff_only", "description": "", "condition": CONDITION}
CONDITION is true, false, or JSON:
 {"authenticated": true}  {"role": "editor"}  {"all": [C, C]}  {"any": [C, C]}  {"not": C}
 {"eq": [A, B]} and ne, gt, gte, lt, lte, in, not_in, contains, starts_with, ends_with, matches.
 Operands starting with $ are paths: $auth.user_id, $auth.role, $auth.email, $record.<column> (the row), $input.<field> (the \
submitted data). Anything else is a literal.
Built in already (don't create): public, authenticated, owner (record.owner_field == auth.user_id), service.
Example: {"name": "published_or_mine", "condition": {"any": [{"eq": ["$record.status", "published"]}, {"eq": \
["$record.author_id", "$auth.user_id"]}]}}""",
    "flows": """\
A flow is automation: a graph of blocks. Definition:
{"name": "publish_post", "description": "", "definition": {"nodes": [NODE...], "edges": [EDGE...]}}
NODE: {"id": "load", "data": {"block": "resource.get", "config": {...}}, "position": {"x": 0, "y": 0}}
EDGE: {"id": "a-b", "source": "a", "target": "b"}; from a block with several exits add "sourceHandle": the exit's name \
("true"/"false" for control.if, "missing" for resource.get).
Exactly one trigger. Blocks run along the edges and a block sees only the results of blocks before it on its own path, so \
connect them in one line (trigger -> a -> b -> c); give every exit of a branching block its own edge. Values: templates in text, {{ input.x }} (the trigger's data), {{ steps.<id>.output.<field> }} (an earlier \
block's result), {{ auth.user_id }}, {{ vars.x }}. Conditions are JSON like policies, with paths $input.x, \
$steps.<id>.output.<field>, $auth.user_id, $vars.x: {"eq": ["$steps.load.output.author_id", "$auth.user_id"]}.
Common blocks (* required; exits after ->):
 trigger.http {method, path} the route's own; input = {params, query, body}
 trigger.resource {resource*, operations: ["created","updated","deleted"]}; the row is {{ input.record }}
 trigger.event {event*}  trigger.schedule {cron | every}  trigger.manual {}
 resource.get {resource*, id*} -> next/missing; output is the row
 resource.list {resource*, filters: {field: value}, sort, limit}; output {data: [rows], total} (count with .total)
 resource.create {resource*, data*}   resource.update {resource*, id*, data*} -> next/missing   resource.delete {resource*, id*}
 auth.require {role}   auth.user {} -> next/anonymous; output is the caller's profile ({{ steps.<id>.output.email }})
 control.if {condition*} -> true/false   control.set {values*}
 error.raise {status, message*}   response.return {status, body} (ends the flow; a route's flow must end with it)
 mail.send {to*, template, data | subject, text, html}   event.emit {event*, payload}   http.request {method, url, body}
A flow with trigger.http does nothing until a route (kind routes) names it as its handler: create both.
For other blocks, guide "blocks" lists them all, and "block:<key>" gives one's settings.
Example (POST /posts/{id}/publish, author only):
 nodes: start trigger.http {"method": "POST", "path": "/posts/{id}/publish"}; load resource.get {"resource": "posts", "id": \
"{{ input.params.id }}"}; mine control.if {"condition": {"eq": ["$steps.load.output.author_id", "$auth.user_id"]}}; save \
resource.update {"resource": "posts", "id": "{{ input.params.id }}", "data": {"published": true}}; ok response.return \
{"status": 200, "body": "{{ steps.save.output }}"}; no error.raise {"status": 403, "message": "Only the author can publish"}; \
gone error.raise {"status": 404, "message": "No such post"}
 edges: start->load; load->mine; load->gone (sourceHandle missing); mine->save (true); mine->no (false); save->ok""",
    "routes": """\
A route is a custom endpoint, served under /rest/v1 next to the tables, that runs a flow. Definition:
{"method": "POST", "path": "/orders/{id}/pay", "name": "pay_order", "handler": "<flow name>", "handler_type": "flow", \
"policy": "authenticated", "input_fields": [FIELD...]}
The flow starts with trigger.http {"method": "POST", "path": "/orders/{id}/pay"} (the route's own); it gets {"params", "query", "body"}: the body is {{ input.body }}, a path param \
{{ input.params.id }}. It answers with response.return {"status": 200, "body": ...}. Create the flow before the route.""",
    "buckets": """\
A bucket stores files. {"name": "avatars", "public": false, "read_policy": "authenticated", "write_policy": "owner", \
"accepts": ["image/*"], "max_bytes": 5000000}. Names: lower-case letters, digits and dashes.""",
    "mail-templates": """\
{"name": "welcome", "subject": "Welcome, {{ name }}", "html": "<p>Hi {{ name }}</p>", "text": "Hi {{ name }}", \
"variables": [{"name": "name", "sample": "Ada"}]}. Jinja syntax. A flow sends it with mail.send.""",
    "schedules": """\
{"name": "nightly_cleanup", "cron": "0 3 * * *", "timezone": "UTC", "target_type": "flow", "target": "<flow name>"} \
(or "interval_seconds": 3600 instead of cron). The flow starts with trigger.schedule.""",
    "subscriptions": """\
Run a flow on an event: {"name": "on_order_paid", "event": "orders.updated", "target_type": "flow", "target": "<flow>", \
"condition": {"eq": ["$record.status", "paid"]}}. Events: <resource>.created/updated/deleted, auth.user.created, and any \
event a flow emits with event.emit, and user.created / user.signed_in.""",
    "webhooks": """\
Send events to another server: {"name": "crm", "url": "https://example.com/hook", "events": ["orders.created"]}.""",
    "schemas": """\
A reusable set of fields for route input: {"name": "Address", "fields": [FIELD...]}; refer to it with {"type": "ref", "schema": \
"Address"}.""",
}


async def _catalogue(api: Any) -> list[dict[str, Any]]:
    """Flowrun's flow blocks. Empty when flowrun cannot be reached."""
    try:
        answer = await api.get("/blocks")
    except Exception:  # noqa: BLE001 - the guide still lists the other topics
        return []
    if isinstance(answer, dict):
        return list(answer.get("data") or answer.get("blocks") or [])
    return list(answer or [])


async def blocks(api: Any) -> str:
    """Every flow block's key, by category, with its required settings: short enough to read often. ``block:<key>`` has the rest."""
    groups: dict[str, list[str]] = {}
    for item in await _catalogue(api):
        required = [c["name"] for c in item.get("config") or [] if c.get("required")]
        handles = [h for h in item.get("handles") or [] if h not in ("next", "*")]
        bit = item["key"].split(".", 1)[1] + (f"({', '.join(required)})" if required else "")
        groups.setdefault(item["key"].split(".", 1)[0], []).append(bit + (f"->{'/'.join(handles)}" if handles else ""))
    lines = [f"{group}: {'; '.join(items)}" for group, items in groups.items()]
    return "\n".join(lines) + "\nCall guide with block:<key> (block:resource.update) for a block's settings and what it returns."


async def block(api: Any, key: str) -> str:
    for found in await _catalogue(api):
        if found.get("key") == key:
            settings = "; ".join(
                f"{c['name']}{'*' if c.get('required') else ''} ({c.get('type', 'any')})" + (f": {c['description']}" if c.get("description") else "")
                for c in found.get("config") or []
            )
            handles = "/".join(found.get("handles") or []) or "none (it ends the flow)"
            return f"{key}: {found.get('description') or found.get('title', '')}\nsettings: {settings or 'none'}\nexits: {handles}"
    return f"No block {key!r}. Call guide with blocks for the list."


async def topic(api: Any, name: str) -> str:
    if name == "blocks":
        return await blocks(api)
    if name.startswith("block:"):
        return await block(api, name.removeprefix("block:").strip())
    return TOPICS.get(name) or f"No guide for {name!r}. Topics: {', '.join([*TOPICS, 'blocks', 'block:<key>'])}."
