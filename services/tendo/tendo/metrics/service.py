"""What the service reports: the host it runs on, this instance's databases, request errors, jobs and usage.

Host and database numbers are read here. Request, job, usage and trace numbers come from the services that own them (nesto, hustl), as
``CONTRACTS.md`` asks. A *window* is the last N minutes.
"""

from __future__ import annotations

import asyncio
import os
import resource
import shutil
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tendo.container import Tendo
from tendo.databases import tools
from tendo.instance import project as projects
from tendo.platform.services import ServiceError
from tendo.settings import Settings
from tendo.station.models import AgentOperation

MAX_WINDOW = 7 * 24 * 60


def window_of(minutes: int | None) -> int:
    return max(1, min(int(minutes or 60), MAX_WINDOW))


def rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def process_memory_bytes() -> int | None:
    """The resident memory of this process: ``VmRSS`` on Linux, the peak elsewhere."""
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) * 1024
    except OSError:
        pass
    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    except (ValueError, OSError):
        return None
    return peak if sys.platform == "darwin" else peak * 1024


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


async def host(settings: Settings, *, sample_seconds: float = 0.2, started: float | None = None) -> dict[str, Any]:
    """CPU, memory, disk and load of the machine (or container) this service runs on."""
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
    for label, path in (("root", "/"),):
        try:
            usage = shutil.disk_usage(path)
            disks[label] = {
                "path": path, "total": usage.total, "used": usage.used, "free": usage.free,
                "used_fraction": rate(usage.used, usage.total),
            }
        except OSError:
            continue
    return {
        "cpus": os.cpu_count(),
        "cpu_percent": cpu_percent,
        "load": load,
        "memory": {
            "total": total, "available": available,
            "used_fraction": rate(total - available, total) if total and available else None,
        },
        "disks": disks,
        "process_memory": process_memory_bytes(),
        "uptime_seconds": int(time.time() - (started or time.time())),
    }


async def database_sizes(t: Tendo) -> dict[str, int]:
    if not t.settings.database_admin_url:
        return {}
    names = [d.name for d in t.settings.database_set()]
    try:
        async with tools.connection(t.settings.database_admin_url) as db:
            rows = await db.fetch(
                "SELECT datname, pg_database_size(datname) AS size FROM pg_database WHERE datname = ANY($1::text[])", names
            )
            return {row["datname"]: int(row["size"]) for row in rows}
    except Exception:  # noqa: BLE001
        return {}


async def server_stats(t: Tendo) -> dict[str, Any]:
    if not t.settings.database_admin_url:
        return {"configured": False}
    try:
        async with tools.connection(t.settings.database_admin_url) as db:
            row = await db.fetchrow(
                "SELECT (SELECT count(*) FROM pg_stat_activity) AS connections,"
                " (SELECT setting::int FROM pg_settings WHERE name = 'max_connections') AS max_connections,"
                " (SELECT sum(pg_database_size(datname)) FROM pg_database) AS bytes,"
                " (SELECT count(*) FROM pg_database WHERE NOT datistemplate) AS databases"
            )
            return {
                "configured": True,
                "connections": int(row["connections"]),
                "max_connections": int(row["max_connections"]),
                "bytes": int(row["bytes"] or 0),
                "project_databases": int(row["databases"]),
            }
    except Exception as error:  # noqa: BLE001
        return {"configured": True, "error": type(error).__name__}


async def check(t: Tendo) -> dict[str, Any]:
    """Whether Postgres and the backup store can be reached, without changing anything."""
    report: dict[str, Any] = {}
    if t.settings.database_admin_url:
        try:
            async with tools.connection(t.settings.database_admin_url) as db:
                await db.fetchval("SELECT 1")
            report["database"] = {"configured": True, "ok": True}
        except Exception as error:  # noqa: BLE001
            report["database"] = {"configured": True, "ok": False, "error": str(error)[:200]}
    else:
        report["database"] = {"configured": False, "ok": True}
    if t.has_store:
        try:
            await t.store("").page("", limit=1)
            report["storage"] = {"configured": True, "ok": True}
        except Exception as error:  # noqa: BLE001
            report["storage"] = {"configured": True, "ok": False, "error": str(error)[:200]}
    else:
        report["storage"] = {"configured": False, "ok": True}
    report["ok"] = report["database"]["ok"] and report["storage"]["ok"]
    return report


async def _nesto(t: Tendo, path: str, **params: Any) -> dict[str, Any]:
    try:
        answer = await t.services.call("nesto", "GET", path, params=params or None)
        return answer if isinstance(answer, dict) else {}
    except ServiceError:
        return {}


async def _hustl_jobs(t: Tendo, minutes: int) -> dict[str, Any]:
    try:
        answer = await t.services.call("hustl", "GET", "/internal/v1/metrics/jobs", params={"minutes": minutes})
        return answer if isinstance(answer, dict) else {}
    except ServiceError:
        return {}


def _empty_jobs(minutes: int) -> dict[str, Any]:
    return {
        "window_minutes": minutes,
        "jobs": {"by_status": {}, "total": 0, "failure_rate": None, "waiting_or_running": 0, "top_failing": []},
        "failed_jobs_stored": 0,
        "flows": {"by_status": {}, "failure_rate": None},
        "webhooks": {"by_status": {}, "failure_rate": None},
        "workers": {"alive": 0, "known": 0, "kinds": []},
        "agent_operations": {"failed": 0, "running": 0},
    }


async def request_stats(t: Tendo, minutes: int) -> dict[str, dict[str, Any]]:
    found = await _nesto(t, "/internal/v1/metrics/requests", minutes=minutes)
    return dict(found.get("environments") or {})


async def errors(t: Tendo, minutes: int, *, env: str | None = None) -> dict[str, Any]:
    found = await _nesto(t, "/internal/v1/metrics/requests", minutes=minutes, **({"env": env} if env else {}))
    environments = found.get("environments") or {}
    if env:
        row = environments.get(env) or {}
        total, failed = int(row.get("requests") or 0), int(row.get("server_errors") or 0)
    else:
        total = sum(int(r.get("requests") or 0) for r in environments.values())
        failed = sum(int(r.get("server_errors") or 0) for r in environments.values())
    return {
        "window_minutes": minutes,
        "requests": total,
        "server_errors": failed,
        "error_rate": rate(failed, total),
        "top_failing_routes": found.get("top_failing_routes") or [],
        "recent": found.get("recent") or [],
    }


async def jobs(t: Tendo, minutes: int) -> dict[str, Any]:
    found = await _hustl_jobs(t, minutes)
    base = _empty_jobs(minutes)
    if found:
        base.update({k: found[k] for k in found if k in base or k in ("jobs", "failed_jobs_stored", "flows", "webhooks", "workers")})
        if "jobs" in found and "by_status" not in (found.get("jobs") or {}):
            # hustl may answer the old agent's shape already nested
            pass
        base["window_minutes"] = minutes
    try:
        base["agent_operations"] = {
            "failed": await AgentOperation.filter(status="failed").count(),
            "running": await AgentOperation.filter(status="running").count(),
        }
    except Exception:  # noqa: BLE001
        pass
    return base


async def projects_metrics(t: Tendo, minutes: int, *, ref: str | None = None) -> list[dict[str, Any]]:
    """This instance's one project: state, environments, database use, requests and error rate, failed jobs."""
    project = await projects.current(t)
    if ref and ref not in (project.id, project.slug):
        return []
    environments = []
    try:
        environments = [e["name"] for e in await t.services.environments()]
    except ServiceError:
        pass
    traffic = await request_stats(t, minutes)
    stats = [traffic[e] for e in environments if e in traffic]
    counts = {k: sum(int(r.get(k) or 0) for r in stats) for k in ("requests", "server_errors", "client_errors")}
    sizes = await database_sizes(t)
    job_report = await jobs(t, minutes)
    failed_by_env = job_report.get("failed_by_env") or {}
    archived = bool((project.details or {}).get("archive"))
    return [{
        "id": project.id,
        "slug": project.slug,
        "name": project.name,
        "status": "paused" if archived else "ready",
        "environments": len(environments),
        "database": {"status": "ready", "bytes": sum(sizes.values()) or None, "last_error": None, "sizes": sizes},
        "storage_bytes": 0,
        "requests": counts["requests"],
        "server_errors": counts["server_errors"],
        "client_errors": counts["client_errors"],
        "error_rate": rate(counts["server_errors"], counts["requests"]),
        "failed_jobs": sum(int(failed_by_env.get(e, 0)) for e in environments) or int((job_report.get("jobs") or {}).get("by_status", {}).get("failed") or 0),
        "limits": project.limits or {},
    }]


async def usage(t: Tendo, *, ref: str | None = None) -> dict[str, Any]:
    project = await projects.current(t)
    if ref and ref not in (project.id, project.slug):
        return {"period": datetime.now(UTC).strftime("%Y-%m"), "read_at": datetime.now(UTC).isoformat(), "projects": []}
    found = await _nesto(t, "/internal/v1/metrics/usage")
    sizes = await database_sizes(t)
    period = datetime.now(UTC).strftime("%Y-%m")
    row = {
        "id": project.id,
        "slug": project.slug,
        "requests": int(found.get("requests") or 0),
        "bandwidth_bytes": int(found.get("bandwidth_bytes") or 0),
        "users": int(found.get("users") or 0),
        "file_bytes": int(found.get("file_bytes") or 0),
        "database_bytes": sum(sizes.values()) or None,
        "flow_runs": int(found.get("flow_runs") or 0),
        "emails": int(found.get("emails") or 0),
        "realtime_messages": int(found.get("realtime_messages") or 0),
        "builder_extra": int(found.get("builder_extra") or 0),
    }
    return {"period": found.get("period") or period, "read_at": datetime.now(UTC).isoformat(), "projects": [row]}


async def overview(t: Tendo, minutes: int) -> dict[str, Any]:
    per_project = await projects_metrics(t, minutes)
    by_status: dict[str, int] = {}
    for p in per_project:
        by_status[p["status"]] = by_status.get(p["status"], 0) + 1
    total = sum(p["requests"] for p in per_project)
    failed = sum(p["server_errors"] for p in per_project)
    sizes = await database_sizes(t)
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
            "database_bytes": sum(sizes.values()),
            "storage_bytes": 0,
            "database_server": await server_stats(t),
        },
        "traffic": {
            "requests": total,
            "server_errors": failed,
            "error_rate": rate(failed, total),
            "worst_projects": sorted((p for p in per_project if p["error_rate"]), key=lambda p: p["error_rate"], reverse=True)[:5],
        },
        "jobs": await jobs(t, minutes),
        "host": await host(t.settings, started=t.started),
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


async def traces(t: Tendo, kind: str, **params: Any) -> Any:
    path = {"failures": "/internal/v1/traces/failures", "top": "/internal/v1/traces/top"}.get(kind, f"/internal/v1/traces/{kind}")
    try:
        return await t.services.call("nesto", "GET", path, params={k: v for k, v in params.items() if v is not None} or None)
    except ServiceError as exc:
        if exc.status == 404:
            return None
        raise
