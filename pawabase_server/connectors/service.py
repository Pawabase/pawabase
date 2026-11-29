"""Database connectors: making one, enrolling it, checking its key, where it can be reached, switching a project to it, removing it.

The owner of a database runs ``pawabase-connector`` next to it. Pawabase never receives the database's address or password: the
connector logs in itself and answers Pawabase as a Postgres server over its tunnel (``pawabase_server.connectors.hub``).

A connector's enrollment token (``pbce_…``) is shown once, works once and expires; enrolling exchanges it for the connector's own key
(``pbcn_<id>_<secret>``). Only SHA-256 hashes of both are stored.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from tortoise.expressions import F

from pawabase_server.connectors.address import REF_PREFIX, address, connector_id_of, ref_of
from pawabase_server.core.crypto import SecretBox
from pawabase_server.db.models import (
    DatabaseConnector,
    Environment,
    Project,
    ProjectDatabaseBinding,
)
from pawabase_server.environments.state import recheck

__all__ = [
    "REF_PREFIX",
    "ConnectorError",
    "address",
    "authenticate",
    "connector_id_of",
    "create",
    "enroll",
    "ref_of",
    "remove",
    "use",
]

ENROLL_PREFIX = "pbce_"
KEY_PREFIX = "pbcn_"
#: How long an enrollment token works.
ENROLL_FOR = timedelta(hours=24)
#: A project's binding reference while it uses a connector.
#: Where the install scripts live (the connector's repository); the server's setting ``connector_install_url`` overrides it.
INSTALL_URL = "https://raw.githubusercontent.com/Pawabase/pawabase-connector/main"


class ConnectorError(Exception):
    """Something the caller asked for that cannot be done, with an HTTP status."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def now() -> datetime:
    return datetime.now(UTC)


async def invalidate(project_id: str) -> None:
    """Make every server rebuild this project's environments, so they reach the database the way it is reachable now."""
    await Environment.filter(project_id=project_id).update(version=F("version") + 1)
    recheck()


# ── making and enrolling ────────────────────────────────────────────────────


async def create(project: Project, name: str = "connector") -> tuple[DatabaseConnector, str]:
    """A new connector waiting to be enrolled, and its one-time token. Any other connector of the project still waiting is withdrawn."""
    await DatabaseConnector.filter(project_id=project.id, status="pending").update(
        status="revoked", enroll_hash=None
    )
    token = ENROLL_PREFIX + secrets.token_urlsafe(24)
    connector = await DatabaseConnector.create(
        project=project,
        name=(name or "connector").strip()[:80],
        status="pending",
        enroll_hash=digest(token),
        enroll_expires_at=now() + ENROLL_FOR,
    )
    return connector, token


async def enroll(token: str, info: dict[str, Any] | None = None) -> tuple[DatabaseConnector, str]:
    """Exchange an enrollment token for the connector's own key. The token stops working."""
    if not token.startswith(ENROLL_PREFIX):
        raise ConnectorError("that is not a connector enrollment token", 401)
    connector = await DatabaseConnector.get_or_none(enroll_hash=digest(token), status="pending")
    if connector is None:
        raise ConnectorError("this enrollment token is unknown or already used", 401)
    if connector.enroll_expires_at and connector.enroll_expires_at < now():
        raise ConnectorError(
            "this enrollment token has expired: make a new connector in Studio", 401
        )
    key = f"{KEY_PREFIX}{connector.id}_{secrets.token_urlsafe(32)}"
    connector.key_hash = digest(key)
    connector.enroll_hash = None
    connector.status = "offline"
    connector.info = {**(connector.info or {}), **clean_info(info)}
    await connector.save()
    return connector, key


async def authenticate(key: str) -> DatabaseConnector:
    """The connector a key belongs to. Revoked connectors and wrong keys get the same answer."""
    if not key.startswith(KEY_PREFIX) or key.count("_") < 2:
        raise ConnectorError("a connector key is required", 401)
    connector_id = key[len(KEY_PREFIX) :].split("_", 1)[0]
    connector = await DatabaseConnector.get_or_none(id=connector_id)
    if connector is None or connector.status in ("revoked", "pending") or not connector.key_hash:
        raise ConnectorError("this connector key is not valid", 401)
    if not hmac.compare_digest(connector.key_hash, digest(key)):
        raise ConnectorError("this connector key is not valid", 401)
    return connector


def clean_info(info: dict[str, Any] | None) -> dict[str, Any]:
    """What a connector may say about itself: short strings under known names."""
    allowed = ("os", "arch", "hostname", "version", "server_version", "database", "user", "ssl")
    return {
        k: str(v)[:120] for k, v in (info or {}).items() if k in allowed and v not in (None, "")
    }


# ── switching a project to it, and back ─────────────────────────────────────


async def current(project: Project) -> DatabaseConnector | None:
    """The project's connector that is not revoked, newest first."""
    return (
        await DatabaseConnector.filter(project_id=project.id)
        .exclude(status="revoked")
        .order_by("-created_at")
        .first()
    )


async def in_use(project: Project) -> str | None:
    binding = await ProjectDatabaseBinding.get_or_none(project_id=project.id)
    return connector_id_of(binding.connection_ref) if binding else None


async def use(
    box: SecretBox, project: Project, connector: DatabaseConnector, probe
) -> dict[str, Any]:
    """Make the project's environments read and write through *connector*. ``probe(address)`` returns a problem or ``None``."""
    if connector.status != "online":
        raise ConnectorError(
            "the connector is not connected: start it next to the database first", 409
        )
    found, why = await address(box, connector.id)
    if found is None:
        raise ConnectorError(why or "the connector cannot be reached", 409)
    problem = await probe(found)
    if problem:
        raise ConnectorError(
            f"the connector answered, but its database cannot be used: {problem}", 409
        )
    binding = await ProjectDatabaseBinding.get_or_none(project_id=project.id)
    if binding is not None and binding.connection_ref == ref_of(connector.id):
        return {"in_use": True, "unchanged": True}
    if binding is None:
        await ProjectDatabaseBinding.create(
            project=project,
            provider="postgres",
            mode="connector",
            connection_ref=ref_of(connector.id),
            status="ready",
        )
    else:
        if not connector_id_of(binding.connection_ref):
            connector.previous_ref, connector.previous_mode = binding.connection_ref, binding.mode
            await connector.save(update_fields=["previous_ref", "previous_mode", "updated_at"])
        binding.provider, binding.mode, binding.connection_ref = (
            "postgres",
            "connector",
            ref_of(connector.id),
        )
        binding.status, binding.last_error = "ready", None
        binding.generation += 1
        await binding.save()
    await invalidate(project.id)
    return {"in_use": True}


async def remove(project: Project, connector: DatabaseConnector) -> dict[str, Any]:
    """Revoke the connector (its key stops working, its tunnel closes). If the project used it, the binding goes back to what it was."""
    connector.status = "revoked"
    connector.enroll_hash = None
    connector.key_hash = None
    connector.local_port = None
    connector.local_secret = None
    await connector.save()
    binding = await ProjectDatabaseBinding.get_or_none(project_id=project.id)
    restored = None
    if binding is not None and binding.connection_ref == ref_of(connector.id):
        if connector.previous_ref:
            binding.connection_ref, binding.mode = (
                connector.previous_ref,
                connector.previous_mode or "external",
            )
            binding.generation += 1
            await binding.save()
            restored = "previous"
        else:
            await binding.delete()
            restored = "default"
        await invalidate(project.id)
    return {"removed": connector.id, "database": restored}


# ── what the API says ───────────────────────────────────────────────────────


def view(connector: DatabaseConnector, used: str | None) -> dict[str, Any]:
    info = connector.info or {}
    return {
        "id": connector.id,
        "name": connector.name,
        "status": connector.status,
        "in_use": used == connector.id,
        "version": connector.version,
        "database": {k: info[k] for k in ("server_version", "database", "user", "ssl") if k in info}
        or None,
        "host": {k: info[k] for k in ("hostname", "os", "arch") if k in info} or None,
        "connected_at": connector.connected_at.isoformat() if connector.connected_at else None,
        "last_seen_at": connector.last_seen_at.isoformat() if connector.last_seen_at else None,
        "last_error": connector.last_error,
        "enroll_expires_at": connector.enroll_expires_at.isoformat()
        if connector.status == "pending" and connector.enroll_expires_at
        else None,
        "created_at": connector.created_at.isoformat() if connector.created_at else None,
    }


def install_commands(server_url: str, token: str, install_url: str = INSTALL_URL) -> dict[str, str]:
    """What the owner runs next to their database, for each kind of machine. The database address is asked for there, never here."""
    server = server_url.rstrip("/")
    base = install_url.rstrip("/")
    enroll = f"pawabase-connector enroll --server {server} --token {token}"
    return {
        # A system service needs root (Administrator on Windows); enrolling the same way keeps the configuration where the service reads it.
        "unix": f"curl -fsSL {base}/install.sh | sh\nsudo {enroll}\nsudo pawabase-connector service install",
        "windows": f"irm {base}/install.ps1 | iex\n# in a PowerShell window opened as Administrator:\n{enroll}\npawabase-connector service install",
        "docker": (
            "docker run -d --name pawabase-connector --restart unless-stopped \\\n"
            "  -v pawabase-connector:/var/lib/pawabase-connector \\\n"
            f"  -e PAWABASE_SERVER={server} -e PAWABASE_CONNECTOR_TOKEN={token} \\\n"
            "  -e DATABASE_URL='postgres://user:password@your-db:5432/app' \\\n"
            "  ghcr.io/pawabase/pawabase-connector:latest"
        ),
        "token": token,
    }
