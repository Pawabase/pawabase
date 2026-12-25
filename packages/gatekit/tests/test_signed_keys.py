"""A key signed by the project's own key pair is checked with the public half alone, and never asks idhub."""

import base64
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from gatekit.kit import GateSettings, Kit, KeyRejected


def pair():
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return private, base64.urlsafe_b64encode(public).decode().rstrip("=")


def sign(private, kid="k1", **claims):
    body = {"role": "service_role", "jti": "j1", "exp": int(time.time()) + 60, **claims}
    return jwt.encode(body, private, algorithm="EdDSA", headers={"kid": kid})


def kit(public, kid="k1"):
    return Kit(GateSettings("http://idhub.invalid", "svc", public_keys=f"{kid}:{public}"))


async def test_a_signed_key_resolves_without_idhub():
    private, public = pair()
    info = await kit(public).resolve(sign(private, scopes=["rest:read"]))
    assert info["role"] == "service" and info["scopes"] == ["rest:read"] and info["key_id"] == "j1"
    assert (await kit(public).resolve(sign(private, role="anon")))["role"] == "anon"


@pytest.mark.parametrize("bad", ["expired", "other_pair", "unknown_kid", "bad_role", "garbage"])
async def test_a_key_that_is_not_the_projects_is_refused(bad):
    private, public = pair()
    other, _ = pair()
    token = {
        "expired": sign(private, exp=int(time.time()) - 60),
        "other_pair": sign(other),
        "unknown_kid": sign(private, kid="k9"),
        "bad_role": sign(private, role="root"),
        "garbage": "a.b.c",
    }[bad]
    with pytest.raises(KeyRejected):
        await kit(public).resolve(token)


async def test_a_revoked_signed_key_is_refused():
    private, public = pair()
    k = kit(public)
    k._revoked = {"j1"}
    with pytest.raises(KeyRejected):
        await k.resolve(sign(private))


async def test_a_checked_key_is_remembered_but_not_past_its_expiry_or_a_revocation(monkeypatch):
    private, public = pair()
    k, now = kit(public), time.time()
    key = sign(private, exp=int(now) + 30)
    first = await k.resolve(key)
    monkeypatch.setattr(jwt, "decode", lambda *_, **__: pytest.fail("the signature was checked again"))
    assert await k.resolve(key) is first
    k._revoked = {"j1"}
    with pytest.raises(KeyRejected):
        await k.resolve(key)
    k._revoked = set()
    monkeypatch.undo()
    monkeypatch.setattr(time, "time", lambda: now + 36)
    assert k._remembered(key) is None
