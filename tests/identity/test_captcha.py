"""Bot protection: always and adaptive modes, the built-in proof of work, hosted providers, outages, clearance, blocking and settings."""

import httpx
import pytest

from pawabase_server.identity import captcha

PASSWORD = "correct-horse-1"
ADMIN = "/admin/v1/envs/development"
BROWSER = {"user-agent": "Mozilla/5.0 (Macintosh) Safari/605.1"}


def headers(akz, **extra):
    return {**akz.headers(), **BROWSER, **extra}


async def sign_in(akz, email="ada@example.com", password=PASSWORD, **extra):
    return await akz.http.post(
        "/auth/v1/token",
        json={"grant_type": "password", "email": email, "password": password},
        headers=headers(akz, **extra),
    )


def puzzle(response):
    return response.json()["details"]["captcha"]


@pytest.fixture
def provider():
    """A stand-in for the hosted providers: ``answer`` is what the next verification returns, ``seen`` what was asked."""

    class Provider:
        answer: dict = {"success": True, "hostname": "app.example.com"}
        fail = False
        seen: list = []

    state = Provider()
    state.seen = []

    def handle(request: httpx.Request) -> httpx.Response:
        state.seen.append(dict(httpx.QueryParams(request.content.decode())))
        if state.fail:
            raise httpx.ConnectError("down", request=request)
        return httpx.Response(200, json=state.answer)

    captcha.CAPTCHA_TRANSPORT = httpx.MockTransport(handle)
    yield state
    captcha.CAPTCHA_TRANSPORT = None


# ── settings ─────────────────────────────────────────────────────────────────


def test_settings_are_checked_as_a_whole():
    assert captcha.clean({"mode": "always", "difficulty": 14}, strict=True) == {
        "mode": "always",
        "difficulty": 14,
    }
    with pytest.raises(ValueError) as refused:
        captcha.clean(
            {
                "mode": "sometimes",
                "provider": "turnstile",
                "hostnames": ["not a host"],
                "trusted_ips": ["nope"],
                "actions": {"login": "always"},
                "colour": 1,
            },
            strict=True,
        )
    message = str(refused.value)
    for part in (
        "captcha.mode",
        "not a hostname",
        "not an address",
        "captcha.actions.login",
        "captcha.colour is not a setting",
    ):
        assert part in message
    # A hosted provider needs both keys before it can be switched on.
    with pytest.raises(ValueError, match="site_key is needed"):
        captcha.clean({"mode": "always", "provider": "turnstile"}, strict=True)
    with pytest.raises(ValueError, match="block_score must be higher"):
        captcha.clean({"mode": "adaptive", "challenge_score": 60, "block_score": 50}, strict=True)
    conf = captcha.resolved({"mode": "adaptive", "actions": {"signup": "always", "recover": "off"}})
    assert [captcha.action_mode(conf, a) for a in ("signup", "signin", "recover")] == [
        "always",
        "adaptive",
        "off",
    ]
    assert captcha.public_view(captcha.resolved({}))["enabled"] is False


async def test_an_environment_without_captcha_behaves_as_before(akz):
    await akz.signup()
    assert (await sign_in(akz)).status_code == 200
    settings = (await akz.http.get("/auth/v1/settings", headers=akz.headers())).json()
    assert settings["captcha"]["enabled"] is False and settings["captcha"]["site_key"] is None


# ── the built-in proof of work ───────────────────────────────────────────────


async def test_always_mode_asks_for_a_solved_puzzle_and_gives_a_clearance(akz):
    await akz.signup()
    akz.api.auth = {"captcha": {"mode": "always", "difficulty": 10}}
    await akz.accounts.cache.delete("authcfg:development")

    asked = await sign_in(akz)
    assert asked.status_code == 403 and asked.json()["error"] == "captcha_required"
    challenge = puzzle(asked)
    assert (
        challenge["provider"] == "pawabase"
        and challenge["action"] == "signin"
        and challenge["bits"] == 10
    )

    token = captcha.solve(challenge)
    passed = await sign_in(akz, **{"x-captcha-token": token})
    assert passed.status_code == 200, passed.text
    clearance = passed.headers["x-captcha-clearance"]

    # The same answer cannot be used twice.
    again = await sign_in(akz, **{"x-captcha-token": token})
    assert again.status_code == 403 and again.json()["error"] == "captcha_failed"
    assert again.json()["details"]["reason"] == "already used"
    # The clearance stands in for a check, for the browser that earned it only.
    assert (await sign_in(akz, **{"x-captcha-clearance": clearance})).status_code == 200
    other = await akz.http.post(
        "/auth/v1/token",
        json={"email": "ada@example.com", "password": PASSWORD},
        headers={
            **akz.headers(),
            "user-agent": "Mozilla/5.0 (Windows) Firefox/130",
            "x-captcha-clearance": clearance,
        },
    )
    assert other.status_code == 403


async def test_a_puzzle_is_bound_to_its_action_its_issuer_and_its_difficulty(akz):
    akz.api.auth = {"captcha": {"mode": "always", "difficulty": 10}}
    store = captcha.store_of(akz.accounts)
    for_signup = captcha.issue_challenge(akz.accounts, "development", "signup", 10)
    verdict = await captcha.verify_pow(
        akz.accounts, store, "development", "signin", captcha.solve(for_signup), min_bits=10
    )
    assert not verdict.ok and verdict.reason == "solved for another action"

    easy = captcha.issue_challenge(akz.accounts, "development", "signin", 10)
    verdict = await captcha.verify_pow(
        akz.accounts, store, "development", "signin", captcha.solve(easy), min_bits=14
    )
    assert not verdict.ok and verdict.reason == "too easy for this request"

    forged = captcha.issue_challenge(akz.accounts, "production", "signin", 10)
    verdict = await captcha.verify_pow(
        akz.accounts, store, "development", "signin", captcha.solve(forged), min_bits=10
    )
    assert not verdict.ok and verdict.reason == "not issued here"

    good = captcha.issue_challenge(akz.accounts, "development", "signin", 10)
    body, signature = good["challenge"].split(".")
    wrong = await captcha.verify_pow(
        akz.accounts, store, "development", "signin", f"pow1.{body}.{signature}.1", min_bits=10
    )
    assert not wrong.ok and wrong.reason in ("wrong answer", "already used")
    assert captcha.leading_zero_bits(bytes([0, 0b00010000])) == 11


async def test_the_token_may_travel_in_the_body_and_only_password_sign_in_is_asked(akz):
    session = await akz.signup()
    akz.api.auth = {"captcha": {"mode": "always", "difficulty": 10}}
    await akz.accounts.cache.delete("authcfg:development")
    asked = await sign_in(akz)
    token = captcha.solve(puzzle(asked))
    in_body = await akz.http.post(
        "/auth/v1/token",
        json={"email": "ada@example.com", "password": PASSWORD, "captcha_token": token},
        headers=headers(akz),
    )
    assert in_body.status_code == 200
    # Keeping a session alive is not a sign-in a bot can abuse: it is never asked.
    refreshed = await akz.http.post(
        "/auth/v1/token",
        json={"grant_type": "refresh_token", "refresh_token": session["refresh_token"]},
        headers=headers(akz),
    )
    assert refreshed.status_code == 200, refreshed.text


async def test_each_action_can_be_protected_on_its_own(akz):
    akz.api.auth = {
        "captcha": {"mode": "always", "difficulty": 10, "actions": {"signup": "off"}},
        "anonymous_enabled": True,
    }
    created = await akz.http.post(
        "/auth/v1/signup",
        json={"email": "ada@example.com", "password": PASSWORD},
        headers=headers(akz),
    )
    assert created.status_code == 201
    for path, body, action in (
        ("/auth/v1/recover", {"email": "ada@example.com"}, "recover"),
        ("/auth/v1/magic-link", {"email": "ada@example.com"}, "magic_link"),
        ("/auth/v1/verify/request", {"email": "ada@example.com"}, "verify_resend"),
        ("/auth/v1/anonymous", {}, "anonymous"),
    ):
        asked = await akz.http.post(path, json=body, headers=headers(akz))
        assert asked.status_code == 403 and puzzle(asked)["action"] == action, path
        done = await akz.http.post(
            path,
            json=body,
            headers=headers(akz, **{"x-captcha-token": captcha.solve(puzzle(asked))}),
        )
        assert done.status_code in (200, 201), (path, done.text)
    assert len(akz.api.mail) >= 2  # the reset and the magic link went out once the check passed


async def test_a_server_and_a_trusted_address_are_never_asked(akz):
    from pawabase_server.core.context import CONTEXT_HEADER, PlatformContext
    from pawabase_server.core.tokens import issue_context_token

    await akz.signup()
    akz.api.auth = {"captcha": {"mode": "always", "trusted_ips": ["203.0.113.0/24"]}}
    await akz.accounts.cache.delete("authcfg:development")
    service = {
        CONTEXT_HEADER: issue_context_token(
            akz.settings.internal_secret, PlatformContext(env="development", role="service")
        )
    }
    by_server = await akz.http.post(
        "/auth/v1/token", json={"email": "ada@example.com", "password": PASSWORD}, headers=service
    )
    assert by_server.status_code == 200
    assert (await sign_in(akz, **{"x-forwarded-for": "203.0.113.9"})).status_code == 200
    assert (await sign_in(akz, **{"x-forwarded-for": "198.51.100.9"})).status_code == 403


# ── adaptive ─────────────────────────────────────────────────────────────────


async def test_adaptive_mode_leaves_people_alone_until_an_address_misbehaves(akz):
    await akz.signup()
    akz.api.auth = {
        "captcha": {"mode": "adaptive", "difficulty": 10, "challenge_score": 30, "block_score": 95}
    }
    await akz.accounts.cache.delete("authcfg:development")
    attacker = {"x-forwarded-for": "198.51.100.7"}
    assert (await sign_in(akz, **attacker)).status_code == 200  # an ordinary sign-in: nothing asked

    statuses = [(await sign_in(akz, password="wrong", **attacker)).status_code for _ in range(12)]
    assert (
        statuses[0] == 400 and statuses[-1] == 403
    )  # wrong passwords, then a check before any more guesses
    asked = await sign_in(akz, **attacker)
    assert asked.status_code == 403 and asked.json()["error"] == "captcha_required"
    # The riskier the address (it kept asking without answering), the harder the puzzle.
    assert puzzle(asked)["bits"] > 10

    # Someone else, at another address, is still not asked.
    assert (await sign_in(akz, **{"x-forwarded-for": "198.51.100.200"})).status_code == 200
    # And the real person, behind the misbehaving address, gets in by solving it.
    solved = await sign_in(akz, **attacker, **{"x-captcha-token": captcha.solve(puzzle(asked))})
    assert solved.status_code == 200


async def test_trying_many_accounts_from_one_address_is_noticed(akz):
    akz.api.auth = {"captcha": {"mode": "adaptive", "challenge_score": 30, "block_score": 101}}
    address = {"x-forwarded-for": "198.51.100.44"}
    seen = []
    for index in range(12):
        seen.append((await sign_in(akz, email=f"person{index}@example.com", **address)).status_code)
    assert seen[0] == 400 and 403 in seen
    store = captcha.store_of(akz.accounts)
    risk = await captcha.assess(
        store,
        captcha.resolved(akz.api.auth["captcha"]),
        "development",
        "signin",
        "198.51.100.44",
        "x@example.com",
        "Mozilla/5.0",
    )
    assert risk.score >= 30 and any("different accounts" in reason for reason in risk.reasons)
    # A script that names itself, or says nothing, starts with points against it.
    scripted = await captcha.assess(
        store,
        captcha.resolved({}),
        "development",
        "signin",
        "192.0.2.1",
        None,
        "python-requests/2.32",
    )
    silent = await captcha.assess(
        store, captcha.resolved({}), "development", "signin", "192.0.2.2", None, None
    )
    assert scripted.score == 12 and silent.score == 15


async def test_an_address_that_keeps_going_is_blocked_and_can_be_unblocked(akz):
    await akz.signup()
    akz.api.auth = {
        "captcha": {
            "mode": "adaptive",
            "challenge_score": 20,
            "block_score": 40,
            "block_minutes": 5,
        }
    }
    await akz.accounts.cache.delete("authcfg:development")
    address = {"x-forwarded-for": "2001:db8:aa:bb:1::7"}
    last = None
    for _ in range(14):
        last = await sign_in(akz, password="wrong", **address)
        if last.status_code == 429:
            break
    assert last.status_code == 429 and last.json()["error"] == "too_many_attempts"
    assert 0 < int(last.headers["retry-after"]) <= 300
    # A neighbour in the same IPv6 /64 is the same subscriber.
    assert (await sign_in(akz, **{"x-forwarded-for": "2001:db8:aa:bb:ffff::1"})).status_code == 429

    overview = await akz.admin.get(f"{ADMIN}/captcha")
    assert [row["address"] for row in overview["blocked"]] == ["2001:db8:aa:bb::/64"]
    assert overview["stats"]["totals"]["blocked"] >= 1
    assert any(event["reason"].startswith("blocked") for event in overview["recent"])
    assert "secret_key" not in overview["settings"]

    await akz.admin.delete(f"{ADMIN}/captcha/blocks/2001:db8:aa:bb::/64")
    assert (await sign_in(akz, **address)).status_code == 200
    assert (await akz.admin.get(f"{ADMIN}/captcha"))["blocked"] == []


# ── hosted providers ─────────────────────────────────────────────────────────

TURNSTILE = {"mode": "always", "provider": "turnstile", "site_key": "0x4AAA", "secret_key": "shh"}


async def test_a_hosted_provider_is_asked_and_its_answer_is_checked(akz, provider):
    await akz.signup()
    akz.api.auth = {"captcha": {**TURNSTILE, "hostnames": ["*.example.com"]}}
    await akz.accounts.cache.delete("authcfg:development")
    settings = (await akz.http.get("/auth/v1/settings", headers=akz.headers())).json()["captcha"]
    assert (
        settings["provider"] == "turnstile"
        and settings["site_key"] == "0x4AAA"
        and "secret_key" not in settings
    )

    asked = await sign_in(akz)
    assert puzzle(asked) == {
        "provider": "turnstile",
        "site_key": "0x4AAA",
        "action": "signin",
        "provider_action": "signin",
    }

    provider.answer = {"success": True, "hostname": "app.example.com", "action": "signin"}
    assert (
        await sign_in(akz, **{"x-captcha-token": "tok-1", "x-forwarded-for": "198.51.100.3"})
    ).status_code == 200
    assert provider.seen[-1] == {"secret": "shh", "response": "tok-1", "remoteip": "198.51.100.3"}
    # A token is spent once, without asking the provider again.
    calls = len(provider.seen)
    assert (await sign_in(akz, **{"x-captcha-token": "tok-1"})).json()["details"][
        "reason"
    ] == "already used or expired"
    assert len(provider.seen) == calls

    for answer, reason in (
        ({"success": True, "hostname": "evil.test"}, "solved on another site"),
        (
            {"success": True, "hostname": "app.example.com", "action": "signup"},
            "solved for another action",
        ),
        (
            {
                "success": True,
                "hostname": "app.example.com",
                "challenge_ts": "2020-01-01T00:00:00Z",
            },
            "already used or expired",
        ),
        ({"success": False, "error-codes": ["invalid-input-response"]}, "not solved"),
    ):
        provider.answer = answer
        refused = await sign_in(akz, **{"x-captcha-token": f"tok-{reason}"})
        assert refused.status_code == 403 and refused.json()["details"]["reason"] == reason


async def test_a_scoring_provider_refuses_low_scores(akz, provider):
    await akz.signup()
    akz.api.auth = {
        "captcha": {
            "mode": "always",
            "provider": "recaptcha",
            "site_key": "k",
            "secret_key": "s",
            "min_score": 0.6,
        }
    }
    await akz.accounts.cache.delete("authcfg:development")
    provider.answer = {"success": True, "score": 0.3, "action": "signin"}
    assert (await sign_in(akz, **{"x-captcha-token": "low"})).json()["details"][
        "reason"
    ] == "scored as automated"
    provider.answer = {"success": True, "score": 0.9, "action": "signin"}
    assert (await sign_in(akz, **{"x-captcha-token": "high"})).status_code == 200


async def test_when_the_provider_is_down_the_built_in_puzzle_takes_over(akz, provider):
    await akz.signup()
    akz.api.auth = {"captcha": {**TURNSTILE, "fail_mode": "fallback", "difficulty": 10}}
    await akz.accounts.cache.delete("authcfg:development")
    provider.fail = True
    first = await sign_in(akz, **{"x-captcha-token": "tok-a"})
    assert first.status_code == 403 and puzzle(first)["provider"] == "pawabase"
    # A proof of work is not a way round a provider that is working: it is accepted only once the circuit is open.
    early = await sign_in(akz, **{"x-captcha-token": captcha.solve(puzzle(first))})
    assert early.status_code == 403
    for name in ("tok-b", "tok-c"):
        await sign_in(akz, **{"x-captcha-token": name})
    assert await captcha.provider_down(captcha.store_of(akz.accounts), "development")
    asked = await sign_in(akz)
    assert puzzle(asked)["provider"] == "pawabase"
    assert (
        await sign_in(akz, **{"x-captcha-token": captcha.solve(puzzle(asked))})
    ).status_code == 200
    health = (await akz.admin.get(f"{ADMIN}/captcha"))["health"]
    assert health == {
        "provider": "turnstile",
        "reachable": False,
        "keys_rejected": False,
        "counting": "this process",
    }


async def test_fail_open_lets_people_in_and_fail_closed_does_not(akz, provider):
    await akz.signup()
    provider.fail = True
    akz.api.auth = {"captcha": {**TURNSTILE, "fail_mode": "open"}}
    await akz.accounts.cache.delete("authcfg:development")
    assert (await sign_in(akz, **{"x-captcha-token": "t1"})).status_code == 200

    akz.api.auth = {"captcha": {**TURNSTILE, "fail_mode": "closed"}}
    await akz.accounts.cache.delete("authcfg:development")
    closed = await sign_in(akz, **{"x-captcha-token": "t2"})
    assert closed.status_code == 503 and closed.json()["error"] == "captcha_unavailable"


async def test_wrong_keys_are_reported_not_blamed_on_the_visitor(akz, provider):
    await akz.signup()
    akz.api.auth = {"captcha": {**TURNSTILE, "fail_mode": "closed"}}
    await akz.accounts.cache.delete("authcfg:development")
    provider.answer = {"success": False, "error-codes": ["invalid-input-secret"]}
    assert (await sign_in(akz, **{"x-captcha-token": "t"})).status_code == 503
    assert (await akz.admin.get(f"{ADMIN}/captcha"))["health"]["keys_rejected"] is True
    tested = await akz.admin.get(f"{ADMIN}/captcha/keys")
    assert tested["ok"] is False and "does not accept" in tested["message"]
    provider.answer = {"success": False, "error-codes": ["invalid-input-response"]}
    assert (await akz.admin.get(f"{ADMIN}/captcha/keys"))["ok"] is True
    assert (await akz.admin.get(f"{ADMIN}/captcha"))["health"]["keys_rejected"] is False


# ── asking ahead ─────────────────────────────────────────────────────────────


async def test_a_page_can_ask_whether_a_check_is_needed_before_submitting(akz):
    akz.api.auth = {
        "captcha": {"mode": "adaptive", "difficulty": 10, "actions": {"signup": "always"}}
    }
    ahead = await akz.http.post(
        "/auth/v1/captcha/challenge", json={"action": "signin"}, headers=headers(akz)
    )
    assert ahead.status_code == 200 and ahead.json()["required"] is False
    for_signup = (
        await akz.http.post(
            "/auth/v1/captcha/challenge", json={"action": "signup"}, headers=headers(akz)
        )
    ).json()
    assert for_signup["required"] is True and for_signup["captcha"]["provider"] == "pawabase"
    made = await akz.http.post(
        "/auth/v1/signup",
        json={
            "email": "new@example.com",
            "password": PASSWORD,
            "captcha_token": captcha.solve(for_signup["captcha"]),
        },
        headers=headers(akz),
    )
    assert made.status_code == 201, made.text
    stats = (await akz.admin.get(f"{ADMIN}/captcha"))["stats"]
    assert stats["totals"]["passed"] == 1 and stats["by_action"]["signup"]["passed"] == 1
    assert len(stats["series"]) == 24
