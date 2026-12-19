"""Keys derived from the instance's storage secret, one per purpose and environment, so a value sealed for one opens nowhere else."""

from __future__ import annotations

import base64
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken


class SecretBox:
    """Encrypts small secrets (share link tokens) bound to the environment they belong to."""

    def __init__(self, secret: str) -> None:
        self._secret = secret.encode()

    def _fernet(self, env: str) -> Fernet:
        key = hmac.new(self._secret, f"binx:box:{env}".encode(), hashlib.sha256).digest()
        return Fernet(base64.urlsafe_b64encode(key))

    def seal(self, plaintext: str, env: str) -> str:
        return self._fernet(env).encrypt(plaintext.encode()).decode()

    def open(self, sealed: str, env: str) -> str:
        try:
            return self._fernet(env).decrypt(sealed.encode()).decode()
        except InvalidToken as exc:
            raise ValueError("the sealed value cannot be opened for this environment") from exc
