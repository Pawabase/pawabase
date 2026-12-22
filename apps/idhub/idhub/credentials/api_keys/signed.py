"""Keys signed by the project's own key pair (made by Pawabase Cloud, or by ``deploy/setup.py`` on a lone instance).

The instance holds only the public half (``EDGE_PUBLIC_KEYS``), so it can check a key and never make one. Nothing is looked up: the
signature, the dates and the role are the whole answer.
"""

from __future__ import annotations

import base64
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROLES = ("anon", "authenticated", "service_role")


class Rejected(Exception):
    pass


def signers(entries: str) -> dict[str, Ed25519PublicKey]:
    found: dict[str, Ed25519PublicKey] = {}
    for entry in (e.strip() for e in entries.split(",")):
        if entry:
            kid, _, raw = entry.rpartition(":")
            found[kid] = Ed25519PublicKey.from_public_bytes(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    return found


def resolve(entries: str, raw: str) -> dict[str, Any]:
    try:
        signer = signers(entries)[str(jwt.get_unverified_header(raw).get("kid") or "")]
        claims = jwt.decode(raw, signer, algorithms=["EdDSA"], options={"verify_aud": False, "verify_iss": False, "require": ["exp"]}, leeway=5)
    except (KeyError, jwt.PyJWTError) as exc:
        raise Rejected("invalid API key") from exc
    if claims.get("role") not in ROLES:
        raise Rejected("invalid API key")
    return {
        "project_ref": "", "role": "service" if claims["role"] == "service_role" else "anon", "scopes": list(claims.get("scopes") or []),
        "allowed_ips": [], "allowed_routes": [], "key_id": str(claims.get("jti") or ""), "cors_origins": [], "ip_allowlist": [],
        "maintenance": {}, "expires_at": None,
    }
