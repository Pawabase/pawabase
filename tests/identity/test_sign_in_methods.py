"""The sign-in methods an environment can switch on beyond a password: emailed codes, guests, passkeys and more social providers."""

import re


def code_in(akz) -> str:
    return re.search(r"\b\d{6}\b", akz.api.mail[-1]["text"]).group(0)


async def ask(akz, email="ada@example.com", **extra):
    return await akz.http.post(
        "/auth/v1/email-code", json={"email": email, **extra}, headers=akz.headers()
    )


async def enter(akz, code, email="ada@example.com"):
    return await akz.http.post(
        "/auth/v1/email-code/verify", json={"email": email, "code": code}, headers=akz.headers()
    )


# ── email codes ───────────────────────────────────────────────────────────


async def test_email_codes_are_off_until_switched_on(akz):
    assert (await ask(akz)).status_code == 403
    assert (await enter(akz, "123456")).status_code == 403
    settings = await akz.http.get("/auth/v1/settings", headers=akz.headers())
    assert settings.json()["email_code_enabled"] is False


async def test_a_person_signs_in_with_the_code_that_was_emailed(akz):
    akz.api.auth = {"email_code_enabled": True}
    await akz.signup()
    assert (await ask(akz)).json()["sent"] is True
    assert "sign-in code" in akz.api.mail[-1]["subject"] or akz.api.mail[-1]["subject"] == ""
    signed_in = await enter(akz, code_in(akz))
    assert signed_in.status_code == 200
    body = signed_in.json()
    assert body["user"]["email"] == "ada@example.com" and body["user"]["email_verified"]
    reused = await enter(akz, code_in(akz))
    assert reused.status_code == 400  # a code works once


async def test_a_new_address_gets_an_account_and_an_unknown_one_learns_nothing(akz):
    akz.api.auth = {"email_code_enabled": True}
    known = await ask(akz, "new@example.com")
    assert known.status_code == 200
    signed_in = await enter(akz, code_in(akz), "new@example.com")
    assert signed_in.status_code == 200 and signed_in.json()["user"]["email"] == "new@example.com"
    assert any(event["name"] == "user.created" for event in akz.api.events)

    mails = len(akz.api.mail)
    refused = await ask(akz, "stranger@example.com", create_user=False)
    assert refused.json() == known.json()  # the same answer either way
    assert len(akz.api.mail) == mails  # and nothing is sent to an address with no account


async def test_sign_up_being_closed_means_no_account_from_a_code(akz):
    akz.api.auth = {"email_code_enabled": True, "signup_enabled": False}
    mails = len(akz.api.mail)
    assert (await ask(akz, "new@example.com")).status_code == 200
    assert len(akz.api.mail) == mails


async def test_five_wrong_guesses_spend_the_code(akz):
    akz.api.auth = {"email_code_enabled": True}
    await akz.signup()
    await ask(akz)
    right = code_in(akz)
    wrong = "000000" if right != "000000" else "111111"
    for _ in range(5):
        assert (await enter(akz, wrong)).status_code == 400
    assert (await enter(akz, right)).status_code == 400  # too late: the code is gone


async def test_asking_again_retires_the_earlier_code(akz):
    akz.api.auth = {"email_code_enabled": True}
    await akz.signup()
    await ask(akz)
    first = code_in(akz)
    await ask(akz)
    second = code_in(akz)
    if first != second:
        assert (await enter(akz, first)).status_code == 400
    assert (await enter(akz, second)).status_code == 200


async def test_a_disabled_account_gets_no_code(akz):
    akz.api.auth = {"email_code_enabled": True}
    await akz.signup()
    from pawabase_server.db.models import AuthUser

    await AuthUser.filter(email="ada@example.com").update(is_active=False)
    mails = len(akz.api.mail)
    assert (await ask(akz)).status_code == 200
    assert len(akz.api.mail) == mails


# ── guests ────────────────────────────────────────────────────────────────


async def start_guest(akz):
    return await akz.http.post("/auth/v1/anonymous", headers=akz.headers())


def bearer(akz, session):
    return akz.headers(token=session["access_token"])


async def test_guest_sign_in_is_off_until_switched_on(akz):
    assert (await start_guest(akz)).status_code == 403
    assert (await akz.http.get("/auth/v1/settings", headers=akz.headers())).json()[
        "anonymous_enabled"
    ] is False


async def test_a_guest_gets_a_session_but_no_address_and_no_default_roles(akz):
    akz.api.auth = {
        "anonymous_enabled": True,
        "default_roles": ["customer"],
        "allowed_email_domains": [
            "acme.com"
        ],  # a rule that would refuse any real address but acme's
    }
    started = await start_guest(akz)
    assert started.status_code == 201, started.text
    body = started.json()
    assert body["user"]["is_anonymous"] is True and body["user"]["email"] == ""
    assert body["user"]["roles"] == []  # guests do not get the roles a registration does
    me = await akz.http.get("/auth/v1/user", headers=bearer(akz, body))
    assert me.status_code == 200 and me.json()["is_anonymous"] is True
    assert any(
        e["name"] == "user.created" and e["payload"]["method"] == "anonymous"
        for e in akz.api.events
    )


async def test_a_guest_becomes_a_real_account_and_keeps_its_id(akz):
    akz.api.auth = {"anonymous_enabled": True}
    guest = (await start_guest(akz)).json()
    upgraded = await akz.http.post(
        "/auth/v1/anonymous/upgrade",
        json={"email": "Grace@Example.com", "password": "correct-horse-1", "name": "Grace"},
        headers=bearer(akz, guest),
    )
    assert upgraded.status_code == 200, upgraded.text
    user = upgraded.json()["user"]
    assert user["id"] == guest["user"]["id"]  # what the guest made is still theirs
    assert user["email"] == "grace@example.com" and user["is_anonymous"] is False
    assert upgraded.json()["verification_sent"] is True
    assert "grace@example.com" in str(
        akz.api.mail[-1]["to"]
    )  # the confirmation goes to the new address
    password = await akz.http.post(
        "/auth/v1/token",
        json={"email": "grace@example.com", "password": "correct-horse-1"},
        headers=akz.headers(),
    )
    assert password.status_code == 200


async def test_only_a_guest_can_upgrade_and_not_to_an_address_in_use(akz):
    akz.api.auth = {"anonymous_enabled": True}
    await akz.signup()
    full = await akz.http.post(
        "/auth/v1/token",
        json={"email": "ada@example.com", "password": "correct-horse-1"},
        headers=akz.headers(),
    )
    refused = await akz.http.post(
        "/auth/v1/anonymous/upgrade",
        json={"email": "other@example.com"},
        headers=bearer(akz, full.json()),
    )
    assert refused.status_code == 409  # already a full account
    guest = (await start_guest(akz)).json()
    taken = await akz.http.post(
        "/auth/v1/anonymous/upgrade",
        json={"email": "ada@example.com"},
        headers=bearer(akz, guest),
    )
    assert taken.status_code == 409
    nobody = await akz.http.post(
        "/auth/v1/anonymous/upgrade", json={"email": "x@example.com"}, headers=akz.headers()
    )
    assert nobody.status_code == 401


async def test_only_idle_guests_are_removed(akz):
    from datetime import UTC, datetime, timedelta

    from pawabase_server.db.models import AuthUser
    from pawabase_server.identity import guests

    akz.api.auth = {"anonymous_enabled": True}
    old = (await start_guest(akz)).json()["user"]["id"]
    fresh = (await start_guest(akz)).json()["user"]["id"]
    real = (await akz.signup())["user"]["id"]
    long_ago = datetime.now(UTC) - timedelta(days=90)
    await AuthUser.filter(id__in=[old, real]).update(created_at=long_ago, last_login=long_ago)

    assert await guests.purge(30) == 1
    assert not await AuthUser.filter(id=old).exists()
    assert await AuthUser.filter(id=fresh).exists() and await AuthUser.filter(id=real).exists()
    assert await guests.purge(0) == 0  # 0 keeps guests for ever


# ── more social providers ─────────────────────────────────────────────────

from urllib.parse import parse_qs, urlparse  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402

#: name -> (host a person is sent to, scope the service needs, what its userinfo endpoint answers)
SOCIAL = {
    "gitlab": (
        "gitlab.com",
        "openid",
        {
            "sub": "1",
            "email": "pat@example.com",
            "email_verified": True,
            "name": "Pat",
            "nickname": "pat",
        },
    ),
    "linkedin": (
        "www.linkedin.com",
        "openid",
        {"sub": "2", "email": "pat@example.com", "email_verified": True, "name": "Pat"},
    ),
    "slack": (
        "slack.com",
        "openid",
        {
            "ok": True,
            "sub": "U3",
            "email": "pat@example.com",
            "email_verified": True,
            "name": "Pat",
        },
    ),
    "twitch": (
        "id.twitch.tv",
        "user:read:email",
        {
            "sub": "4",
            "email": "pat@example.com",
            "email_verified": True,
            "preferred_username": "pat",
        },
    ),
    "facebook": (
        "www.facebook.com",
        "email",
        {
            "id": "5",
            "name": "Pat",
            "email": "pat@example.com",
            "picture": {"data": {"url": "https://cdn.example.com/p.png"}},
        },
    ),
}


@pytest.mark.parametrize("name", list(SOCIAL))
async def test_each_social_provider_signs_a_person_in(akz, name):
    from pawabase_server.identity import oauth

    host, scope, userinfo = SOCIAL[name]
    seen: list[str] = []

    def service(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.method == "POST":
            return httpx.Response(200, json={"access_token": "t", "token_type": "bearer"})
        return httpx.Response(200, json=userinfo)

    oauth.TRANSPORT = httpx.MockTransport(service)
    try:
        akz.api.auth = {
            "providers": {name: {"client_id": "cid", "client_secret": "csecret"}},
            "site_url": "https://app.example.com",
        }
        settings = await akz.http.get("/auth/v1/settings", headers=akz.headers())
        assert name in settings.json()["providers"]
        start = await akz.http.get(f"/auth/v1/authorize/development/{name}")
        assert start.status_code in (302, 307), start.text
        location = urlparse(start.headers["location"])
        assert location.netloc == host
        query = parse_qs(location.query)
        assert scope in query["scope"][0].split()
        if name == "twitch":
            assert "claims" in query  # Twitch only releases a profile claim that is asked for
        finished = await akz.http.get(
            f"/auth/v1/callback/development/{name}?code=abc&state={query['state'][0]}",
            cookies=start.cookies,
        )
        assert finished.status_code in (302, 307), finished.text
        fragment = parse_qs(urlparse(finished.headers["location"]).fragment)
        me = (
            await akz.http.get(
                "/auth/v1/user", headers=akz.headers(token=fragment["access_token"][0])
            )
        ).json()
        assert me["email"] == "pat@example.com"
        assert me["identities"][0]["provider"] == name
        # Only a service that says the address was confirmed vouches for it.
        assert me["email_verified"] is (name != "facebook")
    finally:
        oauth.TRANSPORT = None


async def test_gitlab_can_be_self_hosted(akz):
    akz.api.auth = {
        "providers": {
            "gitlab": {
                "client_id": "cid",
                "client_secret": "s",
                "base_url": "https://git.example.org/",
            }
        }
    }
    start = await akz.http.get("/auth/v1/authorize/development/gitlab")
    assert urlparse(start.headers["location"]).netloc == "git.example.org"


async def test_an_environment_can_change_a_presets_scopes(akz):
    akz.api.auth = {
        "providers": {
            "slack": {"client_id": "cid", "client_secret": "s", "scopes": ["openid", "email"]}
        }
    }
    start = await akz.http.get("/auth/v1/authorize/development/slack")
    assert parse_qs(urlparse(start.headers["location"]).query)["scope"][0].split() == [
        "openid",
        "email",
    ]


# ── passkeys ──────────────────────────────────────────────────────────────

from tests.identity.authenticator import SoftAuthenticator  # noqa: E402

SITE = "https://app.example.com"


def passkeys_on(akz, **more):
    akz.api.auth = {"passkeys_enabled": True, "site_url": SITE, **more}


async def person_with_passkey(akz, origin=SITE):
    """A signed-in person who has added a passkey, and the device that holds it."""
    passkeys_on(akz)
    await akz.signup()
    session = (
        await akz.http.post(
            "/auth/v1/token",
            json={"email": "ada@example.com", "password": "correct-horse-1"},
            headers=akz.headers(),
        )
    ).json()
    headers = akz.headers(token=session["access_token"])
    begun = (await akz.http.post("/auth/v1/passkeys/register/options", headers=headers)).json()
    device = SoftAuthenticator("app.example.com", origin)
    added = await akz.http.post(
        "/auth/v1/passkeys/register/verify",
        json={
            "ticket": begun["ticket"],
            "credential": device.create(begun["options"]),
            "name": "Laptop",
        },
        headers=headers,
    )
    return device, headers, added


async def sign_in_with(akz, device, **options):
    begun = (
        await akz.http.post(
            "/auth/v1/passkeys/authenticate/options", json=options, headers=akz.headers()
        )
    ).json()
    return await akz.http.post(
        "/auth/v1/passkeys/authenticate/verify",
        json={"ticket": begun["ticket"], "credential": device.get(begun["options"])},
        headers=akz.headers(),
    ), begun


async def test_passkeys_are_off_until_switched_on(akz):
    assert (
        await akz.http.post(
            "/auth/v1/passkeys/authenticate/options", json={}, headers=akz.headers()
        )
    ).status_code == 403
    settings = await akz.http.get("/auth/v1/settings", headers=akz.headers())
    assert settings.json()["passkeys_enabled"] is False


async def test_a_passkey_is_added_and_then_signs_the_person_in(akz):
    device, headers, added = await person_with_passkey(akz)
    assert added.status_code == 201, added.text
    assert added.json()["passkey"]["name"] == "Laptop"
    listed = (await akz.http.get("/auth/v1/passkeys", headers=headers)).json()["data"]
    assert [p["name"] for p in listed] == ["Laptop"]

    # The device offers its own passkey: no address is typed.
    signed_in, _ = await sign_in_with(akz, device)
    assert signed_in.status_code == 200, signed_in.text
    body = signed_in.json()
    assert body["user"]["email"] == "ada@example.com"
    me = (
        await akz.http.get("/auth/v1/user", headers=akz.headers(token=body["access_token"]))
    ).json()
    assert me["aal"] == "aal2"  # a passkey checks the person and holds the key: two factors
    after = (await akz.http.get("/auth/v1/passkeys", headers=headers)).json()["data"][0]
    assert after["last_used_at"] is not None


async def test_a_passkey_can_be_asked_for_by_address_too(akz):
    device, _, _ = await person_with_passkey(akz)
    signed_in, begun = await sign_in_with(akz, device, email="ada@example.com")
    assert signed_in.status_code == 200
    assert begun["options"]["allowCredentials"]  # only that account's passkeys are offered
    _, unknown = await sign_in_with(akz, device, email="nobody@example.com")
    assert not unknown["options"].get("allowCredentials")  # no hint that the address has no account


async def test_an_answer_cannot_be_used_twice(akz):
    device, _, _ = await person_with_passkey(akz)
    begun = (
        await akz.http.post(
            "/auth/v1/passkeys/authenticate/options", json={}, headers=akz.headers()
        )
    ).json()
    answer = {"ticket": begun["ticket"], "credential": device.get(begun["options"])}
    first = await akz.http.post(
        "/auth/v1/passkeys/authenticate/verify", json=answer, headers=akz.headers()
    )
    replay = await akz.http.post(
        "/auth/v1/passkeys/authenticate/verify", json=answer, headers=akz.headers()
    )
    assert first.status_code == 200 and replay.status_code == 400


async def test_a_page_on_another_site_cannot_use_the_passkey(akz):
    device, _, _ = await person_with_passkey(akz)
    device.origin = "https://evil.example.com"  # a phishing page asking the device to sign
    refused, _ = await sign_in_with(akz, device)
    assert refused.status_code == 400


async def test_a_ticket_only_finishes_what_it_started(akz):
    device, headers, _ = await person_with_passkey(akz)
    begun = (
        await akz.http.post(
            "/auth/v1/passkeys/authenticate/options", json={}, headers=akz.headers()
        )
    ).json()
    registered = await akz.http.post(
        "/auth/v1/passkeys/register/verify",
        json={"ticket": begun["ticket"], "credential": device.get(begun["options"])},
        headers=headers,
    )
    assert registered.status_code == 400  # a sign-in ticket cannot add a passkey


async def test_a_removed_passkey_no_longer_signs_in(akz):
    device, headers, added = await person_with_passkey(akz)
    gone = await akz.http.delete(
        f"/auth/v1/passkeys/{added.json()['passkey']['id']}", headers=headers
    )
    assert gone.status_code == 200
    refused, _ = await sign_in_with(akz, device)
    assert refused.status_code == 400
    assert (await akz.http.delete("/auth/v1/passkeys/nope", headers=headers)).status_code == 404


async def test_a_disabled_account_cannot_sign_in_with_a_passkey(akz):
    device, _, _ = await person_with_passkey(akz)
    from pawabase_server.db.models import AuthUser

    await AuthUser.filter(email="ada@example.com").update(is_active=False)
    refused, _ = await sign_in_with(akz, device)
    assert refused.status_code == 403


# ── Sign in with Apple ────────────────────────────────────────────────────


def sent_back(start) -> dict[str, str]:
    """The cookies a browser would send back over HTTPS (the test client speaks plain HTTP, which would hold back a Secure cookie)."""
    return {cookie.name: cookie.value for cookie in start.cookies.jar}


def apple_key():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    return key, pem


def apple_settings(pem):
    return {
        "client_id": "com.example.app.web",
        "team_id": "TEAM123456",
        "key_id": "KEY1234567",
        "private_key": pem,
    }


def test_apple_needs_all_four_settings_to_be_offered():
    from pawabase_server.identity.environment import enabled_provider_names

    _, pem = apple_key()
    full = apple_settings(pem)
    assert enabled_provider_names({"apple": full}) == ["apple"]
    for missing in ("client_id", "team_id", "key_id", "private_key"):
        assert enabled_provider_names({"apple": {**full, missing: ""}}) == []


async def test_apple_sign_in_end_to_end(akz):
    import jwt as pyjwt

    from pawabase_server.identity import oauth

    key, pem = apple_key()
    exchanged: dict = {}

    def apple(request: httpx.Request) -> httpx.Response:
        exchanged.update(dict(parse_qs(request.content.decode())))
        id_token = pyjwt.encode(
            {
                "iss": "https://appleid.apple.com",
                "aud": "com.example.app.web",
                "sub": "000123.abc",
                "email": "pat@privaterelay.appleid.com",
                "email_verified": "true",  # Apple writes this flag as a string
                "exp": 4102444800,
            },
            "unused",
            algorithm="HS256",
        )
        return httpx.Response(
            200, json={"access_token": "t", "token_type": "Bearer", "id_token": id_token}
        )

    oauth.TRANSPORT = httpx.MockTransport(apple)
    try:
        akz.api.auth = {
            "providers": {"apple": apple_settings(pem)},
            "site_url": "https://app.example.com",
            "public_url": "https://gateway.test",
        }
        start = await akz.http.get("/auth/v1/authorize/development/apple")
        location = urlparse(start.headers["location"])
        query = parse_qs(location.query)
        assert location.netloc == "appleid.apple.com"
        assert query["response_mode"] == ["form_post"]  # Apple answers with a posted form
        assert query["scope"] == ["name email"]
        assert (
            "samesite=none" in start.headers["set-cookie"].lower()
        )  # so the state cookie survives that POST

        finished = await akz.http.post(
            "/auth/v1/callback/development/apple",
            data={
                "code": "abc",
                "state": query["state"][0],
                "user": '{"name": {"firstName": "Pat", "lastName": "Lee"}}',
            },
            cookies=sent_back(start),
        )
        assert finished.status_code in (302, 303, 307), finished.text
        fragment = parse_qs(urlparse(finished.headers["location"]).fragment)
        assert "access_token" in fragment, finished.headers["location"]
        me = (
            await akz.http.get(
                "/auth/v1/user", headers=akz.headers(token=fragment["access_token"][0])
            )
        ).json()
        assert me["email"] == "pat@privaterelay.appleid.com" and me["email_verified"] is True
        assert me["name"] == "Pat Lee"  # the name only arrives the first time, in the form
        assert me["identities"][0]["provider"] == "apple"

        # The client secret is a JWT Apple's key signed, naming the team and the Services ID.
        secret = exchanged["client_secret"][0]
        claims = pyjwt.decode(
            secret,
            key.public_key(),
            algorithms=["ES256"],
            audience="https://appleid.apple.com",
        )
        assert claims["iss"] == "TEAM123456" and claims["sub"] == "com.example.app.web"
        assert pyjwt.get_unverified_header(secret)["kid"] == "KEY1234567"
    finally:
        oauth.TRANSPORT = None


async def test_apple_refuses_an_identity_token_for_another_app(akz):
    import jwt as pyjwt

    from pawabase_server.identity import oauth

    _, pem = apple_key()

    def apple(request: httpx.Request) -> httpx.Response:
        token = pyjwt.encode(
            {
                "iss": "https://appleid.apple.com",
                "aud": "someone.else",
                "sub": "1",
                "exp": 4102444800,
            },
            "unused",
            algorithm="HS256",
        )
        return httpx.Response(200, json={"access_token": "t", "id_token": token})

    oauth.TRANSPORT = httpx.MockTransport(apple)
    try:
        akz.api.auth = {
            "providers": {"apple": apple_settings(pem)},
            "site_url": "https://app.example.com",
        }
        start = await akz.http.get("/auth/v1/authorize/development/apple")
        state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
        finished = await akz.http.post(
            "/auth/v1/callback/development/apple",
            data={"code": "abc", "state": state},
            cookies=sent_back(start),
        )
        assert "error=" in finished.headers.get("location", "")
    finally:
        oauth.TRANSPORT = None


# ── the hosted sign-in page ───────────────────────────────────────────────

APP = "https://app.example.com"
HOSTED = "/auth/v1/hosted/development"


async def hosted_page(akz):
    return (await akz.http.get(f"{HOSTED}/login")).text


async def test_the_hosted_page_offers_no_extra_method_that_is_off(akz):
    akz.api.auth = {"site_url": APP}
    page = await hosted_page(akz)
    assert 'id="emailcode"' not in page and 'id="passkey"' not in page


async def test_the_hosted_page_offers_an_email_code_when_it_is_on(akz):
    akz.api.auth = {"site_url": APP, "email_code_enabled": True}
    assert 'id="emailcode"' in await hosted_page(akz)


async def test_the_hosted_page_offers_passkeys_only_where_the_page_can_use_them(akz):
    # Passkeys belong to the app's domain; the hosted page lives on the gateway's, which cannot use them.
    akz.api.auth = {"site_url": APP, "passkeys_enabled": True}
    assert 'id="passkey"' not in await hosted_page(akz)


async def test_each_new_social_provider_appears_with_its_icon(akz):
    akz.api.auth = {
        "site_url": APP,
        "providers": {
            name: {"client_id": "id", "client_secret": "s"}
            for name in ("gitlab", "linkedin", "slack", "facebook", "twitch")
        },
    }
    page = await hosted_page(akz)
    for name in ("Gitlab", "Linkedin", "Slack", "Facebook", "Twitch"):
        assert f"Continue with {name}" in page
    assert page.count('class="social"') == 5 and page.count("<svg") >= 5


async def test_a_code_signs_in_through_the_hosted_page_and_the_app_collects_the_session(akz):
    akz.api.auth = {"site_url": APP, "email_code_enabled": True}
    await akz.signup()
    sent = await akz.http.post(f"{HOSTED}/code", json={"email": "ada@example.com"})
    assert sent.status_code == 200 and sent.json()["sent"] is True
    done = await akz.http.post(
        f"{HOSTED}/code/verify",
        json={
            "email": "ada@example.com",
            "code": code_in(akz),
            "redirect_to": f"{APP}/cb",
            "state": "s1",
        },
    )
    assert done.status_code == 200, done.text
    target = urlparse(done.json()["redirect"])
    assert target.netloc == "app.example.com" and parse_qs(target.query)["state"] == ["s1"]
    assert "access_token" not in done.text  # a code travels in the URL, never a token
    exchanged = await akz.http.post(
        "/auth/v1/token/exchange",
        json={"code": parse_qs(target.query)["code"][0]},
        headers=akz.headers(),
    )
    assert exchanged.status_code == 200 and exchanged.json()["user"]["email"] == "ada@example.com"


async def test_a_wrong_hosted_code_is_refused(akz):
    akz.api.auth = {"site_url": APP, "email_code_enabled": True}
    await akz.signup()
    await akz.http.post(f"{HOSTED}/code", json={"email": "ada@example.com"})
    bad = await akz.http.post(
        f"{HOSTED}/code/verify",
        json={
            "email": "ada@example.com",
            "code": "000000" if code_in(akz) != "000000" else "111111",
        },
    )
    assert bad.status_code == 400


async def test_a_passkey_signs_in_through_the_hosted_page(akz):
    gateway = "http://gateway.test"
    # The passkey is bound to the gateway's domain, so the hosted page (served from it) can use it.
    akz.api.auth = {"site_url": APP, "passkeys_enabled": True, "passkey_rp_id": "gateway.test"}
    await akz.signup()
    session = (
        await akz.http.post(
            "/auth/v1/token",
            json={"email": "ada@example.com", "password": "correct-horse-1"},
            headers=akz.headers(),
        )
    ).json()
    headers = akz.headers(token=session["access_token"])
    device = SoftAuthenticator("gateway.test", gateway)
    begun = (await akz.http.post("/auth/v1/passkeys/register/options", headers=headers)).json()
    added = await akz.http.post(
        "/auth/v1/passkeys/register/verify",
        json={"ticket": begun["ticket"], "credential": device.create(begun["options"])},
        headers=headers,
    )
    assert added.status_code == 201, added.text
    assert 'id="passkey"' in await hosted_page(akz)

    start = (await akz.http.post(f"{HOSTED}/passkey/options", json={})).json()
    done = await akz.http.post(
        f"{HOSTED}/passkey/verify",
        json={
            "ticket": start["ticket"],
            "credential": device.get(start["options"]),
            "redirect_to": f"{APP}/cb",
        },
    )
    assert done.status_code == 200, done.text
    code = parse_qs(urlparse(done.json()["redirect"]).query)["code"][0]
    exchanged = await akz.http.post(
        "/auth/v1/token/exchange", json={"code": code}, headers=akz.headers()
    )
    me = (
        await akz.http.get(
            "/auth/v1/user", headers=akz.headers(token=exchanged.json()["access_token"])
        )
    ).json()
    assert me["email"] == "ada@example.com" and me["aal"] == "aal2"


async def test_a_server_built_without_webauthn_refuses_passkeys_politely(akz, monkeypatch):
    from pawabase_server.identity import passkeys

    monkeypatch.setattr(passkeys, "AVAILABLE", False)
    passkeys_on(akz)
    settings = await akz.http.get("/auth/v1/settings", headers=akz.headers())
    assert settings.json()["passkeys_enabled"] is False  # never offered, though it is switched on
    refused = await akz.http.post(
        "/auth/v1/passkeys/authenticate/options", json={}, headers=akz.headers()
    )
    assert refused.status_code == 501 and "webauthn" in refused.text
    assert 'id="passkey"' not in await hosted_page(akz)
