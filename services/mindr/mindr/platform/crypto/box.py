"""Encryption at rest for the providers' keys, with a key of its own for every environment derived from the instance's secret."""

from __future__ import annotations

import base64
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken


class Box:
    """A value sealed for one environment cannot be opened for another."""

    def __init__(self, secret: str) -> None:
        self._secret = secret.encode()
        self._held: dict[str, Fernet] = {}

    def _fernet(self, env: str) -> Fernet:
        if env not in self._held:
            key = hmac.new(self._secret, f"mindr:{env}:box".encode(), hashlib.sha256).digest()
            self._held[env] = Fernet(base64.urlsafe_b64encode(key))
        return self._held[env]

    def seal(self, plaintext: str, env: str) -> str:
        return self._fernet(env).encrypt(plaintext.encode()).decode()

    def open(self, sealed: str, env: str) -> str:
        try:
            return self._fernet(env).decrypt(sealed.encode()).decode()
        except InvalidToken as exc:
            raise ValueError("the sealed value cannot be opened with this instance's secret") from exc
