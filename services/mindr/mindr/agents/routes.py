"""``/ai/v1/agents`` and ``/ai/v1/knowledge``: agents and knowledge bases for your app.

Who may run an agent or search a base is its policy, servers only by default. An agent running as its caller holds its tools
to that person's rules, so it can only ever reach what they could reach themselves.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from gatekit import policy_context as build_policy_context
from gatekit import principal_of, require_context
from pydantic import BaseModel, Field, ValidationError
from sillo import HttpContext
from sillo import json as json_response
from sillo.responses import StreamingResponse

from mindr.agents import engine
from mindr.agents.models import Agent, AgentRun
from mindr.agents.tools import Caller
from mindr.knowledge import service as knowledge
from mindr.knowledge.intake import add_from_request
from mindr.knowledge.models import KnowledgeDocument

logger = logging.getLogger(__name__)


class AgentRunBody(BaseModel):
    input: str = Field(min_length=1, max_length=200_000)
    thread: str | None = None
    stream: bool = False
    background: bool = False


class AgentDecideBody(BaseModel):
    decisions: dict[str, bool] = Field(default_factory=dict)
    approve: bool | None = None


class KnowledgeSearchBody(BaseModel):
    query: str = Field(min_length=1, max_length=8000)
    limit: int = Field(default=5, ge=1, le=20)


class Refused(Exception):
    def __init__(self, status: int, message: str, code: str = "error") -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


def _error(status: int, message: str, code: str = "error") -> Any:
    kind = "invalid_request_error" if status < 500 else "api_error"
    return json_response(
        {"error": {"message": message, "type": kind, "code": code}}, status_code=status
    )


def _public_event(event: dict[str, Any], full: bool) -> dict[str, Any]:
    if full:
        return event
    if event.get("run"):
        return {**event, "run": {k: v for k, v in event["run"].items() if k != "steps"}}
    return {k: event.get(k) for k in ("type", "name", "ok", "text") if k in event}


def _handled(handler: Any) -> Any:
    """Refusals in the same shape as the rest of ``/ai/v1``."""

    async def wrapper(ctx: HttpContext, **params: Any) -> Any:
        try:
            return await handler(ctx, **params)
        except (Refused, engine.AgentError, knowledge.KnowledgeError) as error:
            return _error(error.status, error.message, getattr(error, "code", "error"))
        except ValidationError as error:
            return _error(422, str(error.errors()[0].get("msg", "invalid request")), "bad_request")

    wrapper.__name__ = handler.__name__
    wrapper.__doc__ = handler.__doc__
    return wrapper


def add_routes(router: Any, platform: Any) -> None:
    """Onto the one ``/ai/v1`` router: a second router with the same prefix would never be reached."""

    async def caller_of(ctx: HttpContext) -> tuple[Any, Caller, dict[str, Any]]:
        context = require_context(ctx)
        state = await platform.state(context.env)
        policy = build_policy_context(ctx)
        # The person's token goes along to the services the agent's tools call while this request lasts.
        header = ctx.headers.get("authorization", "") if principal_of(ctx) is not None else ""
        token = header[7:] if header.lower().startswith("bearer ") else ""
        return state, Caller(auth=policy["auth"], credential=policy["credential"], token=token), policy

    async def allowed(state: Any, reference: Any, policy: dict[str, Any], what: str) -> None:
        decision = await state.engine.check(reference or "service", policy)
        if decision:
            return
        if not policy["auth"]["authenticated"] and not policy["credential"].get("is_service"):
            raise Refused(401, f"sign in to use {what}", "unauthenticated")
        raise Refused(403, decision.reason or f"you may not use {what}", "forbidden")

    async def my_run(state: Any, caller: Caller, run_id: str) -> AgentRun:
        run = await AgentRun.get_or_none(id=run_id, env=state.env_name)
        mine = run is not None and (
            caller.is_service or (caller.user_id and run.actor == caller.user_id)
        )
        if not mine:
            raise Refused(404, "no such run", "not_found")
        return run

    @router.get("/agents", summary="Agents this caller may run")
    @_handled
    async def list_agents(ctx: HttpContext):
        """The enabled agents this caller's rules let them run."""
        state, _, policy = await caller_of(ctx)
        out = []
        for agent in await Agent.filter(env=state.env_name, enabled=True):
            if await state.engine.check(agent.policy or "service", policy):
                out.append({"name": agent.name, "description": agent.description})
        return {"data": out}

    @router.post("/agents/{name}/runs", summary="Run an agent")
    @_handled
    async def run_agent(ctx: HttpContext, name: str):
        """Send ``input``, and ``thread`` to carry on a conversation. With ``stream``, each step arrives as a server-sent event. With ``background``, poll the run or start a flow from ``agent.run.finished``."""
        state, caller, policy = await caller_of(ctx)
        body = AgentRunBody(**json.loads(await ctx.body or b"{}"))
        agent = await engine.agent_named(state, name)
        await allowed(state, agent.policy, policy, name)
        if not body.stream:
            run = await engine.start(
                platform,
                state,
                agent,
                body.input,
                caller=caller,
                thread=body.thread,
                background=body.background,
            )
            return json_response(engine.view(run, full=caller.is_service), status_code=201)
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

        async def work() -> None:
            try:
                await engine.start(
                    platform,
                    state,
                    agent,
                    body.input,
                    caller=caller,
                    thread=body.thread,
                    on_event=queue.put,
                )
            except (engine.AgentError, knowledge.KnowledgeError) as error:
                await queue.put({"type": "error", "message": error.message})
            except Exception:
                logger.exception("a streamed agent run stopped unexpectedly")
                await queue.put({"type": "error", "message": "The run stopped unexpectedly."})
            finally:
                await queue.put(None)

        async def events() -> AsyncIterator[bytes]:
            task = asyncio.create_task(work())
            try:
                while (event := await queue.get()) is not None:
                    yield f"data: {json.dumps(_public_event(event, caller.is_service), default=str)}\n\n".encode()
                yield b"data: [DONE]\n\n"
            finally:
                # Whoever was listening may have left. The run finishes anyway, and is on record.
                task.add_done_callback(lambda _: None)

        return StreamingResponse(
            events(),
            headers={"cache-control": "no-cache", "x-accel-buffering": "no"},
            content_type="text/event-stream",
        )

    @router.get("/agent-runs/{run_id}", summary="One of your runs")
    @_handled
    async def get_run(ctx: HttpContext, run_id: str):
        """Its status and answer, and what it's waiting on if it stopped to ask."""
        state, caller, _ = await caller_of(ctx)
        return engine.view(await my_run(state, caller, run_id), full=caller.is_service)

    @router.post(
        "/agent-runs/{run_id}/decide", summary="Approve or decline what a run is waiting on"
    )
    @_handled
    async def decide_run(ctx: HttpContext, run_id: str):
        """Whoever started a run can decide it, and so can anyone the agent's approval policy allows."""
        state, caller, policy = await caller_of(ctx)
        run = await AgentRun.get_or_none(id=run_id, env=state.env_name)
        if run is None:
            raise Refused(404, "no such run", "not_found")
        agent = await engine.agent_named(state, run.agent)
        mine = caller.is_service or (caller.user_id and run.actor == caller.user_id)
        if not mine and not (
            agent.approval_policy is not None
            and await state.engine.check(agent.approval_policy, policy)
        ):
            raise Refused(403, "you can't decide this run", "forbidden")
        body = AgentDecideBody(**json.loads(await ctx.body or b"{}"))
        run = await engine.decide(
            platform,
            state,
            run,
            agent,
            body.decisions,
            approve_rest=body.approve,
            by=caller.user_id or "service",
        )
        return engine.view(run, full=caller.is_service)

    @router.post("/knowledge/{name}/search", summary="Search a knowledge base")
    @_handled
    async def search(ctx: HttpContext, name: str):
        """By meaning and by words together. Documents kept private to someone else are left out."""
        state, caller, policy = await caller_of(ctx)
        base = await knowledge.find(state, name)
        await allowed(state, base.policy, policy, name)
        body = KnowledgeSearchBody(**json.loads(await ctx.body or b"{}"))
        return {
            "data": await knowledge.search(
                platform,
                state.env_name,
                base,
                body.query,
                limit=body.limit,
                owner=None if caller.is_service else caller.user_id,
            )
        }

    @router.post("/knowledge/{name}/documents", summary="Add a document")
    @_handled
    async def add_document(ctx: HttpContext, name: str):
        """A server can add to the shared base, or for one user with ``owner_id``. A signed-in user adds documents only they can find."""
        state, caller, policy = await caller_of(ctx)
        base = await knowledge.find(state, name)
        await allowed(state, base.policy, policy, name)
        if not caller.is_service and not caller.user_id:
            raise Refused(401, "sign in to add documents", "unauthenticated")
        document = await add_from_request(
            platform,
            state.env_name,
            base,
            ctx,
            owner_id=None if caller.is_service else caller.user_id,
            created_by=caller.user_id or "service",
        )
        return json_response(
            {"id": document.id, "status": document.status, "title": document.title}, status_code=201
        )

    @router.get("/knowledge/{name}/documents/{document_id}", summary="How a document is getting on")
    @_handled
    async def document_status(ctx: HttpContext, name: str, document_id: str):
        """Whether it's ready to search, and why not if it failed."""
        state, caller, _ = await caller_of(ctx)
        document = await KnowledgeDocument.get_or_none(
            id=document_id, env=state.env_name, knowledge_base=name
        )
        if document is None or not (
            caller.is_service or not document.owner_id or document.owner_id == caller.user_id
        ):
            raise Refused(404, "no such document", "not_found")
        return {
            "id": document.id,
            "status": document.status,
            "error": document.error,
            "chunks": document.chunks,
            "title": document.title,
        }
