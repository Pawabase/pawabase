import time

import pytest

from pawabase_server.core import tokens
from pawabase_server.core.context import PlatformContext
from pawabase_server.core.tokens import TokenInvalid, issue_context_token, verify_context_token

SECRET = "s" * 40


@pytest.fixture(autouse=True)
def fresh():
    tokens._issued.clear()
    tokens._verified.clear()


def test_the_same_context_is_signed_once_and_reused():
    ctx = PlatformContext(env="e", role="anon", key_id="k", scopes=("a", "b"), project_id="p")
    first = issue_context_token(SECRET, ctx)
    assert issue_context_token(SECRET, ctx) == first
    assert len(tokens._issued) == 1


def test_a_different_context_or_secret_gets_its_own_token():
    a = issue_context_token(SECRET, PlatformContext(env="e"))
    assert issue_context_token(SECRET, PlatformContext(env="f")) != a
    assert issue_context_token("t" * 40, PlatformContext(env="e")) != a


def test_a_token_is_replaced_when_half_its_life_is_gone(monkeypatch):
    ctx = PlatformContext(env="e")
    now = [1_000_000.0]
    monkeypatch.setattr(tokens.time, "time", lambda: now[0])
    first = issue_context_token(SECRET, ctx, ttl=60)
    now[0] += 29
    assert issue_context_token(SECRET, ctx, ttl=60) == first
    now[0] += 2
    assert issue_context_token(SECRET, ctx, ttl=60) != first


def test_verify_returns_the_same_context_and_caches():
    ctx = PlatformContext(env="e", role="service", key_id="k", scopes=("x",), project_id="p", environments=("e", "f"))
    token = issue_context_token(SECRET, ctx)
    assert verify_context_token(token, SECRET) == ctx
    assert verify_context_token(token, SECRET) == ctx
    assert len(tokens._verified) == 1


def test_verify_still_refuses_bad_tokens_and_never_caches_them():
    with pytest.raises(TokenInvalid):
        verify_context_token("garbage", SECRET)
    good = issue_context_token(SECRET, PlatformContext(env="e"))
    with pytest.raises(TokenInvalid):
        verify_context_token(good, "other-secret-" + "x" * 30)
    assert not tokens._verified


def test_a_cached_verification_is_not_trusted_past_the_tokens_expiry(monkeypatch):
    token = issue_context_token(SECRET, PlatformContext(env="e"), ttl=60)
    verify_context_token(token, SECRET)  # remembered
    decoded = []
    real_decode = tokens._decode
    monkeypatch.setattr(tokens, "_decode", lambda *a, **k: decoded.append(1) or real_decode(*a, **k))
    verify_context_token(token, SECRET)
    assert decoded == []  # while it lives, the cache answers
    real = time.time()
    monkeypatch.setattr(tokens.time, "time", lambda: real + 120)
    verify_context_token(token, SECRET)
    assert decoded == [1]  # past its expiry, the token is checked again, not trusted from memory
