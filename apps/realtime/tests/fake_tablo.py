"""A stand-in for tablo: the routes realtime calls, over rows in memory, with the real policy engine deciding what REST shows."""

from __future__ import annotations

import json
from typing import Any

import httpx
import jwt
from gatekit import Principal, policy_auth
from gatekit.testing import SECRET
from gatekit.policy.engine import PolicyEngine

OPERATORS = {"eq": lambda a, b: a == b, "neq": lambda a, b: a != b, "gt": lambda a, b: a > b, "lt": lambda a, b: a < b}


class FakeTablo:
    def __init__(self) -> None:
        self.definitions: dict[str, dict[str, Any]] = {}
        self.rows: dict[str, dict[str, dict[str, Any]]] = {}
        self.schemas: list[dict[str, Any]] = []
        self.requests: list[httpx.Request] = []
        self.down = False

    def define(self, definition: dict[str, Any]) -> None:
        self.definitions[definition["name"]] = definition
        self.rows.setdefault(definition["name"], {})

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            return httpx.Response(503)
        parts = request.url.path.strip("/").split("/")
        if parts[0] == "platform":
            assert request.headers["apikey"] == SECRET
            if parts[-1] == "resources":
                return httpx.Response(200, json={"data": list(self.definitions.values())})
            if parts[-1] == "schemas":
                return httpx.Response(200, json={"data": self.schemas})
            return httpx.Response(200, json=self._page(list(self.rows[parts[5]].values()), request))
        return await self._list(parts[-1], request)

    def _page(self, rows: list[dict[str, Any]], request: httpx.Request) -> dict[str, Any]:
        query = request.url.params
        for key, raw in query.items():
            if key.startswith("filter["):
                name, (op, _, value) = key[7:-1], raw.partition(".")
                wanted = {"true": True, "false": False}.get(value, value)
                rows = [r for r in rows if OPERATORS[op](r.get(name), wanted)]
        for part in reversed([p for p in query.get("sort", "").split(",") if p]):
            name = part.lstrip("-")
            rows = sorted(rows, key=lambda r: (r.get(name) is None, r.get(name)), reverse=part.startswith("-"))
        page, per_page = int(query.get("page", 1)), int(query.get("per_page", 20))
        return {"data": rows[(page - 1) * per_page : page * per_page], "page": page, "per_page": per_page, "total": len(rows)}

    async def _list(self, name: str, request: httpx.Request) -> httpx.Response:
        definition = self.definitions[name]
        bearer = request.headers.get("authorization", "")[7:]
        auth = policy_auth(Principal("user", jwt.decode(bearer, options={"verify_signature": False})) if bearer else None)
        service = request.headers["apikey"] == SECRET
        context = {"auth": auth, "credential": {"is_service": service}, "record": None, "input": None}
        engine = PolicyEngine()
        plan = engine.plan(definition["operations"]["list"]["policy"], context)
        if not plan.allowed:
            return httpx.Response(403, json={"detail": "refused"})
        rows = [r for r in self.rows[name].values() if all(r.get(k) == v for k, v in plan.filters.items())]
        body = self._page(rows, request)
        if plan.residual is not None:
            body["data"] = [r for r in body["data"] if await engine.row_allowed(plan, {**context, "record": r})]
            body["total"] = None
        hidden = {f["name"] for f in definition["fields"] if f.get("write_only")}
        wanted = {c for c in request.url.params.get("select", "").split(",") if c}
        body["data"] = [{k: v for k, v in r.items() if k not in hidden and (not wanted or k in wanted | {"id"})} for r in body["data"]]
        return httpx.Response(200, content=json.dumps(body, default=str))
