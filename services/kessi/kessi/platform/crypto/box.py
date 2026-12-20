"""Secrets derived from the instance secret: encryption at rest and signed, timed links.

One instance secret is set when the instance is made. Every key kessi needs is derived from it with a label, so a leaked link key
cannot decrypt TOTP secrets.
"""

from __future__ import annotations

import base64
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken
from sillo.helpers.signing import URLSafeTimedSerializer


def derive(secret: str, label: str) -> str:
    return hmac.new(secret.encode(), f"kessi:{label}".encode(), hashlib.sha256).hexdigest()


class SecretBox:
    """Encrypts small secrets (signing keys, TOTP secrets, provider client secrets) for storage."""

    def __init__(self, secret: str, label: str = "box") -> None:
        key = hashlib.sha256(derive(secret, label).encode()).digest()
        self._fernet = Fernet(base64.urlsafe_b64encode(key))

    def seal(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode()).decode()

    def open(self, sealed: str) -> str:
        try:
            return self._fernet.decrypt(sealed.encode()).decode()
        except InvalidToken as exc:
            raise ValueError("the sealed value cannot be opened with this instance's secret") from exc


class Keys:
    """Every derived key kessi signs or encrypts with."""

    def __init__(self, secret: str) -> None:
        self.secret = secret
        self.box = SecretBox(secret, "box")
        self.signing_box = SecretBox(secret, "signing-keys")

    def purpose_secret(self, purpose: str) -> str:
        return derive(self.secret, purpose)

    def serializer(self, purpose: str) -> URLSafeTimedSerializer:
        """A timed signer for one purpose (links, OAuth state)."""
        return URLSafeTimedSerializer(self.purpose_secret("links"), salt=f"kessi:{purpose}")

    def mac(self, purpose: str, message: str) -> str:
        return hmac.new(self.purpose_secret(purpose).encode(), message.encode(), hashlib.sha256).hexdigest()
