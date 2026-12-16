"""The builder in Studio: start a conversation, send messages, decide on changes waiting for a yes, undo a change."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field
from sillo import HttpContext, Router
from sillo.exceptions import HTTPException

from pawabase_server.builder import agent as builder
from pawabase_server.builder import runner
from pawabase_server.builder import tasks as pawa_tasks
from pawabase_server.db.models import BuilderSession, PawaTask, PawaTaskRun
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


class TaskBody(BaseModel):
    """A Pawa task, as made or changed in Studio (or by Pawa itself). Only the keys given change on an update."""

    name: str | None = Field(default=None, max_length=80)
    instructions: str | None = Field(default=None, max_length=8000)
    how: Literal["schedule", "loop"] | None = None
    cron: str | None = None
    timezone: str | None = None
    every_minutes: int | None = None
    until: str | None = Field(default=None, max_length=2000)
    max_rounds: int | None = None
    mode: Literal["ask", "auto"] | None = None
    enabled: bool | None = None
    #: on a loop switched back on: start again from round one
    restart: bool = False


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

    # ── tasks: instructions Pawa carries out on its own ─────────────────────

    async def task_or_404(env: str, name: str) -> PawaTask:
        row = await PawaTask.get_or_none(env=env, name=name)
        if row is None:
            raise HTTPException(status_code=404, detail="no such task")
        return row

    def given(body: TaskBody) -> dict:
        return body.model_dump(exclude_none=True)

    @r.get(f"{base}/tasks", auth=MANAGE, tags=["builder"], summary="Pawa's tasks, each with its latest run")
    async def tasks(ctx: HttpContext, env: str):
        await get_environment(env)
        out = []
        for task in await PawaTask.filter(env=env).order_by("name"):
            last = await PawaTaskRun.filter(task=task).order_by("-id").first()
            out.append({**pawa_tasks.view(task), "last_run": pawa_tasks.view_run(last) if last else None})
        return {"data": out, "max": platform.settings.pawa_tasks_max}

    @r.post(f"{base}/tasks", auth=MANAGE, tags=["builder"], request_model=TaskBody, summary="Give Pawa a task")
    async def create_task(ctx: HttpContext, env: str, body: TaskBody):
        await get_environment(env)
        try:
            task = await pawa_tasks.create(platform, env, given(body), actor=str(actor(ctx) or ""))
        except pawa_tasks.TaskError as error:
            raise HTTPException(status_code=error.status, detail=error.message) from error
        await audit(ctx, "pawa.task_created", env=env, target=task.name)
        return pawa_tasks.view(task)

    @r.get(f"{base}/tasks/{{name}}", auth=MANAGE, tags=["builder"], summary="One task and its recent runs")
    async def task(ctx: HttpContext, env: str, name: str):
        row = await task_or_404(env, name)
        runs = await PawaTaskRun.filter(task=row).order_by("-id").limit(50)
        return {**pawa_tasks.view(row), "runs": [pawa_tasks.view_run(run) for run in runs]}

    @r.patch(f"{base}/tasks/{{name}}", auth=MANAGE, tags=["builder"], request_model=TaskBody, summary="Change a task, or switch it off or on")
    async def change_task(ctx: HttpContext, env: str, name: str, body: TaskBody):
        row = await task_or_404(env, name)
        if row.state in ("queued", "running"):
            raise HTTPException(status_code=409, detail="Wait for the run in progress to finish.")
        try:
            row = await pawa_tasks.update(row, given(body))
        except pawa_tasks.TaskError as error:
            raise HTTPException(status_code=error.status, detail=error.message) from error
        await audit(ctx, "pawa.task_changed", env=env, target=row.name)
        return pawa_tasks.view(row)

    @r.delete(f"{base}/tasks/{{name}}", auth=MANAGE, tags=["builder"], summary="Remove a task (its runs' conversations stay)")
    async def remove_task(ctx: HttpContext, env: str, name: str):
        row = await task_or_404(env, name)
        await row.delete()
        await audit(ctx, "pawa.task_removed", env=env, target=name)
        return {"deleted": True}

    @r.post(f"{base}/tasks/{{name}}/run", auth=MANAGE, tags=["builder"], summary="Run a task now, out of its schedule")
    async def run_task(ctx: HttpContext, env: str, name: str):
        row = await task_or_404(env, name)
        if not row.enabled:
            raise HTTPException(status_code=409, detail="Switch the task on first.")
        if not await PawaTask.filter(id=row.id, state="idle").update(state="queued"):
            raise HTTPException(status_code=409, detail="It is already running.")
        from pawabase_server.automation.jobs.agents import RunPawaTaskJob

        job_id = await platform.dispatch(RunPawaTaskJob, env=env, target=row.name, source="studio", task=row.id)
        await audit(ctx, "pawa.task_run", env=env, target=row.name)
        return {"queued": True, "job_id": job_id}
