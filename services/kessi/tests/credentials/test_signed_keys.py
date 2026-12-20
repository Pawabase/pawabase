"""Keys signed by the project's key pair are checked with the public half alone."""

from __future__ import annotations

import base64
import json
import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from kessi.credentials.api_keys import signed


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def key_for(private: Ed25519PrivateKey, *, role="service_role", exp=600, kid="k1") -> str:
    now = int(time.time())
    head = b64(json.dumps({"alg": "EdDSA", "typ": "JWT", "kid": kid}).encode())
    body = b64(json.dumps({"jti": "j1", "role": role, "exp": now + exp, "nbf": now - 5}).encode())
    return f"{head}.{body}.{b64(private.sign(f'{head}.{body}'.encode()))}"


@pytest.fixture
def pair():
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return private, f"k1:{b64(public)}"


def test_a_signed_key_resolves_without_any_lookup(pair):
    private, entries = pair
    info = signed.resolve(entries, key_for(private))
    assert info["role"] == "service" and info["key_id"] == "j1"
    assert signed.resolve(entries, key_for(private, role="anon"))["role"] == "anon"


def test_expired_foreign_unknown_and_malformed_keys_are_refused(pair):
    private, entries = pair
    for bad in (key_for(private, exp=-60), key_for(Ed25519PrivateKey.generate()), key_for(private, kid="other"), key_for(private, role="root"), "a.b.c"):
        with pytest.raises(signed.Rejected):
            signed.resolve(entries, bad)
