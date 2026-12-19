"""Named policies, and what other services' gates read from kessi."""

from __future__ import annotations

BASE = "/platform/v1/envs/production/policies"


def test_a_policy_is_kept_per_environment_and_read_by_services(api):
    made = api.service("POST", BASE, json={"name": "editors", "condition": {"role": "editor"}})
    assert made.status_code == 201, made.text
    assert api.service("POST", BASE, json={"name": "editors", "condition": True}).status_code == 409
    assert api.service("POST", BASE, json={"name": "bad", "condition": {"nope": 1}}).status_code == 422
    read = api.service("GET", "/access/v1/policies?env=production")
    assert read.json()["data"] == [{"name": "editors", "description": "", "condition": {"role": "editor"}}]
    assert api.public("GET", "/access/v1/policies?env=production").status_code == 401
    assert api.service("PUT", f"{BASE}/editors", json={"name": "editors", "condition": {"role": ["editor", "admin"]}}).status_code == 200
    assert api.service("DELETE", f"{BASE}/editors").status_code == 204
    assert api.service("GET", f"{BASE}/editors").status_code == 404


def test_a_service_exchanges_a_personal_key_for_a_token(api):
    api.configure(directory={"api_keys": {"enabled": True}})
    token = api.signup()["access_token"]
    key = api.public("POST", "/auth/v1/user/api-keys", token=token, json={"name": "cli"}).json()["key"]
    swapped = api.service("POST", "/internal/v1/tokens/exchange", json={"token": key, "env": "production"})
    assert swapped.status_code == 200, swapped.text
    assert api.public("GET", "/auth/v1/user", token=swapped.json()["access_token"]).json()["email"] == "ada@example.com"
    refused = api.service("POST", "/internal/v1/tokens/exchange", json={"token": "pbu_" + "x" * 40, "env": "production"})
    assert refused.status_code == 401 and isinstance(refused.json(), str)
