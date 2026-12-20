"""Management paths. Each service keeps its management API under its own prefix; callers inside nesto name an *area* (``/platform/v1/<area>``) and the owner's prefix is put in front.

Nesto's own areas (requests, mail, code…) are filled in when the app is built, from the routers its domains register.
"""

from __future__ import annotations

#: The management prefix of each service. kessi's installation-wide areas (settings, keys, policies) live under ``/platform/v1``.
PREFIX = {
    "tablo": "/rest/v1/manage",
    "binx": "/storage/v1/manage",
    "pingr": "/realtime/v1/manage",
    "hustl": "/flows/v1/manage",
    "mindr": "/ai/v1/manage",
    "tendo": "/agent/manage",
    "kessi": "/auth/v1/manage",
}
_KESSI_PLATFORM = {"keys", "key-scopes", "policies", "settings"}

#: The first segment of an area -> the service that serves it. Anything else is nesto's.
AREAS = {
    "kessi": ("keys", "key-scopes", "policies", "settings", "auth"),
    "tablo": ("schemas", "transformers", "resources", "schema", "database", "types", "openapi", "connectors"),
    "binx": ("buckets",),
    "pingr": ("realtime-channels", "push"),
    "hustl": (
        "routes", "flows", "flow-runs", "subscriptions", "webhooks", "webhook-deliveries", "inbound-hooks", "inbound-calls", "schedules", "events",
        "events-graph", "jobs", "failed-jobs", "queues", "retry-policies", "blocks", "workers",
    ),
    "mindr": ("ai", "agents", "agent-tools", "agent-runs", "connections", "knowledge-bases", "builder"),
    "tendo": ("backup", "restore", "snapshots", "backup-schedule", "database-backups"),
}  # fmt: skip
_OWNER = {segment: service for service, segments in AREAS.items() for segment in segments}

#: Filled by the app: nesto's own first segments -> the prefix of the domain's router (``/ops/v1/manage``…).
NESTO_AREAS: dict[str, str] = {}

ROOT = "/platform/v1"


def area_of(path: str) -> list[str]:
    """The segments after ``/platform/v1``, or an empty list when *path* is not a management area."""
    segments = [s for s in path.split("?", 1)[0].split("/") if s]
    return segments[2:] if segments[:2] == ["platform", "v1"] else []


def owner_of(path: str) -> str | None:
    """The service that serves the management area *path* names; ``None`` when *path* is not one."""
    rest = area_of(path)
    if not path.startswith(ROOT + "/") and path != ROOT:
        return None
    if rest[:2] == ["database", "backups"]:
        return "tendo"
    return _OWNER.get(rest[0] if rest else "", "nesto")


def real_path(service: str, path: str) -> str:
    """*path* as *service* serves it: ``/platform/v1/<area>…`` gets the service's management prefix."""
    if not path.startswith(ROOT + "/") and path != ROOT:
        return path
    rest = path[len(ROOT):]
    first = area_of(path)[:1]
    if service == "kessi":
        if first and first[0] in _KESSI_PLATFORM:
            return path
        if first and first[0] == "auth":
            return PREFIX["kessi"] + path[len(ROOT) + len("/auth"):]
        return PREFIX["kessi"] + rest
    if service == "tendo" and area_of(path)[:2] == ["database", "backups"]:
        return PREFIX["tendo"] + "/database-backups" + rest[len("/database/backups"):]
    if service == "nesto":
        return NESTO_AREAS.get(first[0] if first else "", PREFIX.get("nesto", "/studio/v1/manage")) + rest
    return PREFIX[service] + rest


#: Prefix -> service, for everything outside ``/platform``. The first that fits wins.
PREFIXES: tuple[tuple[str, str], ...] = (
    ("/hooks/v1/sendly", "nesto"),
    ("/auth/v1", "kessi"), ("/admin/v1", "kessi"), ("/access/v1", "kessi"), ("/internal/v1/keys", "kessi"), ("/internal/v1/tokens", "kessi"),
    ("/rest", "tablo"), ("/schemas/v1", "tablo"), ("/internal/v1/sql", "tablo"), ("/internal/v1/search", "tablo"), ("/internal/v1/schema", "tablo"),
    ("/storage/v1", "binx"), ("/files/v1", "binx"),
    ("/realtime/v1", "pingr"), ("/internal/v1/publish", "pingr"), ("/internal/v1/realtime", "pingr"), ("/push/v1", "pingr"),
    ("/flows/v1", "hustl"), ("/hooks/v1", "hustl"), ("/internal/v1/jobs", "hustl"), ("/internal/v1/hook-secrets", "hustl"),
    ("/ai/v1", "mindr"), ("/agents", "mindr"), ("/agent-runs", "mindr"), ("/knowledge", "mindr"),
    ("/agent", "tendo"),
)  # fmt: skip

def owner(path: str) -> str:
    """The service that serves *path*. ``/platform/v1/<area>`` is a management area."""
    found = owner_of(path)
    if found:
        return found
    for prefix, service in PREFIXES:
        if path == prefix or path.startswith(prefix + "/") or (prefix == "/rest" and path.startswith("/rest/")):
            return service
    return "nesto"


