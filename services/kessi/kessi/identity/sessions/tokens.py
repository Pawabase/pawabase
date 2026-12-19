"""Minting a session's tokens.

* The **access token** is an Ed25519 JWT any service verifies with the JWKS. Its claims are the old server's, one for one: ``sub``,
  ``env``, ``sid``, ``jti``, ``typ``, ``aal``, ``email``, ``roles``, ``perms``, ``org``, ``org_role``, ``org_id``, ``org_perms``,
  ``org_teams``, ``org_app``, ``meta``, ``app``, ``actor``.
* The **refresh token** only ever comes back to kessi, so it is an HMAC JWT signed with a key derived for the environment: a refresh
  token from ``staging`` can never refresh a ``production`` session.

Each issued token is recorded in :class:`SessionToken`, so a refresh token is single-use and its reuse revokes the family.
"""

from __future__ import annotations

import secrets
import time
from datetime import timedelta
from typing import Any

import jwt

from kessi.container import Kessi
from kessi.identity.sessions.models import SessionToken
from kessi.platform.ids import utcnow
from kessi.security.signing.service import USER_AUDIENCE

REFRESH_AUDIENCE = "kessi:refresh"
#: Claims every access token carries, even when empty (the old server's token always had them).
ALWAYS = frozenset({"aal", "email", "roles", "perms", "org", "org_role"})


class RefreshRefused(ValueError):
    """The refresh token is invalid, expired, revoked, or was already used (the last two end the session)."""

    def __init__(self, message: str, *, theft: bool = False) -> None:
        super().__init__(message)
        self.theft = theft


async def access_token(k: Kessi, *, env: str, subject: str, jti: str, family: str, ttl: int, claims: dict[str, Any]) -> str:
    body: dict[str, Any] = {
        "sub": subject,
        "aud": USER_AUDIENCE,
        "env": env,
        "sid": family,
        "jti": jti,
        "typ": "access",
        **{key: value for key, value in claims.items() if value is not None or key in ALWAYS},
    }
    return await k.signer.sign(body, ttl=ttl)


def _refresh_secret(k: Kessi, env: str) -> str:
    return k.keys.env_secret(env, "refresh")


def refresh_token(k: Kessi, *, env: str, subject: str, jti: str, ttl: int) -> str:
    now = int(time.time())
    body = {"sub": subject, "aud": REFRESH_AUDIENCE, "env": env, "jti": jti, "typ": "refresh", "iat": now, "exp": now + ttl}
    return jwt.encode(body, _refresh_secret(k, env), algorithm="HS256")


def read_refresh(k: Kessi, env: str, token: str) -> dict[str, Any]:
    """The refresh token's claims, signature checked (expiry is checked against the recorded row)."""
    try:
        claims = jwt.decode(token, _refresh_secret(k, env), algorithms=["HS256"], audience=REFRESH_AUDIENCE, options={"verify_exp": False})
    except jwt.PyJWTError as exc:
        raise RefreshRefused("Invalid refresh token") from exc
    if claims.get("typ") != "refresh" or claims.get("env") != env:
        raise RefreshRefused("Invalid refresh token")
    return claims


async def _record(user_id: str, family: str, access: tuple[str, int], refresh: tuple[str, int]) -> None:
    now = utcnow()
    for kind, (jti, ttl) in (("access", access), ("refresh", refresh)):
        await SessionToken.create(user_id=user_id, family=family, jti=jti, kind=kind, expires_at=now + timedelta(seconds=ttl))


async def issue_pair(k: Kessi, *, env: str, user_id: str, access_ttl: int, refresh_ttl: int, family: str | None = None) -> dict[str, str]:
    """A new family (or a new pair in *family*): the ids of both tokens and the refresh token itself."""
    family = family or secrets.token_hex(32)
    access_jti, refresh_jti = secrets.token_hex(16), secrets.token_hex(16)
    await _record(user_id, family, (access_jti, access_ttl), (refresh_jti, refresh_ttl))
    return {
        "family": family,
        "access_jti": access_jti,
        "refresh_token": refresh_token(k, env=env, subject=user_id, jti=refresh_jti, ttl=refresh_ttl),
    }


async def revoke_family(family: str) -> int:
    return await SessionToken.filter(family=family, revoked=False).update(revoked=True)


async def rotate(k: Kessi, *, env: str, user_id: str, token: str, access_ttl: int, refresh_ttl: int) -> dict[str, str]:
    """Spend *token* and issue the family's next pair. A revoked or already-used token revokes the family (likely theft)."""
    claims = read_refresh(k, env, token)
    if claims.get("sub") != user_id:
        raise RefreshRefused("Invalid refresh token")
    row = await SessionToken.get_or_none(jti=str(claims.get("jti") or ""))
    if row is None or row.kind != "refresh" or row.user_id != user_id:
        raise RefreshRefused("Unknown refresh token")
    if row.revoked:
        await revoke_family(row.family)
        raise RefreshRefused("Token family has been revoked — possible token theft", theft=True)
    if row.consumed_at is not None:
        await revoke_family(row.family)
        raise RefreshRefused("Refresh token already consumed — possible token theft", theft=True)
    if row.expires_at <= utcnow():
        raise RefreshRefused("Refresh token expired")
    if not await SessionToken.filter(id=row.id, consumed_at=None).update(consumed_at=utcnow()):
        await revoke_family(row.family)  # a concurrent refresh used it first: the same token twice
        raise RefreshRefused("Refresh token already consumed — possible token theft", theft=True)
    return await issue_pair(k, env=env, user_id=user_id, access_ttl=access_ttl, refresh_ttl=refresh_ttl, family=row.family)


async def family_of(token_jti: str) -> str | None:
    row = await SessionToken.get_or_none(jti=token_jti)
    return row.family if row else None
