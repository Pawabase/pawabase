"""Signing and verifying tokens.

Every token kessi hands out (a person's access token, a machine's token, an API key) is an EdDSA JWT. Other services verify them with
the public keys at ``/.well-known/jwks.json``, in their own code, without calling kessi. The ``env`` claim ties a token to one
environment: a service refuses a token whose environment differs from the API key's.
"""

from __future__ import annotations

import base64
import time
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from kessi.platform.crypto.box import SecretBox
from kessi.platform.ids import new_ulid, utcnow
from kessi.security.signing.models import SigningKey

#: The ``iss`` and ``aud`` of people's and machines' access tokens: the old server's values, so app code reading them is unchanged.
ISSUER = "pawabase:akountz"
USER_AUDIENCE = "authenticated"
#: The ``aud`` of API keys.
KEY_AUDIENCE = "pawabase"
#: How long the active key and the public keys are cached in a process.
CACHE_SECONDS = 30.0


class TokenInvalid(Exception):
    """A token was missing, expired, tampered with, or addressed elsewhere."""


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class Signer:
    def __init__(self, box: SecretBox, issuer: str) -> None:
        self.box = box
        self.issuer = issuer
        self._active: tuple[float, str, Ed25519PrivateKey] | None = None
        self._public: dict[str, tuple[float, Ed25519PublicKey | None]] = {}

    async def rotate(self) -> SigningKey:
        """Make a new signing key. Older keys keep verifying until they are retired."""
        private = Ed25519PrivateKey.generate()
        pem = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        raw = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        kid = new_ulid().lower()
        jwk = {"kty": "OKP", "crv": "Ed25519", "x": _b64u(raw), "kid": kid, "use": "sig", "alg": "EdDSA"}
        await SigningKey.filter(active=True).update(active=False)
        key = await SigningKey.create(kid=kid, private_key=self.box.seal(pem.decode()), public_jwk=jwk, active=True)
        self._active = None
        return key

    async def retire(self, kid: str) -> bool:
        """Stop a key verifying: every token it signed stops working."""
        updated = await SigningKey.filter(kid=kid, active=False, retired_at=None).update(retired_at=utcnow())
        self._public.pop(kid, None)
        return bool(updated)

    async def _signing_key(self) -> tuple[str, Ed25519PrivateKey]:
        now = time.monotonic()
        if self._active is not None and self._active[0] > now:
            return self._active[1], self._active[2]
        key = await SigningKey.filter(active=True).order_by("-created_at").first()
        if key is None:
            key = await self.rotate()
        private = serialization.load_pem_private_key(self.box.open(key.private_key).encode(), password=None)
        assert isinstance(private, Ed25519PrivateKey)
        self._active = (now + CACHE_SECONDS, key.kid, private)
        return key.kid, private

    async def _public_key(self, kid: str) -> Ed25519PublicKey | None:
        now = time.monotonic()
        hit = self._public.get(kid)
        if hit is not None and hit[0] > now:
            return hit[1]
        key = await SigningKey.get_or_none(kid=kid, retired_at=None)
        public = jwt.PyJWK(key.public_jwk).key if key else None
        self._public[kid] = (now + CACHE_SECONDS, public)
        return public

    async def jwks(self) -> dict[str, Any]:
        if not await SigningKey.filter(active=True).exists():
            await self.rotate()
        keys = await SigningKey.filter(retired_at=None).order_by("-created_at")
        return {"keys": [k.public_jwk for k in keys]}

    async def sign(self, claims: dict[str, Any], *, ttl: int | None) -> str:
        kid, private = await self._signing_key()
        issued = int(time.time())
        body: dict[str, Any] = {"iss": self.issuer, "iat": issued, **claims}
        if ttl:
            body["exp"] = issued + ttl
        return jwt.encode(body, private, algorithm="EdDSA", headers={"kid": kid})

    async def verify(self, token: str, *, audience: str) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise TokenInvalid("malformed token") from exc
        public = await self._public_key(str(header.get("kid") or ""))
        if public is None:
            raise TokenInvalid("unknown signing key")
        try:
            return jwt.decode(token, public, algorithms=["EdDSA"], audience=audience, issuer=self.issuer, leeway=5)
        except jwt.ExpiredSignatureError as exc:
            raise TokenInvalid("expired") from exc
        except jwt.PyJWTError as exc:
            raise TokenInvalid(str(exc)) from exc

    @staticmethod
    def peek(token: str) -> dict[str, Any]:
        """Unverified claims: only to learn which session or user a token names before verifying it another way."""
        try:
            return jwt.decode(token, options={"verify_signature": False})
        except jwt.PyJWTError:
            return {}


async def verify_access_token(signer: Signer, token: str, *, env: str) -> dict[str, Any]:
    """A person's or machine's access token for *env*. Raises :class:`TokenInvalid`."""
    claims = await signer.verify(token, audience=USER_AUDIENCE)
    if claims.get("typ") != "access":
        raise TokenInvalid("not an access token")
    if claims.get("env") != env:
        raise TokenInvalid("token belongs to another environment")
    return claims
