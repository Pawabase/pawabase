"""The builder in Studio: start a conversation, send messages, decide on changes waiting for a yes, undo a change."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field
from sillo import HttpContext, Router
from sillo.exceptions import HTTPException

from pawabase_server.builder import agent as builder
from pawabase_server.builder import runner
from pawabase_server.db.models import BuilderSession
from pawabase_server.projects import quotas
from pawabase_server.routes.common import MANAGE, actor, audit, get_environment

if TYPE_CHECKING:
    from pawabase_server.platform import Platform


class MessageBody(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    mode: Literal["ask", "auto", "plan"] = "ask"


class DecideBody(BaseModel):
    #: batch id -> approved; a waiting batch left out is declined
    decisions: dict[str, bool] = Field(default_factory=dict)
    note: str = Field(default="", max_length=1000)
    #: switch mode as the run carries on (``auto`` to stop asking)
    mode: Literal["ask", "auto", "plan"] | None = None


def _refuse(error: runner.BuilderError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=error.message)


def register(r: Router, platform: Platform) -> None:
    base = "/envs/{env}/builder"

    async def session_or_404(env: str, session_id: str) -> BuilderSession:
        row = await BuilderSession.get_or_none(env=env, id=session_id)
        if row is None:
            raise HTTPException(status_code=404, detail="no such conversation")
        return row

    @r.get(
        base,
        auth=MANAGE,
        tags=["builder"],
        summary="Whether the builder is on, and recent conversations",
    )
    async def overview(ctx: HttpContext, env: str):
        await get_environment(env)
        rows = await BuilderSession.filter(env=env).order_by("-updated_at").limit(30)
        return {
            "available": builder.available(platform),
            # Not open to people yet (PAWABASE_BUILDER_ENABLED is off): Studio says it is still in development.
            "in_development": not platform.settings.builder_enabled,
            # What the project's plan allows: {included, allowed (None: no limit), used, left} this month.
            "plan": await quotas.builder_usage(await platform.state(env)),
            "data": [
                {
                    k: v
                    for k, v in runner.view(row).items()
                    if k in ("id", "title", "mode", "status", "updated_at")
                }
                for row in rows
            ],
        }

    @r.post(
        f"{base}/sessions",
        auth=MANAGE,
        tags=["builder"],
        request_model=MessageBody,
        summary="Start a conversation",
    )
    async def start(ctx: HttpContext, env: str, body: MessageBody):
        await get_environment(env)
        if not builder.available(platform):
            raise HTTPException(status_code=503, detail=builder.unavailable_reason(platform))
        state = await platform.state(env)
        counted = await quotas.use_builder_message(state)
        row = await BuilderSession.create(
            env=env, mode=body.mode, actor=str(actor(ctx) or ""), charged=counted
        )
        try:
            row = await runner.send(platform, row, body.message, body.mode)
        except runner.BuilderError as error:
            await quotas.return_builder_message(state, counted)
            raise _refuse(error) from error
        await audit(ctx, "builder.started", env=env, target=row.id)
        return runner.view(row)

    @r.get(
        f"{base}/sessions/{{session_id}}", auth=MANAGE, tags=["builder"], summary="One conversation"
    )
    async def show(ctx: HttpContext, env: str, session_id: str):
        return runner.view(await session_or_404(env, session_id))

    @r.delete(
        f"{base}/sessions/{{session_id}}",
        auth=MANAGE,
        tags=["builder"],
        summary="Forget a conversation (its changes stay)",
    )
    async def forget(ctx: HttpContext, env: str, session_id: str):
        row = await session_or_404(env, session_id)
        await row.delete()
        return {"deleted": True}

    @r.post(
        f"{base}/sessions/{{session_id}}/messages",
        auth=MANAGE,
        tags=["builder"],
        request_model=MessageBody,
        summary="Send the next message",
    )
    async def message(ctx: HttpContext, env: str, session_id: str, body: MessageBody):
        row = await session_or_404(env, session_id)
        state = await platform.state(env)
        counted = await quotas.use_builder_message(state)
        # Remembered on the conversation, so the run can give it back if it fails.
        row.charged = counted
        await row.save(update_fields=["charged", "updated_at"])
        try:
            return runner.view(await runner.send(platform, row, body.message, body.mode))
        except runner.BuilderError as error:
            await quotas.return_builder_message(state, counted)
            raise _refuse(error) from error

    @r.post(
        f"{base}/sessions/{{session_id}}/decide",
        auth=MANAGE,
        tags=["builder"],
        request_model=DecideBody,
        summary="Approve or decline the changes waiting for a yes",
    )
    async def decide(ctx: HttpContext, env: str, session_id: str, body: DecideBody):
        try:
            row = await runner.decide(
                platform,
                await session_or_404(env, session_id),
                body.decisions,
                note=body.note,
                mode=body.mode,
            )
        except runner.BuilderError as error:
            raise _refuse(error) from error
        return runner.view(row)

    @r.post(
        f"{base}/sessions/{{session_id}}/changes/{{change_id}}/undo",
        auth=MANAGE,
        tags=["builder"],
        summary="Put one change back as it was",
    )
    async def undo(ctx: HttpContext, env: str, session_id: str, change_id: str):
        row = await session_or_404(env, session_id)
        try:
            result = await runner.undo(platform, row, change_id)
        except runner.BuilderError as error:
            raise _refuse(error) from error
        if not result["ok"]:
            raise HTTPException(
                status_code=409, detail=result.get("error") or "It couldn't be undone."
            )
        return runner.view(await BuilderSession.get(id=row.id))
