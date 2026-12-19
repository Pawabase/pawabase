"""CRUD for hustl's definitions (routes, flows, subscriptions, webhooks, inbound hooks, schedules).

Each kind gets the same five routes under ``/platform/v1/envs/{env}/<kind>``: list, create, get, replace, delete.
"""

from __future__ import annotations

import re
import secrets as token_source
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, field_validator
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException
from vetto.engine import PolicyEngine, PolicyError, validate_condition

from hustl.container import Hustl
from hustl.endpoints.compile import shadows_resource
from hustl.endpoints.models import RouteDef
from hustl.events.models import EventSubscription
from hustl.flows import validate_flow
from hustl.flows.models import Flow
from hustl.hooks.models import InboundHook, WebhookEndpoint
from hustl.platform import limits as quotas
from hustl.platform.http import MANAGE, NAME_PATTERN, changed, dump
from hustl.platform.ids import is_ulid
from hustl.platform.schemas import SchemaError, validate_fields
from hustl.schedules.models import Schedule

ROUTE_PATH = re.compile(r"^(/[A-Za-z0-9_.\-]+|/\{[A-Za-z_][A-Za-z0-9_]*(:path)?\})+$")


def _invalid(message: str) -> HTTPException:
    return HTTPException(status_code=422, detail=message)


class RouteBody(BaseModel):
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "POST"
    path: str
    name: str = ""
    description: str = ""
    policy: Any = None
    input_fields: list[dict[str, Any]] | None = None
    input_schema: str | None = None
    response_schema: str | None = None
    transformer: Any = None
    handler_type: Literal["flow", "function"] = "flow"
    handler: str = Field(min_length=1)
    rate_limit: dict[str, int] = Field(default_factory=dict)
    cache_ttl: int = Field(default=0, ge=0, le=86400)
    tags: list[str] = Field(default_factory=list)
    enabled: bool = True


class FlowBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    description: str = ""
    definition: dict[str, Any]
    enabled: bool = True
    timeout: float = Field(default=60.0, gt=0, le=900)
    record_runs: bool = True
    tags: list[Annotated[str, Field(min_length=1, max_length=32)]] = Field(default_factory=list, max_length=20)

    @field_validator("tags")
    @classmethod
    def _tidy_tags(cls, value: list[str]) -> list[str]:
        tidy = [tag.strip().lower() for tag in value if tag.strip()]
        return list(dict.fromkeys(tidy))


class SubscriptionBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    description: str = ""
    event: str = Field(min_length=1, max_length=128)
    target_type: Literal["flow", "function", "realtime"]
    target: str = ""
    condition: Any = None
    enabled: bool = True


class WebhookBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    description: str = ""
    url: str = Field(pattern=r"^https?://")
    events: list[str] = Field(default_factory=lambda: ["*"])
    headers: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    max_attempts: int = Field(default=5, ge=1, le=10)
    secret: str | None = Field(default=None, min_length=16)


class InboundHookBody(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    name: str = ""
    description: str = ""
    verification: Literal["none", "hmac-sha256", "hmac-sha512", "hmac-sha256-ts", "pawabase", "token"] = "hmac-sha256"
    signature_header: str = "x-signature"
    target_type: Literal["event", "flow"] = "event"
    target: str = Field(min_length=1)
    enabled: bool = True
    secret: str | None = Field(default=None, min_length=16)


class ScheduleBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    description: str = ""
    cron: str | None = None
    interval_seconds: int | None = Field(default=None, ge=10)
    target_type: Literal["flow", "function", "event"]
    target: str = Field(min_length=1)
    payload: Any = None
    enabled: bool = True
    timezone: str | None = None
    overlap: Literal["allow", "skip"] = "allow"
    catch_up: bool = False


def _check_policy_ref(engine: PolicyEngine, ref: Any, where: str) -> None:
    if ref is None:
        return
    try:
        engine.resolve_ref(ref)
    except PolicyError as exc:
        raise _invalid(f"{where}: {exc}") from exc


async def validate_route(platform, env, body: RouteBody) -> dict[str, Any]:
    if not ROUTE_PATH.match(body.path):
        raise _invalid("path must look like /orders/{id}/pay")
    state = await platform.state(env)
    _check_policy_ref(state.engine, body.policy, "policy")
    if body.input_fields:
        try:
            validate_fields(body.input_fields)
        except SchemaError as exc:
            raise _invalid(f"input_fields: {exc}") from exc
    for label, schema in (("input_schema", body.input_schema), ("response_schema", body.response_schema)):
        if schema and schema not in state.schemas:
            raise _invalid(f"{label}: no schema {schema!r}")
    if shadows_resource(body.path, state.resources):
        raise _invalid("the path would shadow a resource's own routes (/<resource> or /<resource>/{id})")
    return body.model_dump()


async def validate_flow_body(platform, env, body: FlowBody) -> dict[str, Any]:
    problems = validate_flow(body.definition)
    if problems:
        raise HTTPException(status_code=422, detail={"message": "the flow cannot run", "problems": problems})
    return body.model_dump()


async def validate_subscription(platform, env, body: SubscriptionBody) -> dict[str, Any]:
    if body.condition is not None:
        try:
            validate_condition(body.condition)
        except PolicyError as exc:
            raise _invalid(f"condition: {exc}") from exc
    if body.target_type in ("flow", "function") and not body.target:
        raise _invalid("target names the flow or function")
    return body.model_dump()


async def validate_webhook(platform, env, body: WebhookBody) -> dict[str, Any]:
    data = body.model_dump(exclude={"secret"})
    secret = body.secret or f"whsec_{token_source.token_urlsafe(24)}"
    data["secret_ciphertext"] = platform.box.seal(secret, env)
    data["_reveal"] = {"secret": secret} if body.secret is None else {}
    return data


async def validate_inbound(platform, env, body: InboundHookBody) -> dict[str, Any]:
    data = body.model_dump(exclude={"secret"})
    data["name"] = body.name or body.slug
    data["_reveal"] = {}
    if body.verification != "none":
        secret = body.secret or token_source.token_urlsafe(24)
        data["secret_ciphertext"] = platform.box.seal(secret, env)
        if body.secret is None:
            data["_reveal"] = {"secret": secret}
    return data


async def validate_schedule(platform, env, body: ScheduleBody) -> dict[str, Any]:
    if bool(body.cron) == bool(body.interval_seconds):
        raise _invalid("give exactly one of cron or interval_seconds")
    if body.cron:
        from sillo.work.scheduler import CronTrigger

        try:
            CronTrigger(body.cron, timezone=body.timezone or None)
        except Exception as exc:
            raise _invalid(f"cron: {exc}") from exc
    elif body.timezone:
        raise _invalid("timezone applies to a cron schedule")
    return body.model_dump()


def secret_free(item: Any) -> dict[str, Any]:
    return dump(item, exclude=("secret_ciphertext",))


KINDS: list[dict[str, Any]] = [
    {"path": "routes", "model": RouteDef, "body": RouteBody, "validate": validate_route, "key": "id"},
    {"path": "flows", "model": Flow, "body": FlowBody, "validate": validate_flow_body},
    {"path": "subscriptions", "model": EventSubscription, "body": SubscriptionBody, "validate": validate_subscription},
    {"path": "webhooks", "model": WebhookEndpoint, "body": WebhookBody, "validate": validate_webhook, "view": secret_free, "limit": "max_webhooks"},
    {"path": "inbound-hooks", "model": InboundHook, "body": InboundHookBody, "validate": validate_inbound, "view": secret_free, "key": "slug", "limit": "max_inbound_hooks"},
    {"path": "schedules", "model": Schedule, "body": ScheduleBody, "validate": validate_schedule, "limit": "max_scheduled_jobs"},
]


def _register(r: Router, platform: Hustl, kind: dict[str, Any]) -> None:
    path = kind["path"]
    model = kind["model"]
    body_model = kind["body"]
    key_field = kind.get("key", "name")
    view: Callable[[Any], dict[str, Any]] = kind.get("view", dump)
    validate: Callable[..., Awaitable[dict[str, Any]]] = kind["validate"]
    tag = path.replace("-", " ")
    base = f"/envs/{{env}}/{path}"

    async def lookup(env: str, key: str):
        value: Any = key
        if key_field == "id":
            if not is_ulid(key):
                raise HTTPException(status_code=404, detail="not found")
            value = key.upper()
        item = await model.get_or_none(env=env, **{key_field: value})
        if item is None:
            raise HTTPException(status_code=404, detail=f"no {path[:-1]} {key!r}")
        return item

    async def list_items(ctx: HttpContext, env: str):
        await platform.state(env)
        items = await model.filter(env=env)
        return {"data": [view(item) for item in items]}

    async def create_item(ctx: HttpContext, env: str, payload: body_model):
        await platform.state(env)
        data = await validate(platform, env, payload)
        reveal = data.pop("_reveal", {})
        natural = (
            {"slug": data["slug"]}
            if key_field == "slug"
            else ({"method": data["method"], "path": data["path"]} if model is RouteDef else {"name": data["name"]})
        )
        if await model.filter(env=env, **natural).exists():
            raise HTTPException(status_code=409, detail=f"{path[:-1]} already exists")
        if kind.get("limit"):
            await quotas.check_count(await platform.state(env), kind["limit"], model)
        item = await model.create(env=env, **data)
        await changed(ctx, env, f"{path}.created", str(getattr(item, key_field)))
        return created({**view(item), **reveal})

    async def get_item(ctx: HttpContext, env: str, key: str):
        await platform.state(env)
        return view(await lookup(env, key))

    async def replace_item(ctx: HttpContext, env: str, key: str, payload: body_model):
        await platform.state(env)
        item = await lookup(env, key)
        data = await validate(platform, env, payload)
        reveal = data.pop("_reveal", {})
        if model in (WebhookEndpoint, InboundHook) and getattr(payload, "secret", None) is None:
            data.pop("secret_ciphertext", None)
            reveal = {}
        for field, value in data.items():
            setattr(item, field, value)
        await item.save()
        await changed(ctx, env, f"{path}.updated", key)
        return {**view(item), **reveal}

    async def delete_item(ctx: HttpContext, env: str, key: str):
        await platform.state(env)
        item = await lookup(env, key)
        await item.delete()
        await changed(ctx, env, f"{path}.deleted", key)
        return no_content()

    r.get(base, handler=list_items, auth=MANAGE, tags=[tag], name=f"{path}.list", summary=f"List {tag}")
    r.post(base, handler=create_item, auth=MANAGE, tags=[tag], name=f"{path}.create", request_model=body_model, summary=f"Create {tag[:-1]}")
    r.get(f"{base}/{{key}}", handler=get_item, auth=MANAGE, tags=[tag], name=f"{path}.get", summary=f"Get {tag[:-1]}")
    r.put(f"{base}/{{key}}", handler=replace_item, auth=MANAGE, tags=[tag], name=f"{path}.replace", request_model=body_model, summary=f"Replace {tag[:-1]}")
    r.delete(f"{base}/{{key}}", handler=delete_item, auth=MANAGE, tags=[tag], name=f"{path}.delete", summary=f"Delete {tag[:-1]}")


def register(r: Router, platform: Hustl) -> None:
    for kind in KINDS:
        _register(r, platform, kind)
