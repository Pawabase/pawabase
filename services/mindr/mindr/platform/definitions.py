"""CRUD for the definition kinds mindr owns: connections, knowledge bases and agents.

Each kind gets the same five routes under ``/platform/v1/envs/{env}/<kind>``: list, create, get, replace, delete.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Literal

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException
from vetto.engine import PolicyEngine, PolicyError

from mindr.agents.models import Agent
from mindr.agents.tools import NOTION_ACTIONS, TABLE_ACTIONS
from mindr.agents.tools.code import CODE_PROVIDERS
from mindr.connections.models import Connection
from mindr.connections.reach import KEYLESS_SEARCH, MCP_AUTH, SEARCH_PROVIDERS
from mindr.container import Mindr
from mindr.gateway.models import AiModel, AiProvider
from mindr.gateway.providers import IMAGE_KINDS
from mindr.knowledge import service as knowledge
from mindr.knowledge.models import KnowledgeBase, KnowledgeDocument
from mindr.platform.manage import MANAGE, changed, dump, get_environment

NAME_PATTERN = r"^[a-z][a-z0-9_-]{0,62}$"


def _invalid(message: str) -> HTTPException:
    return HTTPException(status_code=422, detail=message)


def _check_policy_ref(engine: PolicyEngine, ref: Any, where: str) -> None:
    if ref is None:
        return
    try:
        engine.resolve_ref(ref)
    except PolicyError as exc:
        raise _invalid(f"{where}: {exc}") from exc


class AgentBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    description: str = ""
    model: str = Field(min_length=1)
    instructions: str = Field(default="", max_length=50_000)
    tools: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    knowledge: list[str] = Field(default_factory=list)
    policy: Any = "service"
    run_as: Literal["caller", "service"] = "caller"
    approval_policy: Any = None
    limits: dict[str, Any] = Field(default_factory=dict)
    params: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class KnowledgeBaseBody(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,59}$")
    description: str = ""
    embedding_model: str = Field(min_length=1)
    policy: Any = "service"
    chunk_size: int = Field(default=1200, ge=200, le=8000)
    chunk_overlap: int = Field(default=150, ge=0, le=2000)


class AgentConnectionBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    description: str = ""
    kind: Literal["web_search", "notion", "mcp"]
    config: dict[str, Any] = Field(default_factory=dict)
    secret: str = Field(default="", max_length=128)
    enabled: bool = True


async def _check_tool(platform, env, state, engine, spec: dict[str, Any], where: str, model_kind: str = "") -> None:
    kind = spec.get("kind")
    if spec.get("approval") not in (None, "auto", "ask"):
        raise _invalid(f"{where}: approval must be auto or ask")
    _check_policy_ref(engine, spec.get("policy"), f"{where} policy")
    if kind == "table":
        tables = await state.tables()
        if spec.get("resource") not in tables.resources:
            raise _invalid(f"{where}: no table {spec.get('resource')!r}")
        unknown = set(spec.get("actions") or []) - set(TABLE_ACTIONS)
        if unknown:
            raise _invalid(f"{where}: a table can't {', '.join(sorted(unknown))}")
    elif kind == "flow":
        if spec.get("flow") not in await state.flows():
            raise _invalid(f"{where}: no flow {spec.get('flow')!r}")
    elif kind == "web_search" and spec.get("provider") in ("model", "duckduckgo"):
        pass
    elif kind in ("web_search", "notion", "mcp"):
        connection = await Connection.get_or_none(env=env, name=spec.get("connection"))
        if connection is None:
            raise _invalid(f"{where}: no connection {spec.get('connection')!r}")
        if connection.kind != kind:
            raise _invalid(f"{where}: {connection.name} is a {connection.kind} connection, not {kind}")
        unknown = set(spec.get("actions") or []) - set(NOTION_ACTIONS) if kind == "notion" else set()
        if unknown:
            raise _invalid(f"{where}: Notion can't {', '.join(sorted(unknown))}")
    elif kind == "agent":
        if not await Agent.filter(env=env, name=spec.get("agent")).exists():
            raise _invalid(f"{where}: no agent {spec.get('agent')!r}")
    elif kind == "code":
        if model_kind not in CODE_PROVIDERS:
            raise _invalid(f"{where}: running code needs an Anthropic or Google model; this agent's model can't")
    elif kind == "image":
        provider = await AiProvider.get_or_none(env=env, name=spec.get("provider"))
        if provider is None:
            raise _invalid(f"{where}: no provider {spec.get('provider')!r}")
        if provider.kind not in IMAGE_KINDS:
            raise _invalid(f"{where}: images can be made with an OpenAI or Google Gemini provider")
        if not str(spec.get("model") or "").strip():
            raise _invalid(f"{where}: name the image model, such as gpt-image-1")
    elif kind == "x_search":
        found = await AiModel.filter(env=env, alias=spec.get("model"), kind="chat").select_related("provider").first()
        if found is None or found.provider.kind != "xai":
            raise _invalid(f"{where}: searching X needs an xAI model; add one under Models")
    elif kind not in ("web_fetch", "tool_search"):
        raise _invalid(f"{where}: unknown tool kind {kind!r}")


async def validate_agent(platform, env, body: AgentBody) -> dict[str, Any]:
    state = await platform.state(env)
    chat = await AiModel.filter(env=env, alias=body.model, kind="chat").select_related("provider").first()
    if chat is None:
        raise _invalid(f"no chat model {body.model!r}")
    _check_policy_ref(state.engine, body.policy, "policy")
    _check_policy_ref(state.engine, body.approval_policy, "approval_policy")
    for index, spec in enumerate(body.tools):
        await _check_tool(platform, env, state, state.engine, spec, f"tool {index + 1}", chat.provider.kind)
    known = {b.name for b in await KnowledgeBase.filter(env=env)}
    missing = sorted(set(body.knowledge) - known)
    if missing:
        raise _invalid(f"no knowledge base {missing[0]!r}")
    for key in ("max_steps", "max_seconds", "max_tokens"):
        value = body.limits.get(key)
        if value is not None and (not isinstance(value, int) or value < 1):
            raise _invalid(f"{key} must be a whole number above zero")
    return body.model_dump()


async def validate_knowledge_base(platform, env, body: KnowledgeBaseBody) -> dict[str, Any]:
    state = await platform.state(env)
    if not await AiModel.filter(env=env, alias=body.embedding_model, kind="embedding").exists():
        raise _invalid(f"no embedding model {body.embedding_model!r}")
    _check_policy_ref(state.engine, body.policy, "policy")
    if body.chunk_overlap >= body.chunk_size:
        raise _invalid("chunk_overlap must be smaller than chunk_size")
    existing = await KnowledgeBase.get_or_none(env=env, name=body.name)
    if existing is not None and existing.embedding_model != body.embedding_model and await KnowledgeDocument.filter(env=env, knowledge_base=body.name).exists():
        raise _invalid("this base's documents were embedded with another model; make a new base to change it")
    return body.model_dump()


async def validate_connection(platform, env, body: AgentConnectionBody) -> dict[str, Any]:
    if body.kind == "web_search" and body.config.get("provider") not in SEARCH_PROVIDERS:
        raise _invalid(f"choose a search provider: {', '.join(SEARCH_PROVIDERS)}")
    keyless = body.kind == "web_search" and body.config.get("provider") in KEYLESS_SEARCH
    if body.kind in ("web_search", "notion") and not body.secret and not keyless:
        raise _invalid("name the secret that holds its key")
    if body.kind == "mcp" and not str(body.config.get("url", "")).startswith(("http://", "https://")):
        raise _invalid("an MCP connection needs the server's http or https address")
    auth = body.config.get("auth")
    if auth is not None and auth not in MCP_AUTH:
        raise _invalid(f"auth must be one of {', '.join(MCP_AUTH)}")
    if auth == "basic" and not str(body.config.get("username") or "").strip():
        raise _invalid("signing in with a key and an email needs the email, as username")
    if auth == "header" and not str(body.config.get("header") or "").strip():
        raise _invalid("name the header the key goes in")
    if auth == "url" and ("{key}" not in str(body.config.get("url", "")) or not body.secret):
        raise _invalid("a key in the address needs {key} in the address and the secret that holds it")
    return body.model_dump()


async def forget_knowledge_base(platform, env, item: KnowledgeBase) -> None:
    await knowledge.forget_base(platform, env, item)


KINDS: list[dict[str, Any]] = [
    {"path": "connections", "model": Connection, "body": AgentConnectionBody, "validate": validate_connection},
    {"path": "knowledge-bases", "model": KnowledgeBase, "body": KnowledgeBaseBody, "validate": validate_knowledge_base, "on_delete": forget_knowledge_base},
    {"path": "agents", "model": Agent, "body": AgentBody, "validate": validate_agent},
]


def _register(r: Router, platform: Mindr, kind: dict[str, Any]) -> None:
    path = kind["path"]
    model = kind["model"]
    body_model = kind["body"]
    view: Callable[[Any], dict[str, Any]] = kind.get("view", dump)
    validate: Callable[..., Awaitable[dict[str, Any]]] = kind["validate"]
    tag = path.replace("-", " ")
    base = f"/envs/{{env}}/{path}"

    async def lookup(env: str, key: str):
        item = await model.get_or_none(env=env, name=key)
        if item is None:
            raise HTTPException(status_code=404, detail=f"no {path[:-1]} {key!r}")
        return item

    async def list_items(ctx: HttpContext, env: str):
        await get_environment(env)
        return {"data": [view(item) for item in await model.filter(env=env)]}

    async def create_item(ctx: HttpContext, env: str, payload):
        await get_environment(env)
        data = await validate(platform, env, payload)
        if await model.filter(env=env, name=data["name"]).exists():
            raise HTTPException(status_code=409, detail=f"{path[:-1]} already exists")
        item = await model.create(env=env, **data)
        await changed(ctx, env, f"{path}.created", item.name)
        return created(view(item))

    async def get_item(ctx: HttpContext, env: str, key: str):
        await get_environment(env)
        return view(await lookup(env, key))

    async def replace_item(ctx: HttpContext, env: str, key: str, payload):
        await get_environment(env)
        item = await lookup(env, key)
        data = await validate(platform, env, payload)
        for field, value in data.items():
            setattr(item, field, value)
        await item.save()
        await changed(ctx, env, f"{path}.updated", key)
        return view(item)

    async def delete_item(ctx: HttpContext, env: str, key: str):
        await get_environment(env)
        item = await lookup(env, key)
        if kind.get("on_delete"):
            await kind["on_delete"](platform, env, item)
        await item.delete()
        await changed(ctx, env, f"{path}.deleted", key)
        return no_content()

    r.get(base, handler=list_items, auth=MANAGE, tags=[tag], name=f"{path}.list", summary=f"List {tag}")
    r.post(base, handler=create_item, auth=MANAGE, tags=[tag], name=f"{path}.create", request_model=body_model, summary=f"Create {tag[:-1]}")
    r.get(f"{base}/{{key}}", handler=get_item, auth=MANAGE, tags=[tag], name=f"{path}.get", summary=f"Get {tag[:-1]}")
    r.put(f"{base}/{{key}}", handler=replace_item, auth=MANAGE, tags=[tag], name=f"{path}.replace", request_model=body_model, summary=f"Replace {tag[:-1]}")
    r.delete(f"{base}/{{key}}", handler=delete_item, auth=MANAGE, tags=[tag], name=f"{path}.delete", summary=f"Delete {tag[:-1]}")


def register(r: Router, platform: Mindr) -> None:
    for kind in KINDS:
        _register(r, platform, kind)
