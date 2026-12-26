"""Management paths. Each service keeps its management API under its own prefix; callers inside control name an *area* (``/platform/v1/<area>``) and the owner's prefix is put in front.

Control's own areas (requests, secrets, code…) are filled in when the app is built, from the routers its domains register.
"""

from __future__ import annotations

#: The management prefix of each service. idhub's installation-wide areas (settings, keys, policies) live under ``/platform/v1``.
PREFIX = {
    "tablo": "/rest/v1/manage",
    "storage_api": "/storage/v1/manage",
    "realtime": "/realtime/v1/manage",
    "flowrun": "/flows/v1/manage",
    "mail": "/mail/v1/manage",
    "functions": "/functions/v1/manage",
    "idhub": "/auth/v1/manage",
}
_IDHUB_PLATFORM = {"keys", "key-scopes", "policies", "settings", "plan"}

#: The first segment of an area -> the service that serves it. Anything else is control's.
AREAS = {
    "idhub": ("keys", "key-scopes", "policies", "settings", "plan", "auth"),
    "tablo": ("schemas", "transformers", "resources", "schema", "database", "types", "openapi"),
    "storage_api": ("buckets", "storage-insights", "storage-used"),
    "realtime": ("realtime-channels", "push"),
    "flowrun": (
        "routes", "flows", "flow-runs", "flow-insights", "subscriptions", "webhooks", "webhook-deliveries", "inbound-hooks", "inbound-calls", "schedules", "events",
        "events-graph", "jobs", "failed-jobs", "queues", "retry-policies", "blocks", "workers",
    ),
    "mail": ("mail", "mail-templates"),
    "functions": ("functions", "function-values", "triggers", "function-events", "function-jobs", "function-webhooks"),
}  # fmt: skip
_OWNER = {segment: service for service, segments in AREAS.items() for segment in segments}

#: Filled by the app: control's own first segments -> the prefix of the domain's router (``/ops/v1/manage``…).
CONTROL_AREAS: dict[str, str] = {}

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
    return _OWNER.get(rest[0] if rest else "", "control")


def real_path(service: str, path: str) -> str:
    """*path* as *service* serves it: ``/platform/v1/<area>…`` gets the service's management prefix."""
    if not path.startswith(ROOT + "/") and path != ROOT:
        return path
    rest = path[len(ROOT):]
    first = area_of(path)[:1]
    if service == "idhub":
        if first and first[0] in _IDHUB_PLATFORM:
            return path
        if first and first[0] == "auth":
            return PREFIX["idhub"] + path[len(ROOT) + len("/auth"):]
        return PREFIX["idhub"] + rest
    if service == "control":
        return CONTROL_AREAS.get(first[0] if first else "", PREFIX.get("control", "/studio/v1/manage")) + rest
    return PREFIX[service] + rest


#: Prefix -> service, for everything outside ``/platform``. The first that fits wins.
PREFIXES: tuple[tuple[str, str], ...] = (
    ("/auth/v1", "idhub"), ("/admin/v1", "idhub"), ("/access/v1", "idhub"), ("/internal/v1/keys", "idhub"), ("/internal/v1/tokens", "idhub"),
    ("/rest", "tablo"), ("/schemas/v1", "tablo"), ("/internal/v1/sql", "tablo"), ("/internal/v1/search", "tablo"), ("/internal/v1/schema", "tablo"),
    ("/storage/v1", "storage_api"), ("/files/v1", "storage_api"),
    ("/realtime/v1", "realtime"), ("/internal/v1/publish", "realtime"), ("/internal/v1/realtime", "realtime"), ("/push/v1", "realtime"),
    ("/flows/v1", "flowrun"), ("/hooks/v1", "flowrun"), ("/internal/v1/jobs", "flowrun"), ("/internal/v1/hook-secrets", "flowrun"),
    ("/mail/v1/send", "mail"), ("/mail/v1/templates", "mail"), ("/mail/v1/hooks", "mail"), ("/mail/v1/manage/mail", "mail"), ("/mail/v1/manage/mail-templates", "mail"),
    ("/internal/v1/mail", "mail"), ("/functions/v1", "functions"),
)  # fmt: skip

def owner(path: str) -> str:
    """The service that serves *path*. ``/platform/v1/<area>`` is a management area."""
    found = owner_of(path)
    if found:
        return found
    for prefix, service in PREFIXES:
        if path == prefix or path.startswith(prefix + "/") or (prefix == "/rest" and path.startswith("/rest/")):
            return service
    return "control"


