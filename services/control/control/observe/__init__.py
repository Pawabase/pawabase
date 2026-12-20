"""What happened on the instance: requests, traces, metrics, alarms, issues, audit, activity, status pages, dashboards and MCP."""

from __future__ import annotations

from control.container import Domain, Control
from control.observe import service
from control.observe.activity import events as activity_events
from control.observe.activity import retention
from control.observe.activity import routes as activity_routes
from control.observe.dashboards import public as dashboards_public
from control.observe.dashboards import routes as dashboards_routes
from control.observe.health import alarms
from control.observe.health import routes as health_routes
from control.observe.issues import collector
from control.observe.issues import routes as issues_routes
from control.observe.mcp import routes as mcp_routes
from control.observe.requests import ingest, ops
from control.observe.requests import routes as requests_routes
from control.observe.status import public as status_public
from control.observe.status import routes as status_routes
from control.observe.status import service as status_page


def setup(n: Control) -> None:
    service.setup(n)
    status_page.bind(n)


async def issues_loop(n: Control) -> None:
    await service.every("issues", lambda _: 60, collector.collect)(n)


async def alarms_loop(n: Control) -> None:
    await service.every("alarms", lambda _: 60, alarms.evaluate_all)(n)


async def retention_loop(n: Control) -> None:
    await service.every("retention", lambda _: 86400, retention.sweep)(n)


async def status_loop(n: Control) -> None:
    async def probe(held: Control) -> None:
        await status_page.sample_local(held)

    await service.every("status", lambda held: held.settings.status_probe_interval, probe)(n)


domain = Domain(
    "observe",
    models=[
        "control.observe.requests.models",
        "control.observe.activity.models",
        "control.observe.health.models",
        "control.observe.issues.models",
        "control.observe.dashboards.models",
        "control.observe.status.models",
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
