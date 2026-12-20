"""Minting, resolving and revoking API keys.

Every service resolves the keys it receives through ``POST /internal/v1/keys/resolve`` (via ``packages/gatekit``, which caches the answer
and shares one lookup between concurrent requests). A revoked key is added to the Redis set ``pawabase:revoked_keys`` at once, so
services drop it from their caches without waiting.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sillo.auth.apikey import generate_api_key, hash_api_key
from sillo.exceptions import HTTPException

from kessi.container import Kessi
from kessi.control.settings import service as instance_settings
from kessi.credentials.api_keys import signed
from kessi.credentials.api_keys.models import ApiKey
from kessi.platform.errors import require_room
from kessi.platform.ids import utcnow

ROLES = ("publishable", "secret")
PREFIX = {"publishable": "pb_pk", "secret": "pb_sk"}
#: How often a key's last-used time is written, so a busy key is not an UPDATE per request.
USAGE_WRITE_INTERVAL = timedelta(seconds=60)


class KeyRejected(Exception):
    """Unknown, revoked or expired. The message is safe to show the caller."""


async def create_key(
    k: Kessi,
    name: str,
    role: str,
    *,
    scopes: list[str] | None = None,
    expires_at: datetime | None = None,
    allowed_ips: list[str] | None = None,
    allowed_routes: list[str] | None = None,
    created_by: str | None = None,
    max_keys: int = 0) -> tuple[str, ApiKey]:
    if role not in ROLES:
        raise HTTPException(status_code=422, detail="role is publishable or secret")
    if max_keys:
        require_room("max_api_keys", max_keys, await ApiKey.filter(revoked_at=None).count())
    full, _raw, digest = generate_api_key(prefix=PREFIX[role])
    key = await ApiKey.create(
        name=name,
        role=role,
        prefix=full[:14],
        key_hash=digest,
        publishable_value=full if role == "publishable" else None,
        scopes=scopes or [],
        expires_at=expires_at,
        allowed_ips=allowed_ips or [],
        allowed_routes=allowed_routes or [],
        created_by=created_by)
    return full, key


async def ensure_default_keys(k: Kessi, *, created_by: str | None = None) -> dict[str, str | None]:
    """A publishable and a secret key, unless they exist. Returns the new plaintexts (once)."""
    made: dict[str, str | None] = {"publishable": None, "secret": None}
    for role, label in (("publishable", "Default publishable key"), ("secret", "Default secret key")):
        held = await ApiKey.filter(role=role, revoked_at=None)
        if any(key.expires_at is None or key.expires_at > utcnow() for key in held):
            continue
        made[role], _ = await create_key(k, label, role, created_by=created_by)
    return made


async def resolve(k: Kessi, raw: str) -> dict[str, Any]:
    """What *raw* allows. Raises :class:`KeyRejected`."""
    if signed.signers(k.settings.edge_public_keys) and raw.count(".") == 2:
        try:
            return {**signed.resolve(k.settings.edge_public_keys, raw), "project_ref": k.settings.project_ref}
        except signed.Rejected as exc:
            raise KeyRejected(str(exc)) from exc
    key = await ApiKey.get_or_none(key_hash=hash_api_key(raw))
    now = utcnow()
    if key is None or key.revoked_at is not None or (key.expires_at is not None and key.expires_at <= now):
        raise KeyRejected("invalid API key")
    if key.last_used_at is None or now - key.last_used_at > USAGE_WRITE_INTERVAL:
        await ApiKey.filter(id=key.id).update(last_used_at=now, use_count=key.use_count + 1)
    held = await instance_settings.row()
    settings = held.settings or {}
    return {
        "project_ref": k.settings.project_ref,
        "role": "service" if key.role == "secret" else "anon",
        "scopes": key.scopes or [],
        "allowed_ips": key.allowed_ips or [],
        "allowed_routes": key.allowed_routes or [],
        "key_id": str(key.id),
        "cors_origins": settings.get("cors_origins", []),
        "ip_allowlist": settings.get("ip_allowlist", []),
        "maintenance": settings.get("maintenance") or {},
        "expires_at": key.expires_at.isoformat() if key.expires_at else None,
    }


async def revoke(k: Kessi, key: ApiKey) -> None:
    key.revoked_at = utcnow()
    await key.save(update_fields=["revoked_at"])
    await k.events.revoke_key(str(key.id))
    await k.emit("api_key.revoked", {"key_id": str(key.id), "name": key.name})


def view(key: ApiKey) -> dict[str, Any]:
    return {
        "id": str(key.id),
        "name": key.name,
        "role": key.role,
        "prefix": key.prefix,
        "value": key.publishable_value,
        "scopes": key.scopes or [],
        "allowed_ips": key.allowed_ips or [],
        "allowed_routes": key.allowed_routes or [],
        "expires_at": key.expires_at.isoformat() if key.expires_at else None,
        "revoked_at": key.revoked_at.isoformat() if key.revoked_at else None,
        "last_used_at": key.last_used_at.isoformat() if key.last_used_at else None,
        "use_count": key.use_count,
        "created_by": key.created_by,
        "created_at": key.created_at.isoformat() if key.created_at else None,
    }
