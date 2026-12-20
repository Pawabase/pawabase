"""Encryption at rest for the providers' keys, with a key derived from the instance's secret."""

from __future__ import annotations

import base64
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken


class Box:
    """Seals a value so it can be opened only with this instance's secret."""

    def __init__(self, secret: str) -> None:
        key = hmac.new(secret.encode(), b"mindr:box", hashlib.sha256).digest()
        self._fernet = Fernet(base64.urlsafe_b64encode(key))

    def seal(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode()).decode()

    def open(self, sealed: str) -> str:
        try:
            return self._fernet.decrypt(sealed.encode()).decode()
        except InvalidToken as exc:
            raise ValueError("the sealed value cannot be opened with this instance's secret") from exc
