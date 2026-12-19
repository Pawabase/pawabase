"""Queues, jobs, failed jobs and workers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, no_content
from sillo.exceptions import HTTPException
from tortoise.functions import Count

from hustl.container import PLATFORM_QUEUES, Hustl
from hustl.jobs.models import FailedJobRecord, JobRun, WorkerHeartbeat
from hustl.platform.http import (
    MANAGE,
    MANAGE_KEYS_OUTSIDE_ENV,
    audit,
    dump,
    page_params,
)


class ReplayBody(BaseModel):
    """Which recorded jobs to queue again: named ids, or every job matching a filter (failed by default)."""

    ids: list[str] = Field(default_factory=list, max_length=500)
    status: str = "failed"
    queue: str | None = None
    job: str | None = None
    since_minutes: int | None = Field(default=None, ge=1)
    limit: int = Field(default=200, ge=1, le=1000)
    dry_run: bool = False


def register(r: Router, platform: Hustl) -> None:
    base = "/envs/{env}"

    @r.get(f"{base}/queues", auth=MANAGE, tags=["queues"], summary="Queues with depth and job counts")
    async def queues(ctx: HttpContext, env: str):
        rows = await JobRun.filter(env=env).group_by("queue", "status").annotate(n=Count("id")).values("queue", "status", "n")
        counts: dict[str, dict[str, int]] = {}
        for row in rows:
            counts.setdefault(row["queue"], {})[row["status"]] = row["n"]
        names = sorted(set(PLATFORM_QUEUES) | set(counts))
        result = []
        for name in names:
            size = await platform.queue.size(name)
            in_flight = await platform.queue.in_flight(name)
            result.append({"name": name, "platform": name in PLATFORM_QUEUES, "depth": size, "in_flight": in_flight, "jobs": counts.get(name, {})})
        return {"data": result, "backend": type(platform.queue).__name__}

    @r.get(f"{base}/jobs", auth=MANAGE, tags=["queues"], summary="Jobs, newest first")
    async def jobs(ctx: HttpContext, env: str):
        limit, offset = page_params(ctx)
        query = JobRun.filter(env=env)
        for field in ("queue", "status", "job", "source"):
            if ctx.query_params.get(field):
                query = query.filter(**{field: ctx.query_params[field]})
        return {"data": [dump(job) for job in await query.order_by("-created_at").offset(offset).limit(limit)]}

    @r.get(f"{base}/jobs/{{job_id}}", auth=MANAGE, tags=["queues"], summary="One job")
    async def job(ctx: HttpContext, env: str, job_id: str):
        found = await JobRun.get_or_none(id=job_id, env=env)
        if found is None:
            raise HTTPException(status_code=404, detail="no such job")
        failure = await FailedJobRecord.filter(job_id=job_id).first()
        return {**dump(found), "failure": dump(failure) if failure else None}

    async def replay_one(env: str, found: JobRun, source: str) -> tuple[str | None, str | None]:
        from hustl.jobs.registry import JOBS

        job_class = JOBS.get(found.job)
        if job_class is None or not isinstance(found.payload, dict) or found.payload.get("truncated"):
            return None, "its payload was not kept in full"
        new_id = await platform.dispatch(job_class, env=env, queue=found.queue, target=found.target, source=source, **found.payload)
        return new_id, None

    @r.post(f"{base}/jobs/{{job_id}}/retry", auth=MANAGE, tags=["queues"], summary="Queue a job again from its record")
    async def retry(ctx: HttpContext, env: str, job_id: str):
        found = await JobRun.get_or_none(id=job_id, env=env)
        if found is None:
            raise HTTPException(status_code=404, detail="no such job")
        new_id, why = await replay_one(env, found, "retry")
        if new_id is None:
            raise HTTPException(status_code=409, detail=f"this job cannot be retried: {why}")
        await audit(ctx, "job.retried", env=env, target=job_id, details={"new_job": new_id})
        return {"job_id": new_id}

    @r.post(f"{base}/jobs/replay", auth=MANAGE, tags=["queues"], request_model=ReplayBody, summary="Queue many recorded jobs again")
    async def replay(ctx: HttpContext, env: str, payload: ReplayBody):
        query = JobRun.filter(env=env)
        if payload.ids:
            query = query.filter(id__in=payload.ids)
        else:
            query = query.filter(status=payload.status)
            if payload.queue:
                query = query.filter(queue=payload.queue)
            if payload.job:
                query = query.filter(job=payload.job)
            if payload.since_minutes:
                query = query.filter(created_at__gte=datetime.now(UTC) - timedelta(minutes=payload.since_minutes))
        matched = await query.order_by("created_at").limit(payload.limit)
        queued: list[str] = []
        skipped: list[dict[str, str]] = []
        for found in matched:
            if payload.dry_run:
                ok = isinstance(found.payload, dict) and not found.payload.get("truncated")
                (queued if ok else skipped).append(found.id if ok else {"job": found.id, "why": "its payload was not kept in full"})
                continue
            new_id, why = await replay_one(env, found, "replay")
            if new_id:
                queued.append(new_id)
            else:
                skipped.append({"job": found.id, "why": why or "not replayable"})
        if queued and not payload.dry_run:
            await audit(ctx, "job.replayed", env=env, target="jobs", details={"count": len(queued), "status": payload.status if not payload.ids else "ids"})
        return {"matched": len(matched), "queued": len(queued), "skipped": skipped[:50], "dry_run": payload.dry_run}

    @r.delete(f"{base}/failed-jobs/{{job_id}}", auth=MANAGE, tags=["queues"], summary="Dismiss a permanently failed job")
    async def dismiss_failed(ctx: HttpContext, env: str, job_id: str):
        found = await JobRun.get_or_none(id=job_id, env=env)
        if found is None:
            raise HTTPException(status_code=404, detail="no such job")
        await FailedJobRecord.filter(job_id=job_id).delete()
        return no_content()

    @r.get(f"{base}/failed-jobs", auth=MANAGE, tags=["queues"], summary="Permanently failed jobs")
    async def failed_jobs(ctx: HttpContext, env: str):
        limit, offset = page_params(ctx)
        ids = await JobRun.filter(env=env, status="failed").values_list("id", flat=True)
        rows = await FailedJobRecord.filter(job_id__in=list(ids)).order_by("-id").offset(offset).limit(limit)
        return {"data": [dump(row) for row in rows]}

    @r.get("/workers", auth=MANAGE_KEYS_OUTSIDE_ENV, tags=["queues"], summary="Workers and schedulers, as last seen")
    async def workers(ctx: HttpContext):
        cutoff = datetime.now(UTC) - timedelta(seconds=45)
        rows = await WorkerHeartbeat.all()
        data = []
        for row in rows:
            item = dump(row)
            item["alive"] = row.status == "running" and row.last_seen is not None and row.last_seen >= cutoff
            data.append(item)
        inline = platform.app.state.get("inline_worker") if platform.app is not None else None
        if inline is not None:
            data.append({
                "name": "inline (api process)", "kind": "worker", "status": "running", "alive": True,
                "queues": inline.worker.queues, "processed": inline.worker._jobs_processed, "concurrency": inline.worker.concurrency,
            })
        return {"data": data}
