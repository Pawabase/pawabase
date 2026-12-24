"""Sign-up, password sign-in, refresh rotation and sign-out."""

from __future__ import annotations

import jwt
from idhub.app import create_app
from idhub.container import Idhub
from sillo.testclient import TestClient

from tests.conftest import Api


def test_settings_describe_the_instance(api):
    reply = api.public("GET", "/auth/v1/settings")
    assert reply.status_code == 200
    body = reply.json()
    assert body["signup_enabled"] is True
    assert body["password_policy"] == {"kind": "basic", "min_length": 8}


def test_an_instance_can_start_closed_to_signups_and_be_opened_later(settings):
    closed = Idhub(settings.model_copy(update={"signup_enabled": False}))
    with TestClient(create_app(closed.settings, idhub=closed)) as client:
        api = Api(client, closed)
        api.pk = api.admin("POST", "/platform/v1/keys", json={"name": "web", "role": "publishable"}).json()["key"]
        person = {"email": "ada@example.com", "password": "correct horse battery"}
        assert api.public("GET", "/auth/v1/settings").json()["signup_enabled"] is False
        assert api.public("POST", "/auth/v1/signup", json=person).status_code == 403
        api.configure(signup_enabled=True)
        assert api.public("POST", "/auth/v1/signup", json=person).status_code == 201


def test_a_request_without_a_key_is_refused(api):
    missing = api.client.get("/auth/v1/settings")
    assert missing.status_code == 401 and missing.json()["error"] == "missing_api_key"
    wrong = api.client.get("/auth/v1/settings", headers={"apikey": "pb_pk_nope"})
    assert wrong.status_code == 401 and wrong.json() == {"error": "invalid_api_key", "message": "Send a valid API key in the apikey header."}


def test_signup_starts_a_session_with_the_old_claims(api):
    body = api.signup()
    assert body["verification_required"] is False
    claims = jwt.decode(body["access_token"], options={"verify_signature": False})
    assert claims["typ"] == "access" and "env" not in claims and claims["aud"] == "authenticated"
    assert claims["sub"] == body["user"]["id"] and claims["sid"] == body["session_id"]
    assert claims["email"] == "ada@example.com" and claims["roles"] == [] and claims["aal"] == "aal1"
    assert api.events("user.created") and api.events("user.signed_in")


def test_the_token_verifies_with_the_published_keys(api):
    body = api.signup()
    jwks = api.client.get("/.well-known/jwks.json").json()
    key = jwt.PyJWK(jwks["keys"][0]).key
    claims = jwt.decode(body["access_token"], key, algorithms=["EdDSA"], audience="authenticated", issuer="pawabase:akountz")
    assert "env" not in claims


def test_duplicate_and_weak_passwords_are_refused(api):
    api.signup()
    again = api.public("POST", "/auth/v1/signup", json={"email": "ADA@example.com", "password": "correct horse battery"})
    assert again.status_code == 409
    weak = api.public("POST", "/auth/v1/signup", json={"email": "bob@example.com", "password": "short"})
    assert weak.status_code == 422
    assert "at least 8" in weak.json()["problems"][0]


def test_password_signin_and_the_current_user(api):
    api.signup()
    reply = api.signin()
    assert reply.status_code == 200, reply.text
    me = api.public("GET", "/auth/v1/user", token=reply.json()["access_token"])
    assert me.status_code == 200
    assert me.json()["email"] == "ada@example.com" and me.json()["aal"] == "aal1"


def test_wrong_passwords_lock_the_account(api):
    api.configure(lockout_threshold=3, lockout_minutes=5)
    api.signup()
    for _ in range(3):
        assert api.signin(password="not the password").status_code == 400
    assert api.signin().status_code == 429


def test_refresh_rotates_and_a_reused_token_ends_the_session(api):
    first = api.signup()
    rotated = api.public("POST", "/auth/v1/token", json={"grant_type": "refresh_token", "refresh_token": first["refresh_token"]})
    assert rotated.status_code == 200, rotated.text
    assert rotated.json()["session_id"] == first["session_id"]
    reused = api.public("POST", "/auth/v1/token", json={"grant_type": "refresh_token", "refresh_token": first["refresh_token"]})
    assert reused.status_code == 401
    assert api.events("session.reuse_detected")
    latest = api.public("POST", "/auth/v1/token", json={"grant_type": "refresh_token", "refresh_token": rotated.json()["refresh_token"]})
    assert latest.status_code == 401  # the whole family ended


def test_logout_ends_the_session(api):
    body = api.signup()
    out = api.public("POST", "/auth/v1/logout", token=body["access_token"], json={"scope": "local"})
    assert out.status_code == 200
    again = api.public("POST", "/auth/v1/token", json={"grant_type": "refresh_token", "refresh_token": body["refresh_token"]})
    assert again.status_code == 401


def test_profile_update_and_password_change(api):
    body = api.signup()
    token = body["access_token"]
    renamed = api.public("PATCH", "/auth/v1/user", token=token, json={"name": "Ada Lovelace", "data": {"company": "Analytical"}})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Ada Lovelace"
    wrong = api.public("PATCH", "/auth/v1/user", token=token, json={"password": "a brand new password", "current_password": "nope"})
    assert wrong.status_code == 400
    changed = api.public("PATCH", "/auth/v1/user", token=token, json={"password": "a brand new password", "current_password": "correct horse battery"})
    assert changed.status_code == 200
    assert api.signin(password="a brand new password").status_code == 200
    assert api.idhub.mail.last("ada@example.com")["subject"] == "Your Acme password was changed"
