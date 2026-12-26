"""What every service of an instance checks before a route runs. The contract it speaks is in ``CONTRACTS.md``."""

from gatekit.context import (
    CAUSE_HEADER,
    PlatformContext,
    actor,
    client_ip,
    credential_context,
    current_context,
    manage,
    policy_context,
    principal_of,
    require_context,
    require_principal,
    require_service,
)
from gatekit.errors import PawabaseError, install_errors
from gatekit.events import EventBus, consume
from gatekit.kit import GateSettings, KeyRejected, Kit, TokenRejected, Unavailable
from gatekit.middleware import GateMiddleware
from gatekit.principal import Principal, policy_auth
from gatekit.public import open_routes, public
from gatekit.setup import wire
from gatekit.telemetry import note, span

__all__ = [
    "CAUSE_HEADER", "EventBus", "GateMiddleware", "GateSettings", "KeyRejected", "Kit", "PawabaseError", "PlatformContext", "Principal", "TokenRejected",
    "Unavailable", "actor", "client_ip", "consume", "credential_context", "current_context", "install_errors", "manage", "note", "open_routes", "public", "policy_auth",
    "policy_context", "principal_of", "require_context", "require_principal", "require_service",
    "span", "wire",
]  # fmt: skip
