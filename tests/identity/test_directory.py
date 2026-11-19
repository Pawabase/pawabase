import re

import httpx
import pyotp
import pytest

from pawabase_server.core.tokens import verify_user_token
from pawabase_server.identity import accounts as accounts_module
from pawabase_server.identity import user_keys
from pawabase_server.identity.environment import AuthConfig

PASSWORD = "correct-horse-1"
APP = "https://app.test"


def password_change(akz, token, new, current=PASSWORD):
    return akz.http.patch(
        "/auth/v1/user",
        json={"password": new, "current_password": current},
        headers=akz.headers(token=token),
    )


async def test_password_history_blocks_reuse_and_personal_details(akz):
    akz.api.auth = {"directory": {"passwords": {"history": 2, "forbid_personal": True}}}
    token = (await akz.signup())["access_token"]
    assert (await password_change(akz, token, "second-horse-22")).status_code == 200
    reuse = await password_change(akz, token, PASSWORD, current="second-horse-22")
    assert reuse.status_code == 422 and "reuse" in reuse.text
    personal = await password_change(akz, token, "ada-is-great-77", current="second-horse-22")
    assert personal.status_code == 422 and "name, username or email" in personal.text


async def test_breached_passwords_are_refused_and_an_outage_is_not_a_refusal(akz):
    import hashlib

    digest = hashlib.sha1(b"hunter2-hunter2").hexdigest().upper()  # noqa: S324
    accounts_module.BREACH_TRANSPORT = httpx.MockTransport(
        lambda request: httpx.Response(
            200, text=f"{digest[5:]}:9000\r\n0000000000000000000000000000000000A:1"
        )
    )
    try:
        akz.api.auth = {"directory": {"passwords": {"breach_check": True}}}
        refused = await akz.http.post(
            "/auth/v1/signup",
            json={"email": "a@example.com", "password": "hunter2-hunter2"},
            headers=akz.headers(),
        )
        assert refused.status_code == 422 and "breach" in refused.text
        accounts_module.BREACH_TRANSPORT = httpx.MockTransport(lambda request: httpx.Response(503))
        ok = await akz.http.post(
            "/auth/v1/signup",
            json={"email": "a@example.com", "password": "hunter2-hunter2"},
            headers=akz.headers(),
        )
        assert ok.status_code == 201
    finally:
        accounts_module.BREACH_TRANSPORT = None


async def test_an_expired_password_cannot_sign_in_until_it_is_reset(akz):
    from datetime import UTC, datetime, timedelta

    from pawabase_server.db.models import AuthUser

    akz.api.auth = {"directory": {"passwords": {"max_age_days": 30}}}
    await akz.signup()
    await AuthUser.filter(email="ada@example.com").update(
        password_changed_at=datetime.now(UTC) - timedelta(days=45)
    )
    refused = await akz.http.post(
        "/auth/v1/token",
        json={"email": "ada@example.com", "password": PASSWORD},
        headers=akz.headers(),
    )
    assert refused.status_code == 403 and "password_expired" in refused.text
    await akz.http.post(
        "/auth/v1/recover", json={"email": "ada@example.com"}, headers=akz.headers()
    )
    done = await akz.http.post(
        "/auth/v1/recover/confirm",
        json={"token": akz.api.last_token(), "password": "brand-new-pass-9"},
        headers=akz.headers(),
    )
    assert done.status_code == 200
    again = await akz.http.post(
        "/auth/v1/token",
        json={"email": "ada@example.com", "password": "brand-new-pass-9"},
        headers=akz.headers(),
    )
    assert again.status_code == 200
    assert any(m["subject"].endswith("password was changed") for m in akz.api.mail)


async def test_recovery_can_be_turned_off(akz):
    akz.api.auth = {"directory": {"recovery": {"enabled": False}}}
    await akz.signup()
    refused = await akz.http.post(
        "/auth/v1/recover", json={"email": "ada@example.com"}, headers=akz.headers()
    )
    assert refused.status_code == 403


async def test_devices_are_tracked_noticed_and_forgotten(akz):
    akz.api.auth = {"directory": {"devices": {"notify_new": True}}}
    first = await akz.signup()
    assert first["device"]["new"] is True
    token = first["access_token"]
    laptop = {"x-device-id": "laptop-device-id-0000001"}
    signed = await akz.http.post(
        "/auth/v1/token",
        json={"email": "ada@example.com", "password": PASSWORD},
        headers={
            **akz.headers(),
            **laptop,
            "user-agent": "Mozilla/5.0 (Macintosh; Mac OS X) Chrome/120 Safari/537",
        },
    )
    assert signed.status_code == 200 and signed.json()["device"]["new"] is True
    assert any("New sign-in" in m["subject"] for m in akz.api.mail)
    listed = (await akz.http.get("/auth/v1/user/devices", headers=akz.headers(token=token))).json()
    assert len(listed["data"]) == 2
    chrome = next(d for d in listed["data"] if d["label"] == "Chrome on macOS")
    gone = await akz.http.delete(
        f"/auth/v1/user/devices/{chrome['id']}", headers=akz.headers(token=token)
    )
    assert gone.status_code == 204
    left = (await akz.http.get("/auth/v1/user/devices", headers=akz.headers(token=token))).json()
    assert len(left["data"]) == 1


async def test_a_remembered_device_skips_the_second_factor(akz):
    akz.api.auth = {"directory": {"devices": {"remember_days": 30}}}
    body = await akz.signup()
    token = body["access_token"]
    enrolled = (
        await akz.http.post("/auth/v1/mfa/totp/enroll", headers=akz.headers(token=token))
    ).json()
    confirmed = (
        await akz.http.post(
            "/auth/v1/mfa/totp/verify",
            json={"code": pyotp.TOTP(enrolled["secret"]).now()},
            headers=akz.headers(token=token),
        )
    ).json()
    device = {"x-device-id": "phone-device-id-00000001"}

    async def password_sign_in():
        return await akz.http.post(
            "/auth/v1/token",
            json={"email": "ada@example.com", "password": PASSWORD},
            headers={**akz.headers(), **device},
        )

    challenge = (await password_sign_in()).json()
    assert challenge["mfa_required"]
    done = await akz.http.post(
        "/auth/v1/token",
        json={
            "grant_type": "mfa",
            "mfa_token": challenge["mfa_token"],
            "code": confirmed["recovery_codes"][0],
            "remember_device": True,
        },
        headers={**akz.headers(), **device},
    )
    assert done.status_code == 200 and done.json()["device_trusted_days"] == 30
    skipped = (await password_sign_in()).json()
    assert "access_token" in skipped and "mfa_required" not in skipped
    # Another device still has to pass the second factor.
    other = await akz.http.post(
        "/auth/v1/token",
        json={"email": "ada@example.com", "password": PASSWORD},
        headers={**akz.headers(), "x-device-id": "other-device-id-000000001"},
    )
    assert other.json()["mfa_required"]


async def test_user_api_keys_act_as_their_owner_within_the_directory_rules(akz):
    akz.api.auth = {"directory": {"api_keys": {"enabled": True, "max_per_user": 2, "max_days": 30}}}
    token = (await akz.signup())["access_token"]
    headers = akz.headers(token=token)
    too_long = await akz.http.post(
        "/auth/v1/user/api-keys", json={"name": "ci", "expires_in_days": 90}, headers=headers
    )
    assert too_long.status_code == 422
    made = await akz.http.post("/auth/v1/user/api-keys", json={"name": "ci"}, headers=headers)
    assert made.status_code == 201, made.text
    secret = made.json()["key"]
    assert secret.startswith("pbu_") and made.json()["expires_at"]
    listed = (await akz.http.get("/auth/v1/user/api-keys", headers=headers)).json()["data"]
    assert len(listed) == 1 and "key" not in listed[0] and listed[0]["prefix"] == secret[:12]

    config = AuthConfig.from_api("development", {"auth": akz.api.auth})
    minted = await user_keys.mint(
        secret, env="development", config=config, secret=akz.settings.jwt_master_secret
    )
    claims = verify_user_token(minted, akz.settings.jwt_master_secret, env="development")
    assert claims["email"] == "ada@example.com" and claims["sid"].startswith("key:")

    # A key cannot make keys or change the password.
    as_key = akz.headers(token=minted)
    assert (
        await akz.http.post("/auth/v1/user/api-keys", json={"name": "x"}, headers=as_key)
    ).status_code == 403
    assert (await password_change(akz, minted, "another-pass-88")).status_code == 403

    revoked = await akz.http.delete(f"/auth/v1/user/api-keys/{made.json()['id']}", headers=headers)
    assert revoked.status_code == 204
    try:
        await user_keys.mint(
            secret, env="development", config=config, secret=akz.settings.jwt_master_secret
        )
    except user_keys.KeyRefused:
        pass
    else:
        raise AssertionError("a revoked key was accepted")


async def test_user_api_keys_are_off_until_the_directory_turns_them_on(akz):
    token = (await akz.signup())["access_token"]
    refused = await akz.http.post(
        "/auth/v1/user/api-keys", json={"name": "ci"}, headers=akz.headers(token=token)
    )
    assert refused.status_code == 422 and "not turned on" in refused.text


async def test_attributes_are_validated_locked_and_listed_in_tokens(akz):
    akz.api.auth = {
        "directory": {"claims": {"mode": "listed"}},
        "signup_form": {
            "attributes": {"company": "optional"},
            "custom": [
                {"key": "seats", "label": "Seats", "type": "number", "min": 1, "max": 50},
                {
                    "key": "plan",
                    "label": "Plan",
                    "type": "select",
                    "options": ["free", "pro"],
                    "ask": False,
                },
            ],
            "locked": ["plan"],
            "claims": ["plan"],
        },
    }
    body = await akz.signup(data={"company": "Acme", "plan": "free", "seats": 3})
    token = body["access_token"]
    claims = verify_user_token(token, akz.settings.jwt_master_secret, env="development")
    assert claims["meta"] == {"plan": "free"}  # only the listed attribute rides in the token

    headers = akz.headers(token=token)
    bad = await akz.http.patch("/auth/v1/user", json={"data": {"seats": 500}}, headers=headers)
    assert bad.status_code == 422 and "Seats must be at most 50" in bad.text
    locked = await akz.http.patch("/auth/v1/user", json={"data": {"plan": "pro"}}, headers=headers)
    assert locked.status_code == 422 and "administrator" in locked.text
    ok = await akz.http.patch("/auth/v1/user", json={"data": {"seats": 7}}, headers=headers)
    assert ok.status_code == 200
    assert ok.json()["user_metadata"]["seats"] == 7


async def test_legal_documents_are_linked_required_and_recorded(akz):
    akz.api.auth = {
        "site_url": APP,
        "legal": {
            "version": "2026-10-01",
            "documents": [
                {
                    "key": "terms",
                    "label": "Terms of Service",
                    "url": "https://acme.test/t",
                    "required": True,
                },
                {
                    "key": "dpa",
                    "label": "Data Processing",
                    "url": "https://acme.test/dpa",
                    "required": True,
                },
                {"key": "cookies", "label": "Cookie Policy", "url": "https://acme.test/c"},
            ],
        },
    }
    body = {"email": "ada@example.com", "password": "correct-horse-1", "redirect_to": APP}
    api = await akz.http.post("/auth/v1/signup", json=body, headers=akz.headers())
    assert api.status_code == 422 and "accept the terms" in api.text
    ok = await akz.http.post(
        "/auth/v1/signup", json={**body, "accepted_terms": True}, headers=akz.headers()
    )
    assert ok.status_code == 201
    users = await akz.admin.get("/admin/v1/envs/development/users")
    consent = users["data"][0]["app_metadata"]["consent"]
    assert consent["version"] == "2026-10-01"
    assert {d["key"] for d in consent["documents"]} == {"terms", "dpa"}


async def test_legal_settings_are_validated():
    from pawabase_server.identity import legal

    with pytest.raises(ValueError):
        legal.clean(
            {"documents": [{"key": "t", "label": "T", "url": "javascript:alert(1)"}]}, strict=True
        )
    with pytest.raises(ValueError):
        legal.clean(
            {"documents": [{"key": "Bad Key", "label": "T", "url": "https://x.test"}]}, strict=True
        )


async def totp_for(akz, secret_holder):
    return pyotp.TOTP(secret_holder["secret"]).now()


async def test_emailed_codes_and_backup_codes_are_strategies_of_their_own(akz):
    akz.api.auth = {"directory": {"mfa": {"email": True, "backup_code_count": 5}}}
    token = (await akz.signup())["access_token"]
    headers = akz.headers(token=token)
    status = (await akz.http.get("/auth/v1/mfa", headers=headers)).json()
    assert status["methods"] == ["totp", "email"] and status["factors"] == []

    started = await akz.http.post("/auth/v1/mfa/email/enroll", headers=headers)
    assert started.status_code == 200 and started.json()["sent_to"].endswith("@example.com")
    code = re.search(r"code is (\d{6})", akz.api.mail[-1]["text"]).group(1)
    wrong = await akz.http.post(
        "/auth/v1/mfa/totp/verify", json={"code": "000000"}, headers=headers
    )
    assert wrong.status_code == 400
    done = await akz.http.post("/auth/v1/mfa/totp/verify", json={"code": code}, headers=headers)
    assert done.status_code == 200 and len(done.json()["recovery_codes"]) == 5
    backup = done.json()["recovery_codes"][0]

    # Sign-in: an email-only person is sent a code at once, and may use it or a backup code.
    mails = len(akz.api.mail)
    challenge = (
        await akz.http.post(
            "/auth/v1/token",
            json={"email": "ada@example.com", "password": PASSWORD},
            headers=akz.headers(),
        )
    ).json()
    assert challenge["mfa_required"] and challenge["factors"] == ["email", "recovery_code"]
    assert len(akz.api.mail) == mails + 1
    emailed = re.search(r"code is (\d{6})", akz.api.mail[-1]["text"]).group(1)
    ok = await akz.http.post(
        "/auth/v1/token",
        json={"grant_type": "mfa", "mfa_token": challenge["mfa_token"], "code": emailed},
        headers=akz.headers(),
    )
    assert ok.status_code == 200 and ok.json()["mfa_method"] == "email"
    # The same emailed code works once.
    again = (
        await akz.http.post(
            "/auth/v1/token",
            json={"email": "ada@example.com", "password": PASSWORD},
            headers=akz.headers(),
        )
    ).json()
    reused = await akz.http.post(
        "/auth/v1/token",
        json={"grant_type": "mfa", "mfa_token": again["mfa_token"], "code": emailed},
        headers=akz.headers(),
    )
    assert reused.status_code == 400
    by_backup = await akz.http.post(
        "/auth/v1/token",
        json={"grant_type": "mfa", "mfa_token": again["mfa_token"], "code": backup},
        headers=akz.headers(),
    )
    assert by_backup.status_code == 200 and by_backup.json()["mfa_method"] == "recovery_code"


async def test_a_directory_can_require_a_second_factor(akz):
    akz.api.auth = {"site_url": APP, "directory": {"mfa": {"require": "all"}}}
    refused = await akz.http.post(
        "/auth/v1/signup",
        json={"email": "ada@example.com", "password": PASSWORD},
        headers=akz.headers(),
    )
    assert refused.status_code == 403
    detail = refused.json()
    assert detail["code"] == "mfa_setup_required" and detail["methods"] == ["totp"]

    started = (
        await akz.http.post(
            "/auth/v1/mfa/setup/start",
            json={"mfa_token": detail["mfa_token"], "method": "totp"},
            headers=akz.headers(),
        )
    ).json()
    bad = await akz.http.post(
        "/auth/v1/mfa/setup/complete",
        json={"mfa_token": detail["mfa_token"], "code": "000000"},
        headers=akz.headers(),
    )
    assert bad.status_code == 400
    done = await akz.http.post(
        "/auth/v1/mfa/setup/complete",
        json={"mfa_token": detail["mfa_token"], "code": pyotp.TOTP(started["secret"]).now()},
        headers=akz.headers(),
    )
    assert done.status_code == 200, done.text
    session = done.json()
    claims = verify_user_token(
        session["access_token"], akz.settings.jwt_master_secret, env="development"
    )
    assert claims["aal"] == "aal2" and len(session["recovery_codes"]) == 10
    # The setup token is spent.
    again = await akz.http.post(
        "/auth/v1/mfa/setup/complete",
        json={"mfa_token": detail["mfa_token"], "code": "123456"},
        headers=akz.headers(),
    )
    assert again.status_code == 400
    # From now on this person is challenged like anyone enrolled.
    later = (
        await akz.http.post(
            "/auth/v1/token",
            json={"email": "ada@example.com", "password": PASSWORD},
            headers=akz.headers(),
        )
    ).json()
    assert later["mfa_required"]


async def test_signup_walks_a_person_through_required_setup(akz):
    akz.api.auth = {"site_url": APP, "directory": {"mfa": {"require": "all", "email": True}}}
    body = {"email": "ada@example.com", "password": PASSWORD}
    refused = await akz.http.post("/auth/v1/signup", json=body, headers=akz.headers())
    detail = refused.json()
    assert detail["code"] == "mfa_setup_required" and detail["methods"] == ["totp", "email"]
    token = detail["mfa_token"]
    started = (
        await akz.http.post(
            "/auth/v1/mfa/setup/start",
            json={"mfa_token": token, "method": "email"},
            headers=akz.headers(),
        )
    ).json()
    assert started["method"] == "email"
    code = re.search(r"code is (\d{6})", akz.api.mail[-1]["text"]).group(1)
    done = (
        await akz.http.post(
            "/auth/v1/mfa/setup/complete",
            json={"mfa_token": token, "code": code},
            headers=akz.headers(),
        )
    ).json()
    assert done["user"]["email"] == "ada@example.com" and len(done["recovery_codes"]) == 10


async def test_who_must_enrol_follows_the_policy_and_its_grace_period(akz):
    from pawabase_server.db.models import AuthUser
    from pawabase_server.identity import mfa

    await akz.signup()
    user = await AuthUser.get(email="ada@example.com")

    def config(**policy):
        return AuthConfig.from_api("development", {"auth": {"directory": {"mfa": policy}}})

    assert not await mfa.setup_required(config(), user)
    assert await mfa.setup_required(config(require="all"), user)
    assert not await mfa.setup_required(config(require="all", grace_days=7), user)
    assert not await mfa.setup_required(config(require="admins"), user)
    user.is_staff = True
    assert await mfa.setup_required(config(require="admins"), user)
    # Requiring a factor that cannot be enrolled would lock everyone out, so it is not required.
    assert not await mfa.setup_required(config(require="all", totp=False, email=False), user)


async def test_authenticator_apps_follow_their_strategy_switch(akz):
    akz.api.auth = {"directory": {"mfa": {"totp": False, "email": True}}}
    headers = akz.headers(token=(await akz.signup())["access_token"])
    refused = await akz.http.post("/auth/v1/mfa/totp/enroll", headers=headers)
    assert refused.status_code == 403
    assert (await akz.http.post("/auth/v1/mfa/email/enroll", headers=headers)).status_code == 200
