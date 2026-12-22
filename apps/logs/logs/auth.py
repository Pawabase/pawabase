"""Who may call the log service. Two kinds of caller, and nothing else:

* Studio (and Pawabase Cloud reading a total): a short-lived service-role token signed by the project's own key pair, the same one the Studio API takes.
* The instance's own services: one shared token, over the instance's private network. It is not exposed by the front door.
"""

from __future__ import annotations

import base64
import hmac
import time
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from sillo import HttpContext
from sillo.exceptions import HTTPException

from logs.settings import Settings

MAX_TOKEN_SECONDS = 15 * 60


def signers(entries: str) -> dict[str, Ed25519PublicKey]:
    found: dict[str, Ed25519PublicKey] = {}
    for entry in (e.strip() for e in entries.split(",")):
        if entry:
            kid, _, raw = entry.rpartition(":")
            found[kid] = Ed25519PublicKey.from_public_bytes(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    return found


def _bearer(ctx: HttpContext) -> str:
    header = ctx.headers.get("authorization") or ""
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return (ctx.headers.get("apikey") or ctx.query_params.get("apikey") or "").strip()


class Auth:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.keys = signers(settings.public_keys)

    def _claims(self, token: str) -> dict[str, Any] | None:
        try:
            signer = self.keys[str(jwt.get_unverified_header(token).get("kid") or "")]
            claims = jwt.decode(token, signer, algorithms=["EdDSA"], options={"verify_aud": False, "verify_iss": False, "require": ["exp"]}, leeway=5)
        except (KeyError, ValueError, jwt.PyJWTError):
            return None
        if claims.get("role") != "service_role" or claims["exp"] - time.time() > MAX_TOKEN_SECONDS:  # a token that lives for days is a key, not a session
            return None
        return claims

    def check(self, ctx: HttpContext) -> None:
        """Let the caller through when it holds a valid Studio token. An instance is one project: the key pair is the proof."""
        if self._claims(_bearer(ctx)) is None:
            raise HTTPException(status_code=401, detail="Open Studio again from your dashboard.")

    def sender(self, ctx: HttpContext) -> None:
        token = self.settings.token
        if not token or not hmac.compare_digest(_bearer(ctx).encode(), token.encode()):
            raise HTTPException(status_code=401, detail="That token may not send here.")
