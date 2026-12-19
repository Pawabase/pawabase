"""Data requests about one person: export what Pawabase holds about them, or erase it.

What this covers is what the auth service itself keeps: the profile, linked accounts, sessions, devices, passkeys, API keys,
organization memberships, the sign-in log and the requests they made with their token. It does **not** reach the rows an
application keeps in its own tables (an order, a review); the application owns those and has to export or delete them itself.

Erasing is final. The account is deleted the way an administrator deletes one, and then everything that could point back to the
person is cleared: their name, picture, phone and profile data, the sign-in log's address and device, and the request log's address,
device and user. Counts and timings stay, because they say nothing about who.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Any

from kessi.access.orgs.models import Membership, Organization, OrgAuditEvent
from kessi.container import Kessi
from kessi.credentials.user_keys.models import UserApiKey
from kessi.identity.accounts.models import Identity, LoginEvent, PasswordHistory, User
from kessi.identity.accounts.service import user_view
from kessi.identity.devices.models import Device
from kessi.identity.privacy.models import PrivacyRequest
from kessi.identity.sessions.models import SessionInfo
from kessi.identity.sessions.service import revoke_all
from kessi.security.mfa import service as mfa
from kessi.security.passkeys.models import Passkey

#: The most requests an export lists; the rest are counted.
EXPORT_REQUEST_LIMIT = 5000


def email_hash(email: str | None) -> str:
    """What the record keeps in place of the address: enough to answer "was this address handled?" without holding it."""
    return hashlib.sha256((email or "").strip().lower().encode()).hexdigest()


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def _picked(row: Any, names: tuple[str, ...]) -> dict[str, Any]:
    return {name: _iso(getattr(row, name, None)) for name in names}


async def export_user(k: Kessi, env: str, user: User) -> dict[str, Any]:
    """Everything the auth service holds about *user*, as plain JSON. Secrets (password hashes, keys, factors) are never included."""
    identities = await Identity.filter(user=user)
    sessions = await SessionInfo.filter(user=user).order_by("-created_at")
    devices = await Device.filter(user=user)
    passkeys = await Passkey.filter(user=user)
    keys = await UserApiKey.filter(user=user)
    memberships = await Membership.filter(user=user).prefetch_related("organization")
    events = await LoginEvent.filter(env=env, user_id=user.id).order_by("-id")
    logged = await k.nesto.requests(env, str(user.id), limit=EXPORT_REQUEST_LIMIT)
    requested, requests = int(logged.get("total", 0)), list(logged.get("data") or [])
    return {
        "exported_at": datetime.now(UTC).isoformat(),
        "environment": env,
        "profile": await user_view(user, admin=True),
        "linked_accounts": [
            _picked(
                i,
                ("provider", "subject", "email", "email_verified", "created_at", "last_sign_in_at"),
            )
            for i in identities
        ],
        "sessions": [
            _picked(
                s,
                (
                    "method",
                    "aal",
                    "ip",
                    "user_agent",
                    "created_at",
                    "last_refreshed_at",
                    "revoked_at",
                ),
            )
            for s in sessions
        ],
        "devices": [
            _picked(
                d,
                (
                    "label",
                    "user_agent",
                    "first_ip",
                    "last_ip",
                    "sign_ins",
                    "created_at",
                    "last_seen_at",
                ),
            )
            for d in devices
        ],
        "passkeys": [
            _picked(p, ("name", "device_type", "created_at", "last_used_at")) for p in passkeys
        ],
        "api_keys": [
            _picked(
                k,
                (
                    "name",
                    "prefix",
                    "scopes",
                    "created_at",
                    "expires_at",
                    "last_used_at",
                    "use_count",
                    "revoked_at",
                ),
            )
            for k in keys
        ],
        "organizations": [
            {
                "id": str(m.organization_id),
                "name": m.organization.name,
                "role": m.role,
                "joined_at": _iso(m.created_at),
            }
            for m in memberships
        ],
        "sign_in_history": [
            _picked(e, ("kind", "method", "success", "reason", "ip", "user_agent", "created_at"))
            for e in events
        ],
        "requests": {
            "total": requested,
            "listed": len(requests),
            "items": [
                {key: r.get(key) for key in ("method", "path", "status", "duration_ms", "ip", "country", "user_agent")} | {"at": r.get("started_at")}
                for r in requests
            ],
        },
        "not_included": "Rows your application keeps in its own tables (orders, reviews and the like) are the application's to export.",
    }


async def erase_user(k: Kessi, env: str, user: User) -> dict[str, int]:
    """Delete *user* and clear everything that could point back to them. Returns how many of each thing went."""
    uid = str(user.id)
    removed = {
        "sessions": await revoke_all(user),
        "linked_accounts": await Identity.filter(user=user).delete(),
        "passkeys": await Passkey.filter(user=user).delete(),
        "devices": await Device.filter(user=user).delete(),
        "api_keys": await UserApiKey.filter(user=user).delete(),
        "password_history": await PasswordHistory.filter(user=user).delete(),
        "memberships": await Membership.filter(user=user).delete(),
    }
    await mfa.disable(user)
    removed["sign_in_records"] = await LoginEvent.filter(env=env, user_id=user.id).update(
        user_id=None, email=None, ip=None, user_agent=None, reason=None
    )
    # The request log and the mail log are nesto's: it clears who made each request and the address of each message.
    removed.update(await k.nesto.erase(env, uid, user.email))
    org_ids = await Organization.filter(env=env).values_list("id", flat=True)
    removed["organization_activity"] = await OrgAuditEvent.filter(
        organization_id__in=list(org_ids), actor=uid
    ).update(actor_email=None)
    user.deleted_at = datetime.now(UTC)
    user.email = f"deleted+{user.id}@pawabase.invalid"
    user.username = f"deleted-{user.id}"
    user.name = ""
    user.avatar_url = None
    user.phone = None
    user.user_metadata = {}
    user.app_metadata = {}
    user.last_sign_in_ip = None
    user.is_active = False
    await user.save()
    return {name: int(count or 0) for name, count in removed.items()}


async def record(
    env: str,
    kind: str,
    user: User,
    *,
    requested_by: str,
    result: dict[str, Any],
    email: str | None = None,
) -> PrivacyRequest:
    return await PrivacyRequest.create(
        env=env,
        kind=kind,
        status="completed",
        subject_id=str(user.id),
        subject_hash=email_hash(email if email is not None else user.email),
        requested_by=requested_by,
        result=result,
        completed_at=datetime.now(UTC),
    )


def request_view(row: PrivacyRequest) -> dict[str, Any]:
    return {
        "id": row.id,
        "kind": row.kind,
        "status": row.status,
        "subject_id": row.subject_id,
        "subject_hash": row.subject_hash,
        "requested_by": row.requested_by,
        "result": row.result,
        "created_at": _iso(row.created_at),
        "completed_at": _iso(row.completed_at),
    }
