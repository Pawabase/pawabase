"""What the service reports: the host it runs on, the projects, their resource use, error rates, failures and jobs.

Everything is read from the installation's own records (requests, jobs, flow runs, webhook deliveries, usage gauges) and from the host, on demand.
Nothing here runs in the background or writes anything. A *window* is the last N minutes; counts are over it, rates are failures over total.
"""

from __future__ import annotations

import os
import shutil
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from tortoise.functions import Avg, Count

from pawabase_server.agent.service.dataplane import DataPlane, names_for
from pawabase_server.db import tenancy
from pawabase_server.db.models import (
    AgentOperation,
    EnvironmentIndex,
    FailedJobRecord,
    FlowRun,
    JobRun,
    Project,
    ProjectDatabaseBinding,
    RequestLog,
    SessionInfo,
    UsageCounter,
    WebhookDelivery,
    WorkerHeartbeat,
)
from pawabase_server.observability.capacity import process_memory_bytes
from pawabase_server.projects import quotas
from pawabase_server.projects.quotas import STORAGE
from pawabase_server.settings import Settings

STARTED = time.time()
MAX_WINDOW = 7 * 24 * 60


def window_of(minutes: int | None) -> int:
    return max(1, min(int(minutes or 60), MAX_WINDOW))


def rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


# ── the host ─────────────────────────────────────────────────────────────


def _meminfo() -> dict[str, int]:
    out: dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, rest = line.partition(":")
            out[key] = int(rest.split()[0]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return out


def _cpu_times() -> tuple[int, int] | None:
    try:
        fields = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:]]
    except (OSError, ValueError, IndexError):
        return None
    idle = fields[3] + (fields[4] if len(fields) > 4 else 0)
    return idle, sum(fields)


async def host(settings: Settings, *, sample_seconds: float = 0.2) -> dict[str, Any]:
    """CPU, memory, disk and load of the machine (or container) this service runs on."""
    import asyncio

    first = _cpu_times()
    if first:
        await asyncio.sleep(sample_seconds)
    second = _cpu_times()
    cpu_percent = None
    if first and second and second[1] > first[1]:
        cpu_percent = round(100 * (1 - (second[0] - first[0]) / (second[1] - first[1])), 1)
    memory = _meminfo()
    total, available = memory.get("MemTotal"), memory.get("MemAvailable")
    try:
        load = [round(x, 2) for x in os.getloadavg()]
    except OSError:
        load = None
    disks = {}
    for label, path in (("root", "/"), ("storage", settings.storage_root)):
        try:
            usage = shutil.disk_usage(path)
            disks[label] = {
                "path": path,
                "total": usage.total,
                "used": usage.used,
                "free": usage.free,
                "used_fraction": rate(usage.used, usage.total),
            }
        except OSError:
            continue
    return {
        "cpus": os.cpu_count(),
        "cpu_percent": cpu_percent,
        "load": load,
        "memory": {
            "total": total,
            "available": available,
            "used_fraction": rate(total - available, total) if total and available else None,
        },
        "disks": disks,
        "process_memory": process_memory_bytes(),
        "uptime_seconds": int(time.time() - STARTED),
    }


# ── requests, errors ─────────────────────────────────────────────────────


def _since(minutes: int) -> str:
    return (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat()


async def _grouped(query: Any, key: str = "env") -> dict[str, int]:
    rows = await query.annotate(n=Count("id")).group_by(key).values(key, "n")
    return {row[key]: int(row["n"]) for row in rows}


async def request_stats(minutes: int) -> dict[str, dict[str, Any]]:
    """Per environment: requests, server errors (5xx), client errors (4xx) and average latency over the window (every platform
    database: the installation's and each project's own, db.tenancy)."""
    merged: dict[str, dict[str, Any]] = {}
    for found in await tenancy.for_each_platform(lambda: _request_stats_here(minutes)):
        merged.update(found)
    return merged


async def _request_stats_here(minutes: int) -> dict[str, dict[str, Any]]:
    since = _since(minutes)
    base = RequestLog.filter(started_at__gte=since)
    total = await _grouped(base)
    server = await _grouped(base.filter(status__gte=500))
    client = await _grouped(base.filter(status__gte=400, status__lt=500))
    latency = {
        row["env"]: row["avg"]
        for row in await base.annotate(avg=Avg("duration_ms")).group_by("env").values("env", "avg")
    }
    return {
        env: {
            "requests": n,
            "server_errors": server.get(env, 0),
            "client_errors": client.get(env, 0),
            "error_rate": rate(server.get(env, 0), n),
            "avg_ms": round(latency[env], 1) if latency.get(env) is not None else None,
        }
        for env, n in total.items()
    }


def _sum(rows: list[dict[str, Any]], *keys: str) -> dict[str, int]:
    return {k: sum(int(r.get(k) or 0) for r in rows) for k in keys}


async def errors(minutes: int, *, env: str | None = None, limit: int = 10) -> dict[str, Any]:
    """Error rates across the installation, and which routes and requests fail most (every platform database)."""
    if env:
        async with tenancy.use_env(env):
            return await _errors_here(minutes, env=env, limit=limit)
    parts = await tenancy.for_each_platform(lambda: _errors_here(minutes, env=None, limit=limit))
    total, failed = sum(p["requests"] for p in parts), sum(p["server_errors"] for p in parts)
    routes = sorted((r for p in parts for r in p["top_failing_routes"]), key=lambda r: -r["count"])[:limit]
    recent = sorted((r for p in parts for r in p["recent"]), key=lambda r: str(r.get("started_at") or ""), reverse=True)[:limit]
    return {"window_minutes": minutes, "requests": total, "server_errors": failed, "error_rate": rate(failed, total),
            "top_failing_routes": routes, "recent": recent}


async def _errors_here(minutes: int, *, env: str | None, limit: int) -> dict[str, Any]:
    since = _since(minutes)
    base = RequestLog.filter(started_at__gte=since)
    if env:
        base = base.filter(env=env)
    total = await base.count()
    failed = await base.filter(status__gte=500).count()
    rows = (
        await base.filter(status__gte=500)
        .annotate(n=Count("id"))
        .group_by("env", "route", "status")
        .order_by("-n")
        .limit(limit)
        .values("env", "route", "status", "n")
    )
    recent = (
        await base.filter(status__gte=500)
        .order_by("-id")
        .limit(limit)
        .values("request_id", "env", "method", "route", "status", "error", "started_at")
    )
    return {
        "window_minutes": minutes,
        "requests": total,
        "server_errors": failed,
        "error_rate": rate(failed, total),
        "top_failing_routes": [
            {"env": r["env"], "route": r["route"], "status": r["status"], "count": int(r["n"])}
            for r in rows
        ],
        "recent": recent,
    }


# ── jobs and other failures ──────────────────────────────────────────────


async def jobs(minutes: int, *, envs: list[str] | None = None) -> dict[str, Any]:
    """Queue jobs, flow runs and webhook deliveries over the window, with what failed, plus the workers (every platform database)."""
    parts = await tenancy.for_each_platform(lambda: _jobs_here(minutes, envs=envs))
    first = parts[0]

    def add(key: str) -> dict[str, int]:
        out: dict[str, int] = {}
        for part in parts:
            for status, n in part[key]["by_status"].items():
                out[status] = out.get(status, 0) + n
        return out

    job_status, flow_status, hook_status = add("jobs"), add("flows"), add("webhooks")
    failing: dict[str, int] = {}
    for part in parts:
        for row in part["jobs"]["top_failing"]:
            failing[row["job"]] = failing.get(row["job"], 0) + row["count"]
    first["jobs"] = {
        "by_status": job_status, "total": sum(job_status.values()),
        "failure_rate": rate(job_status.get("failed", 0), sum(job_status.values())),
        "waiting_or_running": sum(p["jobs"]["waiting_or_running"] for p in parts),
        "top_failing": [{"job": j, "count": n} for j, n in sorted(failing.items(), key=lambda x: -x[1])[:10]],
    }
    first["failed_jobs_stored"] = sum(p["failed_jobs_stored"] for p in parts)
    first["flows"] = {"by_status": flow_status, "failure_rate": rate(flow_status.get("failed", 0), sum(flow_status.values()))}
    first["webhooks"] = {"by_status": hook_status, "failure_rate": rate(hook_status.get("failed", 0), sum(hook_status.values()))}
    return first


async def _jobs_here(minutes: int, *, envs: list[str] | None = None) -> dict[str, Any]:
    since = datetime.now(UTC) - timedelta(minutes=minutes)
    job_query = JobRun.filter(created_at__gte=since)
    flow_query = FlowRun.filter(created_at__gte=since)
    hook_query = WebhookDelivery.filter(created_at__gte=since)
    if envs is not None:
        job_query, flow_query = job_query.filter(env__in=envs), flow_query.filter(env__in=envs)
        hook_query = hook_query.filter(env__in=envs)

    async def by_status(query: Any) -> dict[str, int]:
        rows = await query.annotate(n=Count("id")).group_by("status").values("status", "n")
        return {r["status"]: int(r["n"]) for r in rows}

    job_status = await by_status(job_query)
    flow_status = await by_status(flow_query)
    hook_status = await by_status(hook_query)
    failing = (
        await job_query.filter(status="failed")
        .annotate(n=Count("id"))
        .group_by("job")
        .order_by("-n")
        .limit(10)
        .values("job", "n")
    )
    workers = await WorkerHeartbeat.all()
    now = datetime.now(UTC)
    alive = [
        w
        for w in workers
        if w.last_seen and (now - w.last_seen.astimezone(UTC)).total_seconds() < 90
    ]
    unfinished = await JobRun.filter(status__in=["queued", "active", "retrying"]).count()
    return {
        "window_minutes": minutes,
        "jobs": {
            "by_status": job_status,
            "total": sum(job_status.values()),
            "failure_rate": rate(job_status.get("failed", 0), sum(job_status.values())),
            "waiting_or_running": unfinished,
            "top_failing": [{"job": r["job"], "count": int(r["n"])} for r in failing],
        },
        "failed_jobs_stored": await FailedJobRecord.all().count(),
        "flows": {
            "by_status": flow_status,
            "failure_rate": rate(flow_status.get("failed", 0), sum(flow_status.values())),
        },
        "webhooks": {
            "by_status": hook_status,
            "failure_rate": rate(hook_status.get("failed", 0), sum(hook_status.values())),
        },
        "workers": {
            "alive": len(alive),
            "known": len(workers),
            "kinds": sorted({w.kind for w in alive}),
        },
        "agent_operations": {
            "failed": await AgentOperation.filter(status="failed").count(),
            "running": await AgentOperation.filter(status="running").count(),
        },
    }


# ── projects ─────────────────────────────────────────────────────────────


async def projects(
    minutes: int, plane: DataPlane, *, ref: str | None = None
) -> list[dict[str, Any]]:
    """Each project: state, environments, database and storage use, requests and error rate, failed jobs."""
    query = Project.all()
    if ref:
        query = Project.filter(id=ref) if await Project.exists(id=ref) else Project.filter(slug=ref)
    listed = await query
    if not listed:
        return []
    ids = [p.id for p in listed]
    by_project: dict[str, list[str]] = {}
    for e in await EnvironmentIndex.filter(project_id__in=ids):  # the registry knows every project's environments, wherever they live
        by_project.setdefault(e.project_id, []).append(e.name)
    traffic = await request_stats(minutes)
    storage = {
        u.project_id: u.value
        for u in await UsageCounter.filter(project_id__in=ids, metric=STORAGE, period="")
    }
    try:
        sizes = await plane.database_sizes([names_for(i)["database"] for i in ids])
    except Exception:  # noqa: BLE001 - metrics keep working when the database server does not answer
        sizes = {}
    bindings = {b.project_id: b for b in await ProjectDatabaseBinding.filter(project_id__in=ids)}
    async def failed_here() -> dict[str, int]:
        return {
            row["env"]: int(row["n"])
            for row in await JobRun.filter(status="failed", created_at__gte=datetime.now(UTC) - timedelta(minutes=minutes))
            .annotate(n=Count("id")).group_by("env").values("env", "n")
        }

    failed_jobs: dict[str, int] = {}
    for found in await tenancy.for_each_platform(failed_here):
        failed_jobs.update(found)
    out = []
    for project in listed:
        envs = by_project.get(project.id, [])
        stats = [traffic[e] for e in envs if e in traffic]
        counts = _sum(stats, "requests", "server_errors", "client_errors")
        binding = bindings.get(project.id)
        out.append(
            {
                "id": project.id,
                "slug": project.slug,
                "name": project.name,
                "status": project.status,
                "environments": len(envs),
                "database": {
                    "status": binding.status if binding else None,
                    "bytes": sizes.get(names_for(project.id)["database"]),
                    "last_error": binding.last_error if binding else None,
                },
                "storage_bytes": int(storage.get(project.id, 0)),
                "requests": counts["requests"],
                "server_errors": counts["server_errors"],
                "client_errors": counts["client_errors"],
                "error_rate": rate(counts["server_errors"], counts["requests"]),
                "failed_jobs": sum(failed_jobs.get(e, 0) for e in envs),
                "limits": project.limits or {},
            }
        )
    return out


async def inactive(days: int, plane: DataPlane) -> list[dict[str, Any]]:
    """Ready projects with a database and no request in the last *days* days (the default project never). Request logs are kept 14 days,
    so *days* is at most 13; a project younger than *days* is left out, because no traffic yet is not the same as no traffic for a while."""
    cutoff = datetime.now(UTC) - timedelta(days=days)
    found = await projects(days * 24 * 60, plane)
    by_id = {p.id: p for p in await Project.filter(id__in=[row["id"] for row in found])}
    out = []
    for row in found:
        project = by_id.get(row["id"])
        if project is None or project.is_default or row["status"] != "ready" or row["requests"] or row["database"]["status"] is None:
            continue
        if project.created_at is None or project.created_at.astimezone(UTC) > cutoff:
            continue
        out.append({**row, "created_at": project.created_at.isoformat(timespec="seconds"), "archived": bool((project.details or {}).get("archive"))})
    return sorted(out, key=lambda r: r["created_at"])


#: Monthly counters that become billed usage, by the name the usage report gives them.
BILLED_COUNTERS = {
    "flow_runs": "flow_runs",
    "pawabase_emails": "emails",
    "realtime_messages": "realtime_messages",
}


async def usage(plane: DataPlane, *, ref: str | None = None) -> dict[str, Any]:
    """Each project's usage this month so far, for billing: requests, bytes sent, monthly active users, flow runs, emails through
    Pawabase mail and realtime messages (counts since the 1st), and stored file and database bytes (now). Read from the same counters
    the project's limits are checked against."""
    period, start = quotas.month()
    query = Project.all()
    if ref:
        query = Project.filter(id=ref) if await Project.exists(id=ref) else Project.filter(slug=ref)
    listed = await query
    ids = [p.id for p in listed]
    counters = {
        (u.project_id, u.metric): int(u.value)
        for u in await UsageCounter.filter(
            project_id__in=ids, period=period, metric__in=list(BILLED_COUNTERS)
        )
    }
    stored = {
        u.project_id: int(u.value)
        for u in await UsageCounter.filter(project_id__in=ids, metric=STORAGE, period="")
    }
    bindings = {b.project_id: b for b in await ProjectDatabaseBinding.filter(project_id__in=ids)}
    try:  # a project whose database is on a server of its own is not measured here (and not billed for it)
        sizes = await plane.database_sizes(
            [
                names_for(i)["database"]
                for i in ids
                if not (bindings.get(i) and bindings[i].mode == "external")
            ]
        )
    except Exception:  # noqa: BLE001 - usage keeps working when the database server does not answer
        sizes = {}
    out = []
    for project in listed:
        async with tenancy.use_project(project.id):  # its users and counters are where its platform lives
            out.append(await _usage_row(project, start, counters, stored, sizes))
    return {"period": period, "read_at": datetime.now(UTC).isoformat(), "projects": out}


async def _usage_row(project: Any, start: Any, counters: dict, stored: dict, sizes: dict) -> dict[str, Any]:
    names = await quotas.environment_names(project.id)
    traffic = await quotas.month_totals(project.id, start)
    users = await SessionInfo.filter(env__in=names, created_at__gte=start).values_list("user_id", flat=True) if names else []
    row: dict[str, Any] = {
        "id": project.id,
        "slug": project.slug,
        "requests": traffic["requests"],
        "bandwidth_bytes": traffic["bytes_out"],
        "users": len(set(users)),
        "file_bytes": stored.get(project.id, 0),
        "database_bytes": sizes.get(names_for(project.id)["database"]),
    }
    for metric, key in BILLED_COUNTERS.items():
        found = counters.get((project.id, metric))
        if found is None and metric in quotas.SEEDS:
            try:
                found = await quotas.SEEDS[metric](names, start)
            except Exception:  # noqa: BLE001 - no record to count from: nothing used
                found = 0
        row[key] = int(found or 0)
    # Extra builder messages (past the plan's), billed per message. Read here: the counter lives where the project's platform does.
    extra = await UsageCounter.get_or_none(project_id=project.id, metric=quotas.EXTRA_METRIC, period=quotas.month()[0])
    row["builder_extra"] = int(extra.value) if extra else 0
    return row


async def overview(settings: Settings, minutes: int) -> dict[str, Any]:
    """Everything at once: the headline numbers for a dashboard."""
    plane = DataPlane.from_settings(settings)
    per_project = await projects(minutes, plane)
    by_status: dict[str, int] = {}
    for p in per_project:
        by_status[p["status"]] = by_status.get(p["status"], 0) + 1
    total = sum(p["requests"] for p in per_project)
    failed = sum(p["server_errors"] for p in per_project)
    try:
        database_server = await plane.server_stats()
    except Exception as error:  # noqa: BLE001
        database_server = {"configured": True, "error": type(error).__name__}
    return {
        "window_minutes": minutes,
        "generated_at": datetime.now(UTC).isoformat(),
        "projects": {
            "total": len(per_project),
            "by_status": by_status,
            "failed": [p["slug"] for p in per_project if p["status"] == "failed"],
            "environments": sum(p["environments"] for p in per_project),
        },
        "usage": {
            "database_bytes": sum(p["database"]["bytes"] or 0 for p in per_project),
            "storage_bytes": sum(p["storage_bytes"] for p in per_project),
            "database_server": database_server,
        },
        "traffic": {
            "requests": total,
            "server_errors": failed,
            "error_rate": rate(failed, total),
            "worst_projects": sorted(
                (p for p in per_project if p["error_rate"]),
                key=lambda p: p["error_rate"],
                reverse=True,
            )[:5],
        },
        "jobs": await jobs(minutes),
        "host": await host(settings),
    }


def prometheus(report: dict[str, Any]) -> str:
    """The overview as Prometheus text, so an existing monitoring stack can scrape it."""
    lines: list[str] = []

    def gauge(name: str, value: Any, help_: str, labels: str = "") -> None:
        if value is None:
            return
        lines.append(f"# HELP {name} {help_}")
        lines.append(f"# TYPE {name} gauge")
        lines.append(f"{name}{labels} {value}")

    gauge("pawabase_projects", report["projects"]["total"], "Projects")
    for status, n in report["projects"]["by_status"].items():
        lines.append(f'pawabase_projects_by_status{{status="{status}"}} {n}')
    gauge("pawabase_requests", report["traffic"]["requests"], "Requests in the window")
    gauge("pawabase_server_errors", report["traffic"]["server_errors"], "5xx in the window")
    gauge("pawabase_error_rate", report["traffic"]["error_rate"], "5xx over requests")
    gauge("pawabase_database_bytes", report["usage"]["database_bytes"], "Project database bytes")
    gauge("pawabase_storage_bytes", report["usage"]["storage_bytes"], "Project storage bytes")
    gauge("pawabase_jobs_failure_rate", report["jobs"]["jobs"]["failure_rate"], "Failed jobs share")
    gauge("pawabase_workers_alive", report["jobs"]["workers"]["alive"], "Workers seen lately")
    h = report["host"]
    gauge("pawabase_host_cpu_percent", h["cpu_percent"], "CPU in use")
    gauge("pawabase_host_memory_used_fraction", h["memory"]["used_fraction"], "Memory in use")
    return "\n".join(lines) + "\n"
