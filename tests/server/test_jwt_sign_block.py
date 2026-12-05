"""The crypto.jwt_sign block: signs with a key from a secret, adds iat/exp on request, never exposes the key."""

from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from pawabase_server.flows.blocks.data import JwtSign
from pawabase_server.flows.engine import FlowError


def _run(secrets):
    async def secret(name):
        return secrets.get(name)

    return SimpleNamespace(runtime=SimpleNamespace(secret=secret))


def _rsa_pair():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()).decode()
    return pem, key.public_key()


async def test_rs256_with_expiry_verifies_with_the_public_key():
    pem, public = _rsa_pair()
    out = await JwtSign().run({"claims": {"iss": "Iv23app"}, "secret": "APP_KEY", "algorithm": "RS256", "expires_in": 540}, _run({"APP_KEY": pem}))
    claims = jwt.decode(out.output, public, algorithms=["RS256"])
    assert claims["iss"] == "Iv23app"
    assert claims["exp"] - claims["iat"] == 600  # iat is set a minute back for clock skew


async def test_hs256_and_headers():
    out = await JwtSign().run({"claims": {"sub": "x"}, "secret": "S", "algorithm": "HS256", "headers": {"kid": "k1"}}, _run({"S": "shared"}))
    assert jwt.get_unverified_header(out.output)["kid"] == "k1"
    assert jwt.decode(out.output, "shared", algorithms=["HS256"])["sub"] == "x"


async def test_a_missing_secret_is_refused():
    with pytest.raises(FlowError) as err:
        await JwtSign().run({"claims": {"a": 1}, "secret": "NOPE"}, _run({}))
    assert err.value.code == "missing_secret"


async def test_claims_must_be_an_object():
    with pytest.raises(FlowError):
        await JwtSign().run({"claims": "text", "secret": "S", "algorithm": "HS256"}, _run({"S": "k"}))


async def test_a_bad_key_says_so():
    with pytest.raises(FlowError) as err:
        await JwtSign().run({"claims": {"a": 1}, "secret": "S", "algorithm": "RS256"}, _run({"S": "not a pem"}))
    assert err.value.code == "sign_failed"


# ── crypto.jwt_decode ──────────────────────────────────────────────────────

from pawabase_server.flows.blocks.data import JwtDecode  # noqa: E402


async def test_decode_verifies_with_the_public_key():
    pem, public = _rsa_pair()
    pub_pem = public.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    token = (await JwtSign().run({"claims": {"iss": "app", "aud": "x"}, "secret": "K", "expires_in": 60}, _run({"K": pem}))).output
    out = (await JwtDecode().run({"token": token, "secret": "PUB", "audience": "x", "issuer": "app"}, _run({"PUB": pub_pem}))).output
    assert out["valid"] and out["verified"] and out["claims"]["iss"] == "app"


async def test_decode_wrong_key_is_invalid_not_a_failed_run():
    pem, _ = _rsa_pair()
    _, other = _rsa_pair()
    other_pem = other.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    token = (await JwtSign().run({"claims": {"a": 1}, "secret": "K"}, _run({"K": pem}))).output
    out = (await JwtDecode().run({"token": token, "secret": "PUB"}, _run({"PUB": other_pem}))).output
    assert out["valid"] is False and out["verified"] is True and out["claims"] is None


async def test_decode_expired_token_is_invalid():
    token = jwt.encode({"exp": 1}, "s", algorithm="HS256")
    out = (await JwtDecode().run({"token": token, "secret": "S", "algorithms": ["HS256"], "leeway": 0}, _run({"S": "s"}))).output
    assert out["valid"] is False and "expired" in out["error"].lower()


async def test_decode_without_a_secret_reads_but_says_unverified():
    token = jwt.encode({"sub": "u1"}, "s", algorithm="HS256")
    out = (await JwtDecode().run({"token": token}, _run({}))).output
    assert out["valid"] and out["verified"] is False and out["claims"]["sub"] == "u1"


async def test_decode_garbage_and_none_algorithm():
    out = (await JwtDecode().run({"token": "not-a-token"}, _run({}))).output
    assert out["valid"] is False
    with pytest.raises(FlowError):
        await JwtDecode().run({"token": jwt.encode({"a": 1}, "s", algorithm="HS256"), "secret": "S", "algorithms": ["none"]}, _run({"S": "s"}))
