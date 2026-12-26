"""Where the code of a function may connect to."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from functions.settings import Settings

#: Refused, whatever name leads to them. This machine itself is let through, on the one port :func:`allowed_hosts` names.
PRIVATE_NETWORKS = [
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "169.254.0.0/16", "172.16.0.0/12", "192.0.0.0/24", "192.168.0.0/16", "198.18.0.0/15",
    "224.0.0.0/3", "::1/128", "::ffff:0:0/96", "64:ff9b::/96", "fc00::/7", "fe80::/10",
]  # fmt: skip
LOCAL_NAMES = (".localhost", ".local", ".test", ".internal")


def allowed_hosts(settings: Settings) -> list[str]:
    """Any https address, the project's own, and this service, a function's way into the project."""
    own = urlsplit(settings.project_url)
    port = own.port or (443 if own.scheme == "https" else 80)
    project = [f"{own.scheme}://{own.hostname}:{port}"] if own.hostname else []
    return ["https://*:443", f"http://127.0.0.1:{settings.port}", *project]


def blocks_private(settings: Settings) -> bool:
    """Whether private addresses are refused. Not on a project that is itself at one, such as localhost."""
    host = urlsplit(settings.project_url).hostname or "localhost"
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return host != "localhost" and not host.endswith(LOCAL_NAMES)
