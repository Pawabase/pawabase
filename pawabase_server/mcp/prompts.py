"""MCP prompts: ready-made starting points a person picks in their AI client (``/`` in most of them).

Each prompt turns a few arguments into one user message that names the tools to use and the order to use them in. They
only shape the conversation; the tools still decide what the key may do.
"""

from __future__ import annotations

from typing import Any

from pawabase_server.mcp.protocol import ToolError


class Prompt:
    def __init__(
        self,
        name: str,
        title: str,
        description: str,
        arguments: list[tuple[str, str, bool]],
        text: str,
    ):
        self.name = name
        self.title = title
        self.description = description
        self.arguments = arguments
        self.text = text

    def view(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "arguments": [
                {"name": name, "description": description, "required": required}
                for name, description, required in self.arguments
            ],
        }

    def render(self, arguments: dict[str, Any]) -> dict[str, Any]:
        values = {name: str(arguments.get(name) or "").strip() for name, _, _ in self.arguments}
        if missing := [
            name for name, _, required in self.arguments if required and not values[name]
        ]:
            raise ToolError(f"prompt {self.name!r} needs: {', '.join(missing)}")
        values = {name: value or "not given" for name, value in values.items()}
        return {
            "description": self.description,
            "messages": [
                {"role": "user", "content": {"type": "text", "text": self.text.format(**values)}}
            ],
        }


PROMPTS = [
    Prompt(
        "design_data_model",
        "Design the data model",
        "Turn an app idea into resources, relations and access rules, then build them.",
        [
            ("app", "What the app does, in a sentence or two.", True),
            ("env", "The environment to build in.", False),
        ],
        """\
Design the data for this app in Pawabase: {app}
Environment: {env}

1. Read pawabase://guide, then call list_resources to see what already exists.
2. Propose the resources (tables) with their fields, the relations between them and who may
   read or write each one. Keep names short and plural. Show me the plan before building.
3. When I agree, create each resource with create_resource, preview with get_schema_changes
   and apply with migrate_resource.
4. Finish with get_advice and tell me what it flags.""",
    ),
    Prompt(
        "secure_resource",
        "Lock down a resource",
        "Review who can reach a resource and tighten its access with policies.",
        [
            ("resource", "The resource to secure.", True),
            ("env", "The environment it lives in.", False),
        ],
        """\
Review access to the {resource} resource in Pawabase (environment: {env}).

1. get_resource {resource} and list_policies; list_roles to see who exists.
2. For each operation (list, read, create, update, delete), tell me who can do it today, in
   plain words, and what looks too open.
3. Propose the policies to fix it, reusing existing ones where they fit.
4. Apply them only after I agree, then check get_advice again.""",
    ),
    Prompt(
        "build_flow",
        "Build a flow",
        "Describe an automation in plain words and get a working flow.",
        [
            ("goal", "What should happen, and when.", True),
            ("env", "The environment to build in.", False),
        ],
        """\
Build a Pawabase flow that does this: {goal}
Environment: {env}

1. list_flows and list_resources so the flow fits what exists; list_mail_templates if it
   sends email.
2. Pick the trigger (record change, schedule, webhook or call) and lay out the steps. Show me.
3. Create it with manage_definition (kind flows), then test it with run_flow.
4. Read the run with get_flow_run and fix anything that failed.""",
    ),
    Prompt(
        "investigate_errors",
        "Investigate errors",
        "Find what's failing, why, and what to change.",
        [
            ("since", "How far back to look, e.g. 'the last hour' or 'today'.", False),
            ("env", "The environment to look at.", False),
        ],
        """\
Something may be failing in Pawabase (environment: {env}, looking back: {since}).

1. list_errors for failures grouped by cause, list_alarms for anything firing.
2. Follow the worst ones: list_requests and get_request for API failures, list_flow_runs and
   get_flow_run for flows, list_failed_jobs for background work, list_mail_log for email.
3. search_logs around the times you find.
4. Tell me what broke, since when, how many people it hit and the smallest fix. Don't change
   anything until I say so.""",
    ),
    Prompt(
        "review_environment",
        "Review an environment",
        "A plain-words health check: what's there, what's risky and what to do next.",
        [("env", "The environment to review.", False)],
        """\
Review this Pawabase environment: {env}

1. get_overview, then get_advice.
2. list_resources, list_policies and list_api_keys: flag tables anyone can write, keys with
   more access than they need and definitions nothing uses.
3. list_errors and list_alarms for the last week.
4. Give me a short report: what's fine, what's risky, and the three changes worth making first.""",
    ),
    Prompt(
        "ship_changes",
        "Ship to another environment",
        "Plan a promotion, show what it changes, and run it once you agree.",
        [
            ("to", "The environment to ship to, e.g. 'production'.", True),
            ("env", "The environment to ship from.", False),
        ],
        """\
Ship my changes from {env} to {to} in Pawabase.

1. create_snapshot on {to} first, so there's a way back.
2. promote_environment with dry_run true and walk me through the plan: what's new, what
   changes and which tables get new columns.
3. Only when I say go, run it with dry_run false and confirm set to {to}.
4. Afterwards, get_overview on {to} and list_errors to check nothing broke.""",
    ),
]
BY_NAME = {prompt.name: prompt for prompt in PROMPTS}


class Prompts:
    """The prompts a session offers."""

    def listing(self) -> list[dict[str, Any]]:
        return [prompt.view() for prompt in PROMPTS]

    def get(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name not in BY_NAME:
            raise KeyError(name)
        return BY_NAME[name].render(arguments)
