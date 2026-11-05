"""Managing what agents do: the tools on offer, test runs, the record of runs, documents in knowledge bases, and connections."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from pawabase_server.ai.agents import connections, engine, knowledge
from pawabase_server.ai.agents.connections import ToolFailure
from pawabase_server.ai.agents.documents import DocumentError, extract
from pawabase_server.ai.agents.tools import Caller
from pawabase_server.db.models import Agent, AgentRun, Connection, KnowledgeBase, KnowledgeDocument
from pawabase_server.platform import Platform
from pawabase_server.routes.common import MANAGE, actor, audit, dump, get_environment, page_params

MAX_UPLOAD = 20 * 1024 * 1024
HIDDEN_DOCUMENT_FIELDS = ("content", "content_hash")


class AgentRunBody(BaseModel):
    input: str = Field(min_length=1, max_length=200_000)
    thread: str | None = None
    #: Don't wait for it: the run carries on in the background.
    background: bool = False


class AgentDecideBody(BaseModel):
    #: A decision per waiting call, by its id.
    decisions: dict[str, bool] = Field(default_factory=dict)
    #: What to do with any call not named.
    approve: bool | None = None
    background: bool = False


class KnowledgeSearchBody(BaseModel):
    query: str = Field(min_length=1, max_length=8000)
    limit: int = Field(default=5, ge=1, le=20)


class TextDocument(BaseModel):
    title: str = ""
    #: What identifies it, so adding it again replaces it.
    source: str = Field(default="", max_length=1000)
    text: str | None = None
    #: A web page to read instead of sending text.
    url: str | None = None
    #: Set, only this user's searches find it.
    owner_id: str = ""


def _caller(ctx: HttpContext) -> Caller:
    return Caller(
        auth={"user_id": actor(ctx) or "", "authenticated": False},
        credential={"is_service": True, "role": "service", "scopes": []},
    )


def _document(item: KnowledgeDocument) -> dict[str, Any]:
    return {k: v for k, v in dump(item).items() if k not in HIDDEN_DOCUMENT_FIELDS}


async def add_from_request(
    platform: Platform,
    env: str,
    base: KnowledgeBase,
    ctx: HttpContext,
    *,
    owner_id: str | None,
    created_by: str,
) -> KnowledgeDocument:
    """A document from a file upload, a page's address or plain text. *owner_id* set means it isn't the sender's to choose."""
    if ctx.headers.get("content-type", "").startswith("multipart/form-data"):
        files = await ctx.files
        upload = files.get("file") or next(iter(files.values()), None)
        if upload is None:
            raise knowledge.KnowledgeError(400, "send the file in a 'file' form field")
        data = await upload.read()
        if len(data) > MAX_UPLOAD:
            raise knowledge.KnowledgeError(
                413, f"a file can be at most {MAX_UPLOAD // (1024 * 1024)} MB"
            )
        name = upload.filename or "document"
        try:
            text = extract(data, filename=name, content_type=upload.content_type or "")
        except DocumentError as error:
            raise knowledge.KnowledgeError(422, str(error)) from error
        return await knowledge.add_document(
            platform,
            env,
            base,
            text=text,
            title=name,
            source="upload",
            source_ref=name,
            owner_id=owner_id or "",
            created_by=created_by,
        )
    body = TextDocument(**(await ctx.json))
    owner = owner_id if owner_id is not None else body.owner_id
    if body.url:
        try:
            page = await connections.read_page(platform, body.url)
        except ToolFailure as error:
            raise knowledge.KnowledgeError(422, str(error)) from error
        return await knowledge.add_document(
            platform,
            env,
            base,
            text=page["content"],
            title=body.title or page["title"] or body.url,
            source="url",
            source_ref=body.source or body.url,
            owner_id=owner,
            created_by=created_by,
        )
    return await knowledge.add_document(
        platform,
        env,
        base,
        text=body.text or "",
        title=body.title,
        source="text",
        source_ref=body.source,
        owner_id=owner,
        created_by=created_by,
    )


def register(r: Router, platform: Platform) -> None:
    base = "/envs/{env}"

    def refused(error: Exception) -> HTTPException:
        return HTTPException(
            status_code=getattr(error, "status", 422), detail=getattr(error, "message", str(error))
        )

    @r.get(
        f"{base}/agent-tools", auth=MANAGE, tags=["agents"], summary="What an agent can be given"
    )
    async def tool_catalog(ctx: HttpContext, env: str):
        """Everything this environment can offer an agent, for building one: tables, flows, connections, knowledge bases and other agents."""
        state = await platform.state(env)
        environment = state.environment
        return {
            "tables": [
                {
                    "name": name,
                    "description": item.description,
                    "operations": [
                        op for op, s in (item.operations or {}).items() if s and s.get("enabled")
                    ],
                }
                for name, item in state.resources.items()
                if "knowledge" not in (item.tags or [])
            ],
            "flows": [
                {"name": name, "description": item.description}
                for name, item in state.flows.items()
            ],
            "connections": [
                {
                    "name": c.name,
                    "kind": c.kind,
                    "enabled": c.enabled,
                    "secret_set": bool(state.secret_values.get(c.secret)),
                    # Which app it is and where it lives, for its mark; the key is in a secret, never here.
                    "config": {
                        k: v for k, v in (c.config or {}).items() if k in ("app", "url", "provider")
                    },
                }
                for c in await Connection.filter(environment_id=environment.id)
            ],
            "knowledge_bases": [
                {"name": b.name, "description": b.description}
                for b in await KnowledgeBase.filter(environment_id=environment.id)
            ],
            "agents": [
                {"name": a.name, "description": a.description}
                for a in await Agent.filter(environment_id=environment.id)
            ],
        }

    @r.post(
        f"{base}/agents/{{name}}/runs",
        auth=MANAGE,
        tags=["agents"],
        request_model=AgentRunBody,
        summary="Run an agent",
    )
    async def run_agent(ctx: HttpContext, env: str, name: str, body: AgentRunBody):
        """Runs it with full trust, as a test from Studio or a job for your server. Its answer is in the response unless you ask for ``background``."""
        state = await platform.state(env)
        try:
            run = await engine.start(
                platform,
                state,
                await engine.agent_named(state, name),
                body.input,
                caller=_caller(ctx),
                thread=body.thread,
                source="studio",
                background=body.background,
            )
        except engine.AgentError as error:
            raise refused(error) from error
        return created(engine.view(run))

    @r.get(f"{base}/agent-runs", auth=MANAGE, tags=["agents"], summary="Recent agent runs")
    async def list_runs(ctx: HttpContext, env: str):
        """Newest first. Filter with ``agent``, ``status`` and ``thread``."""
        limit, offset = page_params(ctx)
        query = AgentRun.filter(env=env)
        for param, column in (("agent", "agent"), ("status", "status"), ("thread", "thread_id")):
            if ctx.query_params.get(param):
                query = query.filter(**{column: ctx.query_params[param]})
        rows = await query.order_by("-id").offset(offset).limit(limit)
        return {
            "data": [{k: v for k, v in engine.view(run).items() if k != "steps"} for run in rows]
        }

    async def one_run(env: str, run_id: str) -> AgentRun:
        run = await AgentRun.get_or_none(id=run_id, env=env)
        if run is None:
            raise HTTPException(status_code=404, detail="no such run")
        return run

    @r.get(
        f"{base}/agent-runs/{{run_id}}",
        auth=MANAGE,
        tags=["agents"],
        summary="One run, step by step",
    )
    async def get_run(ctx: HttpContext, env: str, run_id: str):
        """Every model call and tool call it made, with what went in and what came back."""
        return engine.view(await one_run(env, run_id))

    @r.post(
        f"{base}/agent-runs/{{run_id}}/decide",
        auth=MANAGE,
        tags=["agents"],
        request_model=AgentDecideBody,
        summary="Approve or decline what a run is waiting on",
    )
    async def decide_run(ctx: HttpContext, env: str, run_id: str, body: AgentDecideBody):
        """Answers the calls a run stopped to ask about, and carries it on. Any call you don't name follows ``approve``, or is declined."""
        state = await platform.state(env)
        run = await one_run(env, run_id)
        try:
            run = await engine.decide(
                platform,
                state,
                run,
                await engine.agent_named(state, run.agent),
                body.decisions,
                approve_rest=body.approve,
                by=actor(ctx) or "studio",
                background=body.background,
            )
        except engine.AgentError as error:
            raise refused(error) from error
        await audit(
            ctx,
            "agent.run.decided",
            env=env,
            target=run_id,
            details={"decisions": body.decisions, "approve": body.approve},
        )
        return engine.view(run)

    @r.delete(f"{base}/agent-runs/{{run_id}}", auth=MANAGE, tags=["agents"], summary="Delete a run")
    async def delete_run(ctx: HttpContext, env: str, run_id: str):
        """Removes the run and the conversation kept with it."""
        await (await one_run(env, run_id)).delete()
        return no_content()

    # ── knowledge ────────────────────────────────────────────────────────

    async def one_base(env: str, name: str) -> KnowledgeBase:
        try:
            return await knowledge.find(await platform.state(env), name)
        except knowledge.KnowledgeError as error:
            raise refused(error) from error

    @r.get(
        f"{base}/knowledge-bases/{{name}}/documents",
        auth=MANAGE,
        tags=["agents"],
        summary="A knowledge base's documents",
    )
    async def list_documents(ctx: HttpContext, env: str, name: str):
        """Newest first, with whether each is ready to search and why not if it failed."""
        limit, offset = page_params(ctx, maximum=200)
        rows = (
            await KnowledgeDocument.filter(env=env, knowledge_base=name)
            .order_by("-id")
            .offset(offset)
            .limit(limit)
        )
        return {"data": [_document(row) for row in rows]}

    @r.post(
        f"{base}/knowledge-bases/{{name}}/documents",
        auth=MANAGE,
        tags=["agents"],
        summary="Add a document",
    )
    async def add_document(ctx: HttpContext, env: str, name: str):
        """Send a file (PDF, Word, HTML or text) as ``file`` in a form, or JSON with ``text`` or a ``url`` to read. It's split and embedded in the background."""
        found = await one_base(env, name)
        try:
            document = await add_from_request(
                platform, env, found, ctx, owner_id=None, created_by=actor(ctx) or "studio"
            )
        except knowledge.KnowledgeError as error:
            raise refused(error) from error
        return created(_document(document))

    async def one_document(env: str, name: str, document_id: str) -> KnowledgeDocument:
        document = await KnowledgeDocument.get_or_none(id=document_id, env=env, knowledge_base=name)
        if document is None:
            raise HTTPException(status_code=404, detail="no such document")
        return document

    @r.delete(
        f"{base}/knowledge-bases/{{name}}/documents/{{document_id}}",
        auth=MANAGE,
        tags=["agents"],
        summary="Remove a document",
    )
    async def delete_document(ctx: HttpContext, env: str, name: str, document_id: str):
        """Removes it and everything searchable made from it."""
        await knowledge.delete_document(
            platform, env, await one_base(env, name), await one_document(env, name, document_id)
        )
        return no_content()

    @r.post(
        f"{base}/knowledge-bases/{{name}}/documents/{{document_id}}/reindex",
        auth=MANAGE,
        tags=["agents"],
        summary="Process a document again",
    )
    async def reindex_document(ctx: HttpContext, env: str, name: str, document_id: str):
        """Splits and embeds it again, for one that failed or after changing the base's chunk size."""
        document = await one_document(env, name, document_id)
        document.status, document.error = "pending", ""
        await document.save(update_fields=["status", "error"])
        await platform.dispatch(
            knowledge.IngestDocumentJob,
            env=env,
            target=f"{name}/{document.id}",
            source="knowledge",
            document=document.id,
        )
        return _document(document)

    @r.post(
        f"{base}/knowledge-bases/{{name}}/search",
        auth=MANAGE,
        tags=["agents"],
        request_model=KnowledgeSearchBody,
        summary="Search a knowledge base",
    )
    async def search_base(ctx: HttpContext, env: str, name: str, body: KnowledgeSearchBody):
        """What an agent would find, by meaning and by words together."""
        try:
            return {
                "data": await knowledge.search(
                    platform, env, await one_base(env, name), body.query, limit=body.limit
                )
            }
        except knowledge.KnowledgeError as error:
            raise refused(error) from error

    @r.post(
        f"{base}/knowledge-bases/{{name}}/sync",
        auth=MANAGE,
        tags=["agents"],
        summary="Bring in pages from Notion",
    )
    async def sync_base(ctx: HttpContext, env: str, name: str):
        """Send ``{"connection": "<a notion connection>"}``. Pages that haven't changed since the last time are skipped."""
        state = await platform.state(env)
        found = await one_base(env, name)
        connection = await Connection.get_or_none(
            environment_id=state.environment.id,
            name=(await ctx.json or {}).get("connection"),
            kind="notion",
        )
        if connection is None:
            raise HTTPException(status_code=422, detail="name a notion connection")
        try:
            return await knowledge.sync_notion(
                platform, env, found, connection, created_by=actor(ctx) or "studio"
            )
        except ToolFailure as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    # ── connections ──────────────────────────────────────────────────────

    @r.post(
        f"{base}/connections/{{name}}/test",
        auth=MANAGE,
        tags=["agents"],
        summary="Check a connection works",
    )
    async def test_connection(ctx: HttpContext, env: str, name: str):
        """Actually calls the service with the stored key, and says what it found or why it couldn't."""
        await get_environment(env)
        state = await platform.state(env)
        connection = await Connection.get_or_none(environment_id=state.environment.id, name=name)
        if connection is None:
            raise HTTPException(status_code=404, detail=f"no connection {name!r}")
        try:
            if connection.kind == "mcp":
                async with connections.mcp_toolset(platform, state, connection) as toolset:
                    tools = await toolset.list_tools()
                return {
                    "ok": True,
                    "tools": [{"name": t.name, "description": t.description or ""} for t in tools],
                }
            if connection.kind == "notion":
                return {
                    "ok": True,
                    "pages": len(
                        await connections.notion_search(platform, state, connection, "", 5)
                    ),
                }
            found = await connections.search_tools(state, connection)[0].function("hello")
            return {"ok": True, "results": len(found)}
        except ToolFailure as error:
            return {"ok": False, "error": str(error)}
        except (
            Exception
        ) as error:  # whatever the service or the SDK threw is the answer to "does it work"
            return {"ok": False, "error": f"{type(error).__name__}: {error}"[:300]}
