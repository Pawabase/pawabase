"""Bot protection on any form: the widget's challenge, redeeming a solved check for a pass, siteverify for the form's backend."""

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest

from pawabase_server.core.context import CONTEXT_HEADER, PlatformContext
from pawabase_server.core.tokens import issue_context_token
from pawabase_server.identity import captcha

PASSWORD = "correct-horse-1"
ADMIN = "/admin/v1/envs/development"
BROWSER = {
    "user-agent": "Mozilla/5.0 (Macintosh) Safari/605.1",
    "origin": "https://app.example.com",
}


def page(akz, **extra):
    return {**akz.headers(), **BROWSER, **extra}


def server(akz):
    return {
        CONTEXT_HEADER: issue_context_token(
            akz.settings.internal_secret, PlatformContext(env="development", role="service")
        )
    }


async def configure(akz, **settings):
    akz.api.auth = {"captcha": settings} if settings else {}
    await akz.accounts.cache.delete("authcfg:development")


async def earn(akz, action="contact", **headers):
    """What the widget does: ask, solve, redeem."""
    asked = await akz.http.post(
        "/auth/v1/captcha/challenge", json={"action": action}, headers=page(akz, **headers)
    )
    assert asked.status_code == 200, asked.text
    challenge = asked.json()["captcha"]
    token = captcha.solve(challenge) if challenge["provider"] == "pawabase" else None
    redeemed = await akz.http.post(
        "/auth/v1/captcha/redeem",
        json={"action": action, "token": token},
        headers=page(akz, **headers),
    )
    return asked.json(), redeemed


async def verify(akz, token, **fields):
    return (
        await akz.http.post(
            "/auth/v1/captcha/siteverify", json={"response": token, **fields}, headers=server(akz)
        )
    ).json()


async def test_the_widget_script_is_served_to_any_page(akz):
    response = await akz.http.get("/auth/v1/captcha/widget.js", headers=akz.headers())
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/javascript")
    assert "max-age" in response.headers["cache-control"]
    assert "pawabaseCaptcha" in response.text and "searchNonce" in response.text


async def test_a_form_earns_a_pass_and_its_backend_verifies_it_once(akz):
    asked, redeemed = await earn(akz)
    # Protection does not need to be switched on for a form: a page that shows the widget wants it.
    assert (
        asked["required"] is True
        and asked["captcha"]["provider"] == "pawabase"
        and asked["captcha"]["action"] == "contact"
    )
    assert redeemed.status_code == 200, redeemed.text
    granted = redeemed.json()
    assert granted["pass"].startswith("pbc1.") and granted["action"] == "contact"

    result = await verify(akz, granted["pass"], action="contact", remoteip="203.0.113.5")
    assert (
        result["success"] is True
        and result["action"] == "contact"
        and result["hostname"] == "app.example.com"
    )
    assert (
        result["provider"] == "pawabase"
        and 0 < result["score"] <= 1
        and result["error-codes"] == []
    )
    assert result["challenge_ts"].endswith("Z")
    again = await verify(akz, granted["pass"])
    assert again["success"] is False and again["error-codes"] == ["timeout-or-duplicate"]


async def test_a_pass_for_another_form_is_refused_without_spending_it(akz):
    _, redeemed = await earn(akz, "newsletter")
    token = redeemed.json()["pass"]
    wrong = await verify(akz, token, action="contact")
    assert wrong["success"] is False and wrong["error-codes"] == ["action-mismatch"]
    assert (await verify(akz, token, action="newsletter"))["success"] is True


async def test_siteverify_speaks_turnstiles_language(akz):
    assert (await verify(akz, None))["error-codes"] == ["missing-input-response"]
    assert (await verify(akz, "pbc1.forged"))["error-codes"] == ["invalid-input-response"]
    _, redeemed = await earn(akz)
    # Turnstile's client libraries post a form.
    form = await akz.http.post(
        "/auth/v1/captcha/siteverify",
        content=f"response={redeemed.json()['pass']}&remoteip=203.0.113.5",
        headers={**server(akz), "content-type": "application/x-www-form-urlencoded"},
    )
    assert form.status_code == 200 and form.json()["success"] is True
    # A pass shown from another address than the one that earned it scores lower.
    _, other = await earn(akz, **{"x-forwarded-for": "198.51.100.1"})
    near = await verify(akz, other.json()["pass"], remoteip="203.0.113.99")
    assert near["success"] is True and near["same_address"] is False and near["score"] <= 0.75


async def test_siteverify_is_for_servers_only(akz):
    _, redeemed = await earn(akz)
    refused = await akz.http.post(
        "/auth/v1/captcha/siteverify", json={"response": redeemed.json()["pass"]}, headers=page(akz)
    )
    assert refused.status_code == 403 and refused.json()["error"] == "secret_key_required"


async def test_a_wrong_answer_comes_back_with_a_fresh_puzzle(akz):
    asked = await akz.http.post(
        "/auth/v1/captcha/challenge", json={"action": "contact"}, headers=page(akz)
    )
    challenge = asked.json()["captcha"]
    body, signature = challenge["challenge"].split(".")
    wrong = await akz.http.post(
        "/auth/v1/captcha/redeem",
        json={"action": "contact", "token": f"pow1.{body}.{signature}.7"},
        headers=page(akz),
    )
    if wrong.status_code == 200:  # 7 happened to be an answer: one chance in a thousand
        return
    assert wrong.status_code == 403 and wrong.json()["error"] == "captcha_failed"
    fresh = wrong.json()["details"]["captcha"]
    assert fresh["provider"] == "pawabase" and fresh["salt"] != challenge["salt"]
    # Redeeming with nothing at all is a plain request for a check.
    empty = await akz.http.post(
        "/auth/v1/captcha/redeem", json={"action": "contact"}, headers=page(akz)
    )
    assert empty.status_code == 403 and empty.json()["error"] == "captcha_required"


async def test_form_names_are_checked(akz):
    for bad in ("Contact", "has space", "x" * 40, "../etc"):
        refused = await akz.http.post(
            "/auth/v1/captcha/challenge", json={"action": bad}, headers=page(akz)
        )
        assert refused.status_code == 422, bad


async def test_adaptive_forms_cost_almost_nothing_until_an_address_floods_them(akz):
    await configure(akz, mode="adaptive", difficulty=16, challenge_score=30, block_score=101)
    address = {"x-forwarded-for": "198.51.100.30"}
    first, _ = await earn(akz, **address)
    assert first["mode"] == "adaptive" and first["captcha"]["bits"] == captcha.POW_MIN_BITS
    for _ in range(16):
        await earn(akz, **address)
    later = (
        await akz.http.post(
            "/auth/v1/captcha/challenge", json={"action": "contact"}, headers=page(akz, **address)
        )
    ).json()
    assert later["captcha"]["bits"] >= 16
    # Another visitor is not affected.
    other = (
        await akz.http.post(
            "/auth/v1/captcha/challenge",
            json={"action": "contact"},
            headers=page(akz, **{"x-forwarded-for": "198.51.100.31"}),
        )
    ).json()
    assert other["captcha"]["bits"] == captcha.POW_MIN_BITS


async def test_a_pass_from_another_site_is_not_issued(akz):
    await configure(akz, hostnames=["*.example.com"])
    _, good = await earn(akz)
    assert good.status_code == 200
    _, elsewhere = await earn(akz, origin="https://evil.test")
    assert (
        elsewhere.status_code == 403
        and elsewhere.json()["details"]["reason"] == "not one of your sites"
    )


async def test_a_trusted_address_gets_a_pass_without_work(akz):
    await configure(akz, trusted_ips=["203.0.113.0/24"])
    asked, redeemed = await earn(akz, **{"x-forwarded-for": "203.0.113.4"})
    assert asked["required"] is False and asked["captcha"]["provider"] == "none"
    assert redeemed.status_code == 200
    assert (await verify(akz, redeemed.json()["pass"]))["provider"] == "trusted"


async def test_the_same_widget_protects_an_auth_form(akz):
    await akz.signup()
    await configure(akz, mode="always", difficulty=10)
    _, redeemed = await earn(akz, "signin")
    signed_in = await akz.http.post(
        "/auth/v1/token",
        json={"email": "ada@example.com", "password": PASSWORD},
        headers=page(akz, **{"x-captcha-token": redeemed.json()["pass"]}),
    )
    assert signed_in.status_code == 200, signed_in.text
    # A pass earned for a contact form does not open sign-in.
    _, contact = await earn(akz, "contact")
    refused = await akz.http.post(
        "/auth/v1/token",
        json={"email": "ada@example.com", "password": PASSWORD},
        headers=page(akz, **{"x-captcha-token": contact.json()["pass"]}),
    )
    assert (
        refused.status_code == 403
        and refused.json()["details"]["reason"] == "solved for another action"
    )


async def test_forms_are_counted_on_their_own(akz):
    await earn(akz, "contact")
    await earn(akz, "contact")
    await earn(akz, "newsletter")
    stats = (await akz.admin.get(f"{ADMIN}/captcha"))["stats"]
    assert stats["by_action"]["forms"]["passed"] == 3
    assert stats["forms"]["contact"]["passed"] == 2 and stats["forms"]["newsletter"]["passed"] == 1


@pytest.fixture
def provider():
    seen = []
    answer = {"success": True, "hostname": "app.example.com"}

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(dict(httpx.QueryParams(request.content.decode())))
        return httpx.Response(200, json=answer)

    captcha.CAPTCHA_TRANSPORT = httpx.MockTransport(handle)
    yield answer, seen
    captcha.CAPTCHA_TRANSPORT = None


async def test_with_a_hosted_provider_the_widget_shows_its_check_and_the_pass_says_so(
    akz, provider
):
    answer, seen = provider
    await configure(
        akz,
        mode="always",
        provider="recaptcha",
        site_key="site",
        secret_key="shh",
        recaptcha_version="v3",
        min_score=0.5,
    )
    asked = (
        await akz.http.post(
            "/auth/v1/captcha/challenge", json={"action": "contact-us"}, headers=page(akz)
        )
    ).json()
    assert asked["captcha"] == {
        "provider": "recaptcha",
        "site_key": "site",
        "action": "contact-us",
        "provider_action": "contact_us",
        "recaptcha_version": "v3",
    }
    answer.update({"score": 0.9, "action": "contact_us"})
    redeemed = await akz.http.post(
        "/auth/v1/captcha/redeem",
        json={"action": "contact-us", "token": "g-token"},
        headers=page(akz, **{"x-forwarded-for": "198.51.100.8"}),
    )
    assert redeemed.status_code == 200, redeemed.text
    assert seen[-1] == {"secret": "shh", "response": "g-token", "remoteip": "198.51.100.8"}
    assert (await verify(akz, redeemed.json()["pass"], action="contact-us"))[
        "provider"
    ] == "recaptcha"
    # The built-in puzzle is no way round a provider that is working.
    puzzle = captcha.issue_challenge(akz.accounts, "development", "contact-us", 10)
    refused = await akz.http.post(
        "/auth/v1/captcha/redeem",
        json={"action": "contact-us", "token": captcha.solve(puzzle)},
        headers=page(akz),
    )
    assert refused.status_code == 403


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_widgets_solver_finds_answers_the_server_accepts(tmp_path):
    """The widget's own search (the code its Web Workers run) against the server's check."""
    widget = Path(captcha.__file__).parent / "static" / "captcha.js"
    probe = tmp_path / "probe.cjs"
    probe.write_text(
        "globalThis.window = globalThis;"
        "globalThis.document = { currentScript: null, readyState: 'complete', getElementsByTagName: () => [], querySelectorAll: () => [] };"
        "globalThis.location = { href: 'https://app.example.com/' };"
        f"require({json.dumps(str(widget))});"
        "const [salt, bits] = process.argv.slice(2);"
        "console.log(window.pawabaseCaptcha._searchNonce(salt, Number(bits), 0, 1, 1 << 24));"
    )
    for bits in (10, 14, 17):
        salt = f"saltySalt{bits}AbCdEfGhIjKl"
        nonce = int(
            subprocess.run(
                ["node", str(probe), salt, str(bits)], capture_output=True, text=True, check=True
            ).stdout
        )
        assert nonce >= 0
        assert (
            captcha.leading_zero_bits(hashlib.sha256(f"{salt}:{nonce}".encode()).digest()) >= bits
        )
        # And it is the first answer, as the server's own search finds it.
        expected = next(
            n
            for n in range(1 << 24)
            if captcha.leading_zero_bits(hashlib.sha256(f"{salt}:{n}".encode()).digest()) >= bits
        )
        assert nonce == expected


async def test_a_form_refused_for_a_blocked_address_is_listed_as_a_refusal(akz):
    """A block on the widget's redeem is counted in the statistics and shown under Activity, as one on a sign-in route is."""
    await configure(akz, mode="adaptive")
    address = "198.51.100.77"
    store = captcha.store_of(akz.accounts)
    await store.put(f"development:block:{captcha.address_key(address)}", "1", 300)
    refused = await akz.http.post(
        "/auth/v1/captcha/redeem",
        json={"action": "contact", "token": "anything"},
        headers=page(akz, **{"x-forwarded-for": address}),
    )
    assert refused.status_code in (403, 429), refused.text
    overview = await akz.admin.get(f"{ADMIN}/captcha")
    assert overview["stats"]["totals"]["blocked"] >= 1
    assert any(
        e["method"] == "contact" and e["reason"].startswith("blocked") for e in overview["recent"]
    ), overview["recent"]
