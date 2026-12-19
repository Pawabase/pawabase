"""Which service answers a path. MCP tools call ``/platform/v1`` of the owner, with the caller's key forwarded."""

from __future__ import annotations

#: The first segment under ``/platform/v1/envs/{env}/`` -> who serves it. Anything else there is nesto's.
MANAGEMENT = {
    "kessi": ("", "keys", "policies", "auth"),
    "tablo": ("schemas", "transformers", "resources", "schema", "database", "types", "openapi", "connectors"),
    "binx": ("buckets",),
    "pingr": ("realtime-channels", "push"),
    "hustl": (
        "routes", "flows", "flow-runs", "subscriptions", "webhooks", "webhook-deliveries", "inbound-hooks", "inbound-calls", "schedules", "events",
        "events-graph", "jobs", "failed-jobs", "queues",
    ),
    "mindr": ("ai", "agents", "agent-tools", "agent-runs", "connections", "knowledge-bases", "builder"),
    "tendo": ("backup", "restore", "snapshots", "backup-schedule", "database-backups"),
}  # fmt: skip
_MANAGED_BY = {segment: service for service, segments in MANAGEMENT.items() for segment in segments}

#: ``/platform/v1/<segment>`` with no environment.
_INSTANCE_WIDE = {"key-scopes": "kessi", "retry-policies": "hustl", "blocks": "hustl", "flows": "hustl", "workers": "hustl"}

#: Prefix -> service, for everything outside ``/platform``. The first that fits wins.
PREFIXES: tuple[tuple[str, str], ...] = (
    ("/hooks/v1/sendly", "nesto"),
    ("/auth/v1", "kessi"), ("/admin/v1", "kessi"), ("/access/v1", "kessi"), ("/internal/v1/keys", "kessi"), ("/internal/v1/tokens", "kessi"),
    ("/rest", "tablo"), ("/schemas/v1", "tablo"), ("/internal/v1/sql", "tablo"), ("/internal/v1/search", "tablo"), ("/internal/v1/schema", "tablo"),
    ("/storage/v1", "binx"), ("/files/v1", "binx"),
    ("/realtime/v1", "pingr"), ("/internal/v1/publish", "pingr"), ("/internal/v1/realtime", "pingr"), ("/push/v1", "pingr"),
    ("/flows/v1", "hustl"), ("/hooks/v1", "hustl"), ("/internal/v1/jobs", "hustl"), ("/internal/v1/hook-secrets", "hustl"),
    ("/ai/v1", "mindr"), ("/agents", "mindr"), ("/agent-runs", "mindr"), ("/knowledge", "mindr"),
)  # fmt: skip


def owner(path: str) -> str:
    """The service that serves *path*."""
    segments = [s for s in path.split("?", 1)[0].split("/") if s]
    if segments[:2] == ["platform", "v1"]:
        rest = segments[2:]
        if rest[:1] == ["envs"]:
            if rest[2:4] == ["database", "backups"]:
                return "tendo"
            return _MANAGED_BY.get(rest[2] if len(rest) > 2 else "", "nesto")
        return _INSTANCE_WIDE.get(rest[0] if rest else "", "nesto")
    for prefix, service in PREFIXES:
        if path == prefix or path.startswith(prefix + "/") or (prefix == "/rest" and path.startswith("/rest/")):
            return service
    return "nesto"
