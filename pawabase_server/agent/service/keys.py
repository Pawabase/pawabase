"""The service's API keys: ``pbag_<id>_<secret>``, made on the command line, shown once, stored as a hash."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime

from pawabase_server.db.models import AgentKey

PREFIX = "pbag"
ROLES = ("admin", "read")


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


async def create_key(name: str, role: str = "admin") -> tuple[str, AgentKey]:
    """Make a key. The first value is the full key, which cannot be recovered afterwards."""
    if role not in ROLES:
        raise ValueError(f"a key's role is one of {', '.join(ROLES)}")
    if not name.strip():
        raise ValueError("a key needs a name")
    secret = secrets.token_urlsafe(32).replace("_", "x")
    key = await AgentKey.create(name=name.strip()[:120], secret_hash=_hash(secret), role=role)
    return f"{PREFIX}_{key.id}_{secret}", key


async def authenticate(raw: str | None) -> AgentKey | None:
    """The key a presented value belongs to, if it is a live one."""
    parts = (raw or "").strip().split("_", 2)
    if len(parts) != 3 or parts[0] != PREFIX:
        return None
    key = await AgentKey.get_or_none(id=parts[1])
    if key is None or key.revoked_at is not None:
        return None
    if not hmac.compare_digest(key.secret_hash, _hash(parts[2])):
        return None
    key.last_used_at = datetime.now(UTC)
    await key.save(update_fields=["last_used_at"])
    return key


async def revoke_key(ref: str) -> AgentKey | None:
    key = await AgentKey.get_or_none(id=ref) or await AgentKey.filter(name=ref).first()
    if key is None:
        return None
    if key.revoked_at is None:
        key.revoked_at = datetime.now(UTC)
        await key.save(update_fields=["revoked_at"])
    return key


def view(key: AgentKey) -> dict[str, object]:
    return {
        "id": key.id,
        "name": key.name,
        "role": key.role,
        "created_at": key.created_at.isoformat() if key.created_at else None,
        "last_used_at": key.last_used_at.isoformat() if key.last_used_at else None,
        "revoked_at": key.revoked_at.isoformat() if key.revoked_at else None,
    }
