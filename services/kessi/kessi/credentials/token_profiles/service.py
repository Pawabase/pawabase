"""Guided, declarative integration tokens, isolated from Pawabase access tokens."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from typing import Any, Literal

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from kessi.access.orgs import access as org_access
from kessi.access.rbac import service as rbac

RESERVED = {"sub", "iss", "aud", "iat", "exp", "nbf", "jti", "sid", "env", "typ", "profile", "aal"}
SOURCES = {
    "user.id",
    "user.email",
    "user.name",
    "user.email_verified",
    "user.avatar_url",
    "organization.slug",
    "organization.id",
    "organization.app_metadata",
    "membership.role",
    "membership.permissions",
    "membership.teams",
    "roles",
    "permissions",
    "session.aal",
}


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
    kind: Literal["source", "value"] = "source"
    source: str = "user.id"
    value: Any = None
    required: bool = False
    fallback: Any = None

    @model_validator(mode="after")
    def validate_claim(self):
        if self.name in RESERVED:
            raise ValueError(f"{self.name} is managed by Pawabase")
        if (
            self.kind == "source"
            and self.source not in SOURCES
            and not re.fullmatch(
                r"user\.app_metadata\.[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*", self.source
            )
        ):
            raise ValueError("choose a supported claim source")
        return self


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{0,62}$")
    description: str = Field(default="", max_length=300)
    audience: str = Field(min_length=1, max_length=255)
    ttl: int = Field(default=300, ge=30, le=3600, strict=True)
    enabled: bool = True
    require_org: bool = False
    require_mfa: bool = False
    claims: list[Claim] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def validate_profile(self):
        if self.audience.strip() != self.audience or not self.audience.strip():
            raise ValueError("audience must not be blank or padded with spaces")
        names = [claim.name for claim in self.claims]
        if len(names) != len(set(names)):
            raise ValueError("claim names must be unique")
        if len(json.dumps(self.model_dump(), allow_nan=False).encode()) > 16384:
            raise ValueError("profile exceeds 16 KB")
        return self


def clean(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or len(value) > 50:
        raise ValueError("use a list of up to 50 token profiles")
    try:
        profiles = [Profile.model_validate(item) for item in value]
    except ValidationError as exc:
        raise ValueError(str(exc)) from exc
    if len({p.name for p in profiles}) != len(profiles):
        raise ValueError("token profile names must be unique")
    return [p.model_dump() for p in profiles]


def signing_key(master: str, env: str) -> Ed25519PrivateKey:
    seed = hmac.new(
        master.encode(), f"pawabase:integration:v1:{env}".encode(), hashlib.sha256
    ).digest()
    return Ed25519PrivateKey.from_private_bytes(seed)


def jwks(master: str, env: str) -> dict[str, Any]:
    raw = (
        signing_key(master, env)
        .public_key()
        .public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    )
    return {
        "keys": [
            {
                "kty": "OKP",
                "crv": "Ed25519",
                "alg": "EdDSA",
                "use": "sig",
                "kid": hashlib.sha256(raw).hexdigest()[:24],
                "x": base64.urlsafe_b64encode(raw).rstrip(b"=").decode(),
            }
        ]
    }


def issuer(config) -> str:
    return f"{config.public_url.rstrip('/')}/auth/v1/token-profiles/{config.env}"


def render(profile: Profile, context: dict[str, Any]) -> dict[str, Any]:
    result = {}
    for claim in profile.claims:
        value = claim.value
        if claim.kind == "source":
            value = context
            for part in claim.source.split("."):
                value = value.get(part) if isinstance(value, dict) else None
            if value is None:
                value = claim.fallback
        if value is None and claim.required:
            raise ValueError(f"required claim {claim.name!r} has no value")
        result[claim.name] = value
    if len(json.dumps(result, allow_nan=False).encode()) > 8192:
        raise ValueError("resolved claims exceed 8 KB; include fewer fields")
    return result


async def context_for(config, user, *, org=None, aal="aal1"):
    access = await org_access.access_in(config.env, user, org)
    if org and access is None:
        raise ValueError("the user is no longer a member of this organization")
    return {
        "user": {
            "id": str(user.id),
            "email": user.email,
            "name": user.name,
            "avatar_url": user.avatar_url,
            "email_verified": user.email_verified_at is not None,
            "app_metadata": user.app_metadata or {},
        },
        "organization": {
            "slug": org if access else None,
            "id": str(access.org.id) if access else None,
            "app_metadata": (access.org.app_metadata or {}) if access else {},
        },
        "membership": {
            "role": access.role if access else None,
            "permissions": access.permissions if access else [],
            "teams": access.teams if access else [],
        },
        "roles": await rbac.roles_of(user),
        "permissions": await rbac.permissions_of(user),
        "session": {"aal": aal},
    }


def issue(master, config, profile, context, *, user_id, session_id):
    if not profile.enabled:
        raise ValueError("this token profile is disabled")
    if profile.require_org and not context["organization"]["slug"]:
        raise ValueError("this profile requires an organization session")
    if profile.require_mfa and context["session"]["aal"] != "aal2":
        raise ValueError("this profile requires multi-factor authentication")
    now = int(time.time())
    payload = {
        **render(profile, context),
        "sub": str(user_id),
        "iss": issuer(config),
        "aud": profile.audience,
        "iat": now,
        "nbf": now,
        "exp": now + profile.ttl,
        "jti": secrets.token_urlsafe(16),
        "sid": session_id,
        "env": config.env,
        "typ": "integration",
        "profile": profile.name,
        "aal": context["session"]["aal"],
    }
    token = jwt.encode(
        payload,
        signing_key(master, config.env),
        algorithm="EdDSA",
        headers={"kid": jwks(master, config.env)["keys"][0]["kid"]},
    )
    return {
        "token": token,
        "token_type": "bearer",
        "expires_in": profile.ttl,
        "expires_at": payload["exp"],
        "audience": profile.audience,
    }
