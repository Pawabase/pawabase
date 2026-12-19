"""Issues over the management API: what Studio's Activity → Issues reads and changes.

    GET    /envs/{env}/issues                                   a page of issues (status, service, q, assignee, sort, page, per_page)
    GET    /envs/{env}/issues/{id}                              one issue, its histograms and latest occurrences
    PATCH  /envs/{env}/issues/{id}                              resolve, ignore, reopen, assign or delete it
    POST   /envs/{env}/issues/bulk                              the same change for many
    GET    /envs/{env}/issues/{id}/occurrences                  occurrences, newest first (before, limit)
    GET    /envs/{env}/issues/{id}/occurrences/{occ}/trace      the whole story behind one occurrence
    GET    /envs/{env}/issue-settings                           who is emailed about new issues and regressions
    PUT    /envs/{env}/issue-settings
"""

from __future__ import annotations

from typing import Literal

from gatekit import actor, manage
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, no_content
from sillo.exceptions import HTTPException

from nesto.container import nesto_of
from nesto.observe import registry
from nesto.observe.common import audit
from nesto.observe.issues import queries, triage
from nesto.observe.issues.errors import InvalidChange, IssueNotFound
from nesto.observe.issues.sources import SOURCES

SERVICES = tuple(s.name for s in SOURCES)


class IssueChange(BaseModel):
    action: Literal["resolve", "ignore", "reopen", "assign", "delete"]
    #: ignore: for how many minutes (left out: for good).
    minutes: int | None = Field(default=None, ge=1, le=triage.MAX_IGNORE_MINUTES)
    #: assign: who (an email); empty clears it.
    assignee: str | None = Field(default=None, max_length=255)


class BulkChange(IssueChange):
    ids: list[str] = Field(min_length=1, max_length=triage.MAX_BULK)


class IssueSettingsBody(BaseModel):
    recipients: list[str] | None = Field(default=None, max_length=triage.MAX_RECIPIENTS)
    notify_new: bool | None = None
    notify_regressions: bool | None = None


def _int(ctx: HttpContext, name: str, default: int) -> int:
    raw = ctx.query_params.get(name)
    if raw in (None, ""):
        return default
    try:
        return int(raw)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=f"{name} must be a whole number") from error


async def opened(ctx: HttpContext, env: str) -> None:
    manage(ctx, env)
    await registry.known(nesto_of(ctx), env)


def register(r: Router) -> None:
    base = "/envs/{env}"

    @r.get(f"{base}/issues", tags=["issues"], summary="Failures grouped into issues")
    async def list_issues(ctx: HttpContext, env: str):
        await opened(ctx, env)
        q = ctx.query_params
        status = q.get("status", "unresolved")
        if status not in ("unresolved", "resolved", "ignored", "all"):
            raise HTTPException(status_code=422, detail="status is unresolved, resolved, ignored or all")
        service = q.get("service") or None
        if service and service not in SERVICES:
            raise HTTPException(status_code=422, detail=f"service is one of {', '.join(SERVICES)}")
        sort = q.get("sort", "last_seen")
        if sort not in queries.SORTS:
            raise HTTPException(status_code=422, detail=f"sort is one of {', '.join(queries.SORTS)}")
        return await queries.list_issues(
            env, status=None if status == "all" else status, service=service, query=(q.get("q") or "").strip() or None,
            assignee=q.get("assignee") or None, sort=sort, page=_int(ctx, "page", 1), per_page=_int(ctx, "per_page", 25),
        )

    @r.get(f"{base}/issues/{{issue_id}}", tags=["issues"], summary="One issue in full")
    async def get_issue(ctx: HttpContext, env: str, issue_id: str):
        await opened(ctx, env)
        try:
            return await queries.detail(env, issue_id)
        except IssueNotFound as error:
            raise HTTPException(status_code=404, detail="no such issue") from error

    @r.patch(f"{base}/issues/{{issue_id}}", tags=["issues"], request_model=IssueChange, summary="Resolve, ignore, reopen, assign or delete an issue")
    async def change_issue(ctx: HttpContext, env: str, issue_id: str, payload: IssueChange):
        await opened(ctx, env)
        try:
            answer = await triage.change(env, issue_id, triage.Change(payload.action, payload.minutes, payload.assignee), actor=actor(ctx))
        except IssueNotFound as error:
            raise HTTPException(status_code=404, detail="no such issue") from error
        except InvalidChange as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        await audit(ctx, f"issue.{payload.action}", env=env, target=issue_id)
        return no_content() if answer is None else answer

    @r.post(f"{base}/issues/bulk", tags=["issues"], request_model=BulkChange, summary="Change many issues at once")
    async def change_issues(ctx: HttpContext, env: str, payload: BulkChange):
        await opened(ctx, env)
        try:
            answer = await triage.bulk(env, payload.ids, triage.Change(payload.action, payload.minutes, payload.assignee), actor=actor(ctx))
        except InvalidChange as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        await audit(ctx, f"issue.bulk_{payload.action}", env=env, target=f"{answer['changed']} issues")
        return answer

    @r.get(f"{base}/issues/{{issue_id}}/occurrences", tags=["issues"], summary="An issue's occurrences, newest first")
    async def list_occurrences(ctx: HttpContext, env: str, issue_id: str):
        await opened(ctx, env)
        try:
            return await queries.occurrences(env, issue_id, before=ctx.query_params.get("before"), limit=_int(ctx, "limit", 50))
        except IssueNotFound as error:
            raise HTTPException(status_code=404, detail="no such issue") from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @r.get(f"{base}/issues/{{issue_id}}/occurrences/{{occurrence_id}}/trace", tags=["issues"],
           summary="Everything behind one occurrence: the request, jobs, flows, events, deliveries and mail")
    async def occurrence_trace(ctx: HttpContext, env: str, issue_id: str, occurrence_id: str):
        await opened(ctx, env)
        try:
            return await queries.story(nesto_of(ctx), env, issue_id, occurrence_id)
        except IssueNotFound as error:
            raise HTTPException(status_code=404, detail="that occurrence's trace is no longer kept") from error

    @r.get(f"{base}/issue-settings", tags=["issues"], summary="Who is emailed about new issues and regressions")
    async def get_issue_settings(ctx: HttpContext, env: str):
        await opened(ctx, env)
        return await triage.get_settings(env)

    @r.put(f"{base}/issue-settings", tags=["issues"], request_model=IssueSettingsBody, summary="Change who is emailed about issues")
    async def put_issue_settings(ctx: HttpContext, env: str, payload: IssueSettingsBody):
        await opened(ctx, env)
        try:
            answer = await triage.update_settings(env, payload.model_dump(exclude_unset=True))
        except InvalidChange as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        await audit(ctx, "issue.settings_updated", env=env)
        return answer
