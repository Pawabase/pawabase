"""Drive every documented operation once, so the contract generator has real responses to learn from.

Not collected by a normal ``pytest`` run (the name does not start with ``test_``).  Run it with the traffic recorder::

    PAWABASE_TRAFFIC_OUT=/tmp/traffic.jsonl PYTHONPATH=scripts \
        python -m pytest -p traffic_recorder tests/platform/contract_exerciser.py

then ``PAWABASE_TRAFFIC=/tmp/traffic.jsonl python scripts/build_api_contracts.py``.  The app is a throwaway SQLite one, so destructive
operations are safe; they run last.  Path parameters are discovered from list endpoints (and created through ``POST`` when a list is empty).
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

import pytest

from pawabase_server.apidocs.examples import example_for, resolve

ENV = "development"
PLATFORM_PREFIXES = ("/platform/", "/admin/", "/internal/")
SKIP = re.compile(r"/(stream|ws|sse|subscribe)\b|/websocket|/logout-all$")
DESTRUCTIVE = re.compile(
    r"(/envs/\{env\}$|/restore$|/wipe|/reset$|/purge|/auth/v1/logout|/auth/v1/user$)"
)
ID_KEYS = ("id", "name", "key", "slug", "key_id", "user_id", "version")
ORDER = {"post": 0, "get": 1, "put": 2, "patch": 3, "delete": 4}
PARAM = re.compile(r"\{([^}/]+)\}")


E = "/platform/v1/envs/{env}"
NOOP_FLOW = {
    "nodes": [
        {
            "id": "start",
            "data": {"block": "trigger.http", "config": {"method": "POST", "path": "/ping"}},
            "position": {"x": 0, "y": 0},
        },
        {
            "id": "reply",
            "data": {"block": "response.return", "config": {"body": {"ok": True}}},
            "position": {"x": 200, "y": 0},
        },
    ],
    "edges": [{"id": "start-reply", "source": "start", "target": "reply"}],
}
#: Bodies for operations whose models need domain knowledge a schema cannot give (a flow's nodes, a cron, an alarm's metric).
BODIES: dict[str, Any] = {
    "POST /auth/v1/token": {
        "grant_type": "password",
        "email": "ada@example.com",
        "password": "correct-horse-battery-staple",
    },
    "POST /auth/v1/signup": {
        "email": "grace@example.com",
        "password": "correct-horse-battery-staple",
        "name": "Grace Hopper",
    },
    f"POST {E}/policies": {
        "name": "staff_only",
        "description": "Only signed-in staff",
        "condition": {"eq": ["$auth.role", "staff"]},
    },
    f"POST {E}/routes": {
        "method": "POST",
        "path": "/ping",
        "handler": "ping",
        "policy": "public",
        "name": "Ping",
    },
    f"POST {E}/flows": {"name": "ping", "description": "Answers ok", "definition": NOOP_FLOW},
    f"POST {E}/subscriptions": {
        "name": "on_post",
        "event": "posts.created",
        "target_type": "flow",
        "target": "ping",
    },
    f"POST {E}/schedules": {
        "name": "nightly",
        "cron": "0 3 * * *",
        "target_type": "flow",
        "target": "ping",
    },
    f"POST {E}/dashboards": {
        "name": "overview",
        "title": "Overview",
        "definition": {"pages": [{"id": "main", "title": "Main", "widgets": []}]},
    },
    f"POST {E}/snapshots": {
        "name": "before-launch",
        "note": "Taken before launch",
        "include": ["definitions"],
    },
    f"POST {E}/alarms": {
        "name": "errors",
        "metric": "errors_5xx",
        "comparison": "gt",
        "threshold": 5,
        "window_minutes": 5,
        "recipients": ["ops@example.com"],
    },
    f"POST {E}/domains": {"hostname": "api.example.com"},
    f"POST {E}/firewall": {
        "name": "block-bad-bots",
        "action": "block",
        "conditions": [{"field": "user_agent", "op": "contains", "value": "badbot"}],
    },
    f"POST {E}/firewall-bans": {
        "ip": "203.0.113.7",
        "reason": "Credential stuffing",
        "seconds": 3600,
    },
    f"POST {E}/versions": {"from_env": "development", "name": "v2", "notes": "Second API version"},
    f"POST {E}/secrets": {
        "name": "STRIPE_KEY",
        "value": "sk_test_example",
        "description": "Stripe test key",
    },
    f"POST {E}/webhooks": {
        "name": "notify",
        "url": "https://example.com/hooks/pawabase",
        "events": ["posts.created"],
    },
    f"POST {E}/inbound-hooks": {
        "name": "stripe",
        "slug": "stripe",
        "target_type": "flow",
        "target": "ping",
    },
    f"POST {E}/mail-templates": {
        "name": "welcome",
        "subject": "Welcome",
        "body": "<p>Hello {{ name }}</p>",
    },
    f"POST {E}/buckets": {
        "name": "avatars",
        "public": False,
        "max_bytes": 5242880,
        "accepts": ["image/*"],
    },
}


def operations(document: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    found = []
    for path, item in document["paths"].items():
        for method in ("post", "get", "put", "patch", "delete"):
            operation = item.get(method)
            if operation:
                found.append((method, path, operation))
    found.sort(
        key=lambda op: (
            bool(DESTRUCTIVE.search(op[1])) and op[0] in ("delete", "post"),
            ORDER[op[0]],
            op[1].count("/"),
        )
    )
    return found


class Driver:
    def __init__(self, api: Any, document: dict[str, Any]) -> None:
        self.api = api
        self.document = document
        self.values: dict[str, str | None] = {}
        self.listed: dict[str, list[Any]] = {}
        self.user: dict[str, str] | None = None

    def headers(self, path: str) -> dict[str, str]:
        if path.startswith(PLATFORM_PREFIXES):
            return self.api.studio.headers()
        return self.user or self.api.context_headers(ENV)

    async def sign_in(self) -> None:
        """A real account, so the signed-in operations have someone to act for."""
        anon = self.api.context_headers(ENV)
        body = {"email": "ada@example.com", "password": "correct-horse-battery-staple"}
        signup = await self.api.http.post("/auth/v1/signup", json=body, headers=anon)
        self.record("post", "/auth/v1/signup", None, body, signup)
        if signup.status_code >= 300:
            login = await self.api.http.post(
                "/auth/v1/token", params={"grant_type": "password"}, json=body, headers=anon
            )
            signup = login
        token = (signup.json() or {}).get("access_token") if signup.status_code < 300 else None
        if token:
            self.user = {**anon, "Authorization": f"Bearer {token}"}

    async def call(
        self, method: str, path: str, *, body: Any = None, params: dict[str, Any] | None = None
    ):
        kwargs: dict[str, Any] = {"headers": self.headers(path)}
        if body is not None:
            kwargs["json"] = body
        if params:
            kwargs["params"] = params
        try:
            response = await self.api.http.request(method.upper(), path, **kwargs)
        except Exception:
            return None
        self.record(method, path, params, body, response)
        return response

    @staticmethod
    def record(method: str, path: str, params: Any, body: Any, response: Any) -> None:
        out = os.environ.get("PAWABASE_TRAFFIC_OUT")
        if not out:
            return
        entry = {
            "method": method.upper(),
            "path": path,
            "query": json.dumps(params or {}),
            "ctype": "application/json" if body is not None else "",
            "req": json.dumps(body) if body is not None else "",
            "status": response.status_code,
            "rtype": response.headers.get("content-type", ""),
            "resp": response.text[:40000],
        }
        with open(out, "a") as handle:
            handle.write(json.dumps(entry) + "\n")

    def body_for(self, operation: dict[str, Any], key: str = "") -> Any:
        if key in BODIES:
            return BODIES[key]
        request = operation.get("requestBody")
        media = ((request or {}).get("content") or {}).get("application/json")
        if not media:
            return None
        schema = media.get("schema") or {}
        value = example_for(self.document, schema, required_only=True)
        if value in (None, {}) and resolve(self.document, schema).get("properties"):
            value = example_for(self.document, schema)
        return {} if value is None else value

    def query_for(self, operation: dict[str, Any]) -> dict[str, Any]:
        params: dict[str, Any] = {}
        for parameter in operation.get("parameters", []):
            if parameter.get("in") == "query" and parameter.get("required"):
                params[parameter["name"]] = example_for(
                    self.document, parameter.get("schema") or {}, parameter["name"]
                )
        return params

    async def resolve_path(self, template: str) -> str | None:
        """*template* with every parameter replaced by a real value, found parent by parent.

        A value is remembered per position in the path (``/buckets/{bucket}``), not per parameter name: ``{name}`` means a different thing
        under ``/resources`` than under ``/flows``.
        """
        parts = template.split("/")
        built: list[str] = []
        for part in parts:
            match = PARAM.fullmatch(part)
            if not match:
                built.append(part)
                continue
            name = match.group(1)
            if name in ("env", "environment"):
                built.append(ENV)
                continue
            key = "/".join(built) + "/" + part
            if key not in self.values:
                self.values[key] = await self.discover("/".join(built), name)
            if self.values[key] is None:
                return None
            built.append(str(self.values[key]))
        return "/".join(built)

    async def discover(self, parent: str, name: str) -> str | None:
        """A real value for the parameter *name* that follows the concrete path *parent*, from its list endpoint."""
        if parent not in self.listed:
            response = await self.call("get", parent)
            items: list[Any] = []
            if response is not None and response.status_code < 300:
                try:
                    data = response.json()
                except ValueError:
                    data = None
                if isinstance(data, dict):
                    data = (
                        data.get("data")
                        if isinstance(data.get("data"), list)
                        else next((v for v in data.values() if isinstance(v, list)), [])
                    )
                items = data if isinstance(data, list) else []
            if not items:
                created = await self.create(parent)
                if created:
                    items = [created]
            self.listed[parent] = items
        by_id = name == "id" or name.endswith("_id")
        order = (
            (name, "id", "name", "key", "slug") if by_id else (name, "name", "key", "slug", "id")
        )
        for item in self.listed[parent]:
            if isinstance(item, dict):
                for key in order:
                    if item.get(key) not in (None, ""):
                        return str(item[key])
            elif isinstance(item, str):
                return item
        return None

    async def create(self, concrete: str) -> Any:
        """Create one thing under *concrete* (a list path with its own parameters filled in)."""
        for method, template, operation in operations(self.document):
            if method != "post" or "{" in template.split("/")[-1]:
                continue
            if self.match_template(template, concrete):
                response = await self.call(
                    "post", concrete, body=self.body_for(operation, f"POST {template}")
                )
                if response is not None and response.status_code < 300:
                    try:
                        return response.json()
                    except ValueError:
                        return None
        return None

    @staticmethod
    def match_template(template: str, concrete: str) -> bool:
        pattern = (
            "^"
            + PARAM.sub("[^/]+", re.escape(template).replace("\\{", "{").replace("\\}", "}"))
            + "$"
        )
        return re.match(pattern, concrete) is not None

    async def run(self) -> int:
        count = 0
        await self.sign_in()
        for method, template, operation in operations(self.document):
            if SKIP.search(template):
                continue
            path = await self.resolve_path(template)
            if path is None:
                continue
            body = (
                self.body_for(operation, f"{method.upper()} {template}")
                if method in ("post", "put", "patch")
                else None
            )
            await self.call(method, path, body=body, params=self.query_for(operation))
            count += 1
        return count


@pytest.fixture
async def seeded(api):
    from tests.platform.test_data_plane import COMMENTS, POSTS

    base = f"/platform/v1/envs/{ENV}"
    for resource in (POSTS, COMMENTS):
        await api.studio.post(f"{base}/resources", json=resource)
        await api.studio.post(f"{base}/resources/{resource['name']}/migrate")
    return api


async def test_exercise_every_operation(seeded):
    api = seeded
    document = json.loads(api.app.build_openapi())
    driver = Driver(api, document)
    assert await driver.run() > 100
