"""What the old server's identity tests imported, provided on top of kessi so they run unchanged in spirit.

Tokens are verified with kessi's published keys instead of the old per-environment HMAC secret; everything else is kessi's own code.
"""

from __future__ import annotations

from typing import Any

import jwt

from kessi.security.signing.service import USER_AUDIENCE

#: The JWKS the harness read after start-up, used by :func:`verify_user_token`.
JWKS: dict[str, Any] = {"keys": []}
ISSUER = "pawabase:akountz"
PUBLIC_URL = "http://gateway.test"


class TokenInvalid(Exception):
    pass


class ServiceError(Exception):
    """The old ServiceClient's error: the callee answered with an error status."""

    def __init__(self, status: int, body: Any, *, service: str = "") -> None:
        detail = body.get("detail") if isinstance(body, dict) else body
        super().__init__(f"{service or 'service'} answered {status}: {detail}")
        self.status = status
        self.body = body
        self.service = service


def peek_claims(token: str) -> dict[str, Any]:
    return jwt.decode(token, options={"verify_signature": False})


def verify_user_token(token: str, _secret: Any = None, *, env: str) -> dict[str, Any]:
    try:
        header = jwt.get_unverified_header(token)
        key = next(k for k in JWKS["keys"] if k["kid"] == header.get("kid"))
        claims = jwt.decode(token, jwt.PyJWK(key).key, algorithms=["EdDSA"], audience=USER_AUDIENCE, issuer=ISSUER, leeway=5)
    except (StopIteration, jwt.PyJWTError) as exc:
        raise TokenInvalid(str(exc)) from exc
    if claims.get("typ") != "access":
        raise TokenInvalid("not an access token")
    if claims.get("env") != env:
        raise TokenInvalid("token belongs to another environment")
    return claims
