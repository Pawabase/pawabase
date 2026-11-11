"""What Studio asks of the public entry point: its counters and its limit usage. Service tokens only.

Every server process has its own entry point, so each answer is gathered from all of them and added up (see ``core/cluster.py``).
"""

from __future__ import annotations

from typing import Any

from sillo import HttpContext, SilloApp

from pawabase_server.core import cluster
from pawabase_server.core.service import SERVICE_ONLY
from pawabase_server.db.models import Project
from pawabase_server.settings import Settings


def register(app: SilloApp, settings: Settings) -> None:
    processes = cluster.of(app)

    @processes.on("gateway.stats")
    def _stats(payload: dict[str, Any]) -> dict[str, Any]:
        edge, resolver = app.state["edge"], app.state["key_resolver"]
        return {
            **edge.stats,
            "key_lookups": resolver.lookups,
            "key_stale_served": resolver.stale_served,
            "latency": edge.latency.snapshot(),
            "custom_domains": len(edge.domains),
        }

    @processes.on("gateway.usage")
    async def _usage(payload: dict[str, Any]) -> dict[str, Any]:
        edge = app.state["edge"]
        return {
            "projects": await edge.env_limits.usage(),
            "active": edge.admission.active_connections(),
        }

    @app.get("/internal/v1/gateway/stats", auth=SERVICE_ONLY, exclude_from_schema=True)
    async def stats(ctx: HttpContext):
        answers = await processes.gather("gateway.stats")
        merged = cluster.merge_sum(
            [
                {k: v for k, v in a.items() if k not in ("latency", "custom_domains")}
                for a in answers
            ]
        )
        merged["latency"] = merge_latency([a["latency"] for a in answers])
        # Every process serves the same domains.
        merged["custom_domains"] = answers[0]["custom_domains"]
        return merged

    @app.get("/internal/v1/gateway/usage", auth=SERVICE_ONLY, exclude_from_schema=True)
    async def usage(ctx: HttpContext):
        quota = app.state["request_quota"]
        answers = await processes.gather("gateway.usage")
        project_usage = merge_projects([a["projects"] for a in answers])
        project_id = ctx.query_params.get("project")
        if project_id:
            project = await Project.get_or_none(id=project_id)
            if project is None:
                return {"project": None}
            return {
                "project": {
                    "id": project.id,
                    "limits": project.limits or {},
                    "limits_version": project.limits_version,
                    "usage": project_usage.get(project.id, {}),
                }
            }
        return {
            **await quota.usage(),
            "projects": project_usage,
            "connections": {
                "active": sum(a["active"] for a in answers),
                "limit": settings.max_active_connections,
            },
        }


def merge_projects(answers: list[dict[str, Any]]) -> dict[str, Any]:
    """Each process reports the projects whose limits it holds. Request quotas live in Redis, so any process's figure is the whole
    figure; open connections are each process's own, so they add up."""
    merged: dict[str, Any] = {}
    for answer in answers:
        for project_id, entry in answer.items():
            if project_id not in merged:
                merged[project_id] = {
                    **entry,
                    **(
                        {"connections": dict(entry["connections"])}
                        if "connections" in entry
                        else {}
                    ),
                }
            elif "connections" in entry and "connections" in merged[project_id]:
                merged[project_id]["connections"]["active"] += entry["connections"]["active"]
    return merged


def merge_latency(answers: list[dict[str, Any]]) -> dict[str, Any]:
    """Latency per service across processes: requests and histogram buckets add up, the mean is weighted by requests, the max is the
    largest."""
    merged: dict[str, Any] = {}
    for answer in answers:
        for service, entry in answer.items():
            into = merged.get(service)
            if into is None:
                merged[service] = {
                    **entry,
                    "histogram": dict(entry.get("histogram", {})),
                    "statuses": dict(entry.get("statuses", {})),
                }
                continue
            total = into["requests"] + entry["requests"]
            if total:
                into["mean_ms"] = round(
                    (into["mean_ms"] * into["requests"] + entry["mean_ms"] * entry["requests"])
                    / total,
                    1,
                )
            into["requests"] = total
            into["max_ms"] = max(into["max_ms"], entry["max_ms"])
            for bucket, count in entry.get("histogram", {}).items():
                into["histogram"][bucket] = into["histogram"].get(bucket, 0) + count
            for status, count in entry.get("statuses", {}).items():
                into["statuses"][status] = into["statuses"].get(status, 0) + count
    return merged
