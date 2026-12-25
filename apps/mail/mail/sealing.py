"""Sealing the provider's password or key at rest, with a key made from the instance secret."""

from __future__ import annotations

import base64
import functools

from sillo.helpers.crypto import decrypt, derive_key, encrypt

SECRET_PREFIX = "secret://"
#: Fixed, so the same instance secret always opens what it sealed.
_SALT = b"pawabase:secrets:v1"


@functools.lru_cache(maxsize=8)
def _key(secret: str) -> bytes:
    raw, _ = derive_key(secret, salt=_SALT, iterations=200_000)
    return base64.urlsafe_b64encode(raw)


def seal(secret: str, plaintext: str) -> str:
    return encrypt(plaintext, _key(secret))


def unseal(secret: str, sealed: str) -> str:
    return decrypt(sealed, _key(secret))


def is_reference(value: object) -> bool:
    """Whether *value* names one of the project's secrets (``secret://NAME``) instead of holding the value."""
    return isinstance(value, str) and value.startswith(SECRET_PREFIX)


def reference_name(value: str) -> str:
    return value[len(SECRET_PREFIX) :]
