"""The three kinds of token Pawabase signs.

* **Service tokens**: one service calling another. Short-lived and addressed to one
  audience.
* **Context tokens**: the gateway telling a service which environment and
  credential a request carries.
* **User tokens**: access tokens Accounts issues to your application's users, signed
  with a key derived per environment, so a token from ``development`` can never be
  used against ``production``.

All three are JWTs encoded with :mod:`sillo.helpers.jwt`.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Any

from sillo.helpers import jwt as sillo_jwt

from pawabase_server.core.context import PlatformContext

SERVICE_ISSUER_CLAIM = "svc"
USER_AUDIENCE = "authenticated"


class TokenInvalid(Exception):
    """A token was missing, expired, tampered with, or addressed elsewhere."""


def derive_env_secret(master: str, env: str) -> str:
    """The signing key for one environment's user tokens.

    Deterministic, so every service can verify without asking Accounts, and
    independent per environment, so compromising one key exposes one environment.
    """
    message = f"pawabase:user-token:{env}".encode()
    return hmac.new(master.encode(), message, hashlib.sha256).hexdigest()


def _decode(token: str, secret: str, audience: str | None = None) -> dict[str, Any]:
    try:
        return sillo_jwt.decode(token, secret, audience=audience, leeway=5)
    except sillo_jwt.TokenError as exc:
        raise TokenInvalid(str(exc)) from exc
    except Exception as exc:  # malformed input reaching PyJWT
        raise TokenInvalid("malformed token") from exc


# ── service tokens ──────────────────────────────────────────────────────────


def issue_service_token(
    secret: str,
    *,
    issuer: str,
    audience: str,
    subject: str | None = None,
    claims: dict[str, Any] | None = None,
    ttl: int = 60,
) -> str:
    """Mint a token for *issuer* to call *audience*.

    Args:
        secret: The installation's internal secret.
        issuer: The calling service.
        audience: The service being called.
        subject: Who the call is on behalf of, when it is on behalf of someone.
        claims: Extra claims.
        ttl: Lifetime in seconds. Keep it short: the token is re-minted per call.
    """
    now = int(time.time())
    payload: dict[str, Any] = {
        SERVICE_ISSUER_CLAIM: issuer,
        "aud": f"pawabase:{audience}",
        "iat": now,
        "exp": now + ttl,
        "jti": secrets.token_hex(8),
        "typ": "service",
    }
    if subject is not None:
        payload["sub"] = subject
    if claims:
        payload.update(claims)
    return sillo_jwt.encode(payload, secret)


def verify_service_token(token: str, secret: str, *, audience: str) -> dict[str, Any]:
    """Verify a service token addressed to *audience*. Raises :class:`TokenInvalid`."""
    claims = _decode(token, secret, audience=f"pawabase:{audience}")
    if claims.get("typ") != "service":
        raise TokenInvalid("not a service token")
    return claims


# ── context tokens ──────────────────────────────────────────────────────────


def issue_context_token(secret: str, context: PlatformContext, *, ttl: int = 60) -> str:
    """Sign *context* for forwarding to an internal service."""
    now = int(time.time())
    payload = {**context.to_claims(), "iat": now, "exp": now + ttl, "typ": "context"}
    return sillo_jwt.encode(payload, secret)


def verify_context_token(token: str, secret: str) -> PlatformContext:
    """Verify a context header. Raises :class:`TokenInvalid`."""
    claims = _decode(token, secret)
    if claims.get("typ") != "context":
        raise TokenInvalid("not a context token")
    return PlatformContext.from_claims(claims)


# ── user tokens ─────────────────────────────────────────────────────────────


def issue_user_token(
    master: str,
    *,
    env: str,
    user_id: str,
    jti: str,
    session_id: str,
    ttl: int = 900,
    email: str | None = None,
    roles: list[str] | None = None,
    permissions: list[str] | None = None,
    org: str | None = None,
    org_role: str | None = None,
    org_id: str | None = None,
    org_permissions: list[str] | None = None,
    org_teams: list[str] | None = None,
    org_app: dict[str, Any] | None = None,
    aal: str = "aal1",
    extra: dict[str, Any] | None = None,
    app: dict[str, Any] | None = None,
    actor: dict[str, Any] | None = None,
) -> str:
    """Mint a user access token for one environment.

    Args:
        master: The platform JWT master secret.
        env: The environment the token is valid for.
        user_id: The user's id, as ``sub``.
        jti: The token id. Accounts reuses the id Sillo's token family tracks, so
            revocation and rotation line up with Sillo's ``JWTToken`` rows.
        session_id: The Sillo token family, reported as ``sid``.
        ttl: Lifetime in seconds.
        email, roles, permissions, org: Identity claims services can use in
            policies without calling Accounts.
        org_role: The caller's role in ``org``: a built-in role (``owner``, ``admin``, ``member``, ``viewer``), one the
            environment defines, or one the organization defines for itself.
        org_id, org_permissions, org_teams, org_app: The organization's id, what the caller may do in it (its role's and
            teams' permissions, ``*`` for an owner), the teams they are in, and the organization's ``app_metadata``.
        aal: Authentication assurance level, ``aal2`` after MFA.
        extra: Additional public claims (``user_metadata``), as ``meta``. Users can
            edit these, so policies must not trust them.
        app: Administrator-controlled claims (``app_metadata``), as ``app``. Only
            admins can change them, so policies may rely on them.
        actor: Who is really calling when it is not a person: ``{"type": "machine", "kind": "agent", "name": …}``. Absent for people.
    """
    now = int(time.time())
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "aud": USER_AUDIENCE,
        "iss": "pawabase:akountz",
        "env": env,
        "sid": session_id,
        "jti": jti,
        "iat": now,
        "exp": now + ttl,
        "typ": "access",
        "aal": aal,
        "email": email,
        "roles": roles or [],
        "perms": permissions or [],
        "org": org,
        "org_role": org_role,
    }
    if org:
        payload["org_id"] = org_id
        payload["org_perms"] = org_permissions or []
        payload["org_teams"] = org_teams or []
        if org_app:
            payload["org_app"] = org_app
    if extra:
        payload["meta"] = extra
    if app:
        payload["app"] = app
    if actor:
        payload["actor"] = actor
    return sillo_jwt.encode(payload, derive_env_secret(master, env))


#: Tokens verified a moment ago, by ``(token, environment, master secret)``: the signature check is the dearest part of authenticating a
#: request, and the same token arrives on every request of a session. An entry lives until the token's own expiry or ``_VERIFIED_FOR``
#: seconds, whichever is sooner, so nothing is trusted for longer than the token itself allows.
_VERIFIED_FOR = 30.0
_VERIFIED_MAX = 4096
_verified: dict[tuple[str, str, str], tuple[float, dict[str, Any]]] = {}


def verify_user_token(token: str, master: str, *, env: str) -> dict[str, Any]:
    """Verify a user access token for *env*. Raises :class:`TokenInvalid`."""
    key = (token, env, master)
    hit = _verified.get(key)
    now = time.monotonic()
    if hit is not None and hit[0] > now:
        return dict(hit[1])
    claims = _decode(token, derive_env_secret(master, env), audience=USER_AUDIENCE)
    if claims.get("typ") != "access":
        raise TokenInvalid("not an access token")
    if claims.get("env") != env:
        raise TokenInvalid("token belongs to another environment")
    lifetime = min(_VERIFIED_FOR, float(claims.get("exp", 0)) - time.time())
    if lifetime > 0:
        if len(_verified) >= _VERIFIED_MAX:
            for stale in list(_verified)[: _VERIFIED_MAX // 2]:
                del _verified[stale]
        _verified[key] = (now + lifetime, dict(claims))
    return claims


def peek_claims(token: str) -> dict[str, Any] | None:
    """Unverified claims, used only to learn which environment a token names."""
    return sillo_jwt.get_unverified_claims(token)
