"""Keys derived from the instance's storage secret, one per purpose, so a value sealed for one opens nowhere else."""

from __future__ import annotations

import base64
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken


class SecretBox:
    """Encrypts small secrets (share link tokens) with a key derived from the service secret."""

    def __init__(self, secret: str) -> None:
        self._secret = secret.encode()

    def _fernet(self) -> Fernet:
        key = hmac.new(self._secret, b"storage_api:box", hashlib.sha256).digest()
        return Fernet(base64.urlsafe_b64encode(key))

    def seal(self, plaintext: str) -> str:
        return self._fernet().encrypt(plaintext.encode()).decode()

    def open(self, sealed: str) -> str:
        try:
            return self._fernet().decrypt(sealed.encode()).decode()
        except InvalidToken as exc:
            raise ValueError("the sealed value cannot be opened with this instance's secret") from exc
