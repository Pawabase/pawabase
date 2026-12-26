"""Signatures as Standard Webhooks has them (standardwebhooks.com), for what is sent and what comes in."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets

PREFIX = "whsec_"


def new_secret() -> str:
    return PREFIX + base64.b64encode(secrets.token_bytes(32)).decode()


def key_of(secret: str) -> bytes:
    """The key in a ``whsec_…`` secret."""
    text = secret.removeprefix(PREFIX)
    try:
        return base64.b64decode(text + "=" * (-len(text) % 4), validate=True)
    except (binascii.Error, ValueError):
        return secret.encode()


def signed(secret: str, id_: str, at: int, body: bytes) -> str:
    """One entry of ``webhook-signature``."""
    return "v1," + base64.b64encode(hmac.new(key_of(secret), f"{id_}.{at}.".encode() + body, hashlib.sha256).digest()).decode()
