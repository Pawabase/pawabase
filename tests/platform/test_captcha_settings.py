"""Bot protection through the whole platform: saving the settings, sealing the provider's secret, and the sign-in page seeing them."""

import httpx
import pytest

from pawabase_server.core.clients import ServiceError
from pawabase_server.db.models import Secret
from pawabase_server.identity import captcha

ENV = "/platform/v1/envs/development"
PASSWORD = "correct-horse-battery-staple"


async def save(api, **settings):
    saved = await api.studio.patch(ENV, json={"auth": {"captcha": settings}})
    await api.platform.cache.delete("authcfg:development")
    return saved["auth"]["captcha"]


async def test_the_secret_key_is_sealed_and_never_handed_back(api):
    stored = await save(
        api, mode="always", provider="turnstile", site_key="0x4AAA", secret_key="very-secret"
    )
    assert stored["secret_key"] == "secret://CAPTCHA_SECRET_KEY"
    assert "very-secret" not in str(await api.studio.get(ENV))
    assert await Secret.filter(name="CAPTCHA_SECRET_KEY").exists()

    # Changing one setting keeps the rest, the key included.
    stored = await save(api, mode="adaptive")
    assert (
        stored["mode"] == "adaptive"
        and stored["site_key"] == "0x4AAA"
        and stored["secret_key"] == "secret://CAPTCHA_SECRET_KEY"
    )

    # The identity service gets the real key, to ask the provider with.
    asked = []

    def handle(request: httpx.Request) -> httpx.Response:
        asked.append(dict(httpx.QueryParams(request.content.decode())))
        return httpx.Response(200, json={"success": True})

    captcha.CAPTCHA_TRANSPORT = httpx.MockTransport(handle)
    try:
        await save(api, mode="always")
        anon = api.context_headers("development")
        made = await api.http.post(
            "/auth/v1/signup",
            json={"email": "ada@example.com", "password": PASSWORD, "captcha_token": "tok"},
            headers={**anon, "user-agent": "Mozilla/5.0"},
        )
        assert made.status_code == 201, made.text
        assert asked[-1]["secret"] == "very-secret" and asked[-1]["response"] == "tok"
    finally:
        captcha.CAPTCHA_TRANSPORT = None


async def test_settings_that_cannot_work_are_refused(api):
    with pytest.raises(ServiceError) as refused:
        await save(api, mode="always", provider="hcaptcha")
    assert refused.value.status == 422 and "site_key is needed" in str(refused.value)
    with pytest.raises(ServiceError):
        await save(api, mode="always", difficulty=99)
    # Nothing was stored by the refused attempts.
    assert "captcha" not in ((await api.studio.get(ENV)).get("auth") or {})


async def test_the_built_in_check_needs_no_keys(api):
    stored = await save(api, mode="always", difficulty=10)
    assert stored == {"mode": "always", "difficulty": 10}
    anon = {**api.context_headers("development"), "user-agent": "Mozilla/5.0"}
    settings = (await api.http.get("/auth/v1/settings", headers=anon)).json()["captcha"]
    assert (
        settings["enabled"] is True
        and settings["provider"] == "pawabase"
        and settings["actions"]["signup"] == "always"
    )
    asked = await api.http.post(
        "/auth/v1/signup", json={"email": "ada@example.com", "password": PASSWORD}, headers=anon
    )
    assert asked.status_code == 403
    token = captcha.solve(asked.json()["details"]["captcha"])
    made = await api.http.post(
        "/auth/v1/signup",
        json={"email": "ada@example.com", "password": PASSWORD},
        headers={**anon, "x-captcha-token": token},
    )
    assert made.status_code == 201, made.text
