"""What happened on the instance: requests, traces, metrics, alarms, issues, audit, activity, status pages, dashboards and MCP."""

from __future__ import annotations

from nesto.container import Domain, Nesto
from nesto.observe import service
from nesto.observe.activity import events as activity_events
from nesto.observe.activity import retention
from nesto.observe.activity import routes as activity_routes
from nesto.observe.dashboards import public as dashboards_public
from nesto.observe.dashboards import routes as dashboards_routes
from nesto.observe.health import alarms
from nesto.observe.health import routes as health_routes
from nesto.observe.issues import collector
from nesto.observe.issues import routes as issues_routes
from nesto.observe.mcp import routes as mcp_routes
from nesto.observe.requests import ingest, ops
from nesto.observe.requests import routes as requests_routes
from nesto.observe.status import public as status_public
from nesto.observe.status import routes as status_routes
from nesto.observe.status import service as status_page


def setup(n: Nesto) -> None:
    service.setup(n)
    status_page.bind(n)


async def issues_loop(n: Nesto) -> None:
    await service.every("issues", lambda _: 60, collector.collect)(n)


async def alarms_loop(n: Nesto) -> None:
    await service.every("alarms", lambda _: 60, alarms.evaluate_all)(n)


async def retention_loop(n: Nesto) -> None:
    await service.every("retention", lambda _: 86400, retention.sweep)(n)


async def status_loop(n: Nesto) -> None:
    async def probe(held: Nesto) -> None:
        await status_page.sample_local(held)

    await service.every("status", lambda held: held.settings.status_probe_interval, probe)(n)


domain = Domain(
    "observe",
    models=[
        "nesto.observe.requests.models",
        "nesto.observe.activity.models",
        "nesto.observe.health.models",
        "nesto.observe.issues.models",
        "nesto.observe.dashboards.models",
        "nesto.observe.status.models",
    ],
    manage="/ops/v1/manage",
    platform=[
        requests_routes.register,
        health_routes.register,
        issues_routes.register,
        dashboards_routes.register,
        status_routes.register,
        activity_routes.register,
    ],
    mounts=[ops.mount, mcp_routes.mount, dashboards_public.register, status_public.mount],
    loops=[ingest.loop, activity_events.loop, issues_loop, alarms_loop, retention_loop, status_loop],
    setup=[setup],
)
