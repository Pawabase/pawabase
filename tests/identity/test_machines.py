"""Machine identities: services and agents with their own roles, keys and tokens."""

import pytest

from pawabase_server.core.clients import ServiceError
from pawabase_server.core.tokens import verify_user_token
from pawabase_server.identity import machines
from pawabase_server.identity.environment import AuthConfig

BASE = "/admin/v1/envs/development"


def _on(akz, **settings):
    akz.api.auth = {"directory": {"machines": {"enabled": True, **settings}}}


def _config(akz):
    return AuthConfig.from_api("development", {"auth": akz.api.auth})


async def _machine(akz, **body):
    return await akz.admin.post(
        f"{BASE}/machines", json={"name": "report-bot", "kind": "agent", **body}
    )


async def _token(akz, client_id, secret, **extra):
    return await akz.http.post(
        "/auth/v1/token",
        json={
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": secret,
            **extra,
        },
        headers=akz.headers(),
    )


async def test_machines_are_off_until_the_directory_turns_them_on(akz):
    with pytest.raises(ServiceError) as refused:
        await _machine(akz)
    assert "not turned on" in str(refused.value)


async def test_a_machine_exchanges_its_key_for_a_token_that_says_it_is_a_machine(akz):
    _on(akz)
    await akz.admin.put(
        f"{BASE}/roles", json={"name": "reader", "permissions": ["orders:read", "orders:list"]}
    )
    made = await _machine(
        akz, roles=["reader"], permissions=["reports:write"], description="Nightly report agent"
    )
    assert made["kind"] == "agent" and made["status"] == "active"
    key = await akz.admin.post(f"{BASE}/machines/{made['id']}/keys", json={"name": "prod"})
    secret = key["key"]
    assert secret.startswith("pbm_") and key["client_id"] == made["id"] and key["expires_at"]

    answer = await _token(akz, made["id"], secret)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["token_type"] == "Bearer" and body["expires_in"] == 15 * 60
    claims = verify_user_token(
        body["access_token"], akz.settings.jwt_master_secret, env="development"
    )
    assert claims["sub"] == made["id"] and claims["sid"].startswith("machine:")
    assert claims["actor"] == {"type": "machine", "kind": "agent", "name": "report-bot"}
    assert set(claims["perms"]) == {"orders:read", "orders:list", "reports:write"}
    assert claims["roles"] == ["reader"] and claims["email"] is None


async def test_scopes_on_the_key_and_the_request_only_narrow_never_widen(akz):
    _on(akz)
    made = await _machine(akz, permissions=["orders:read", "orders:write", "files:read"])
    key = await akz.admin.post(
        f"{BASE}/machines/{made['id']}/keys",
        json={"name": "ro", "scopes": ["orders:*", "files:read"]},
    )
    first = (await _token(akz, made["id"], key["key"])).json()
    assert set(first["scope"].split()) == {"orders:read", "orders:write", "files:read"}
    narrowed = (await _token(akz, made["id"], key["key"], scope="orders:read secrets:read")).json()
    assert narrowed["scope"] == "orders:read"


async def test_a_wrong_secret_wrong_id_or_revoked_key_gets_one_answer(akz):
    _on(akz)
    one, other = await _machine(akz, name="one"), await _machine(akz, name="two")
    key = await akz.admin.post(f"{BASE}/machines/{one['id']}/keys", json={})
    assert (await _token(akz, one["id"], key["key"])).status_code == 200
    for client_id, secret in (
        (other["id"], key["key"]),
        (one["id"], "pbm_" + "x" * 40),
        (one["id"], "nope"),
    ):
        refused = await _token(akz, client_id, secret)
        assert refused.status_code == 401 and "invalid credentials" in refused.text
    await akz.admin.delete(f"{BASE}/machines/{one['id']}/keys/{key['id']}")
    assert (await _token(akz, one["id"], key["key"])).status_code == 401


async def test_disabling_a_machine_stops_every_key_and_enabling_restores_them(akz):
    _on(akz)
    made = await _machine(akz)
    key = await akz.admin.post(f"{BASE}/machines/{made['id']}/keys", json={})
    await akz.admin.patch(f"{BASE}/machines/{made['id']}", json={"disabled": True})
    assert (await _token(akz, made["id"], key["key"])).status_code == 401
    await akz.admin.patch(f"{BASE}/machines/{made['id']}", json={"disabled": False})
    assert (await _token(akz, made["id"], key["key"])).status_code == 200


async def test_the_directory_limits_machines_keys_and_how_long_a_key_lives(akz):
    _on(akz, max_machines=1, max_keys_per_machine=1, max_days=30)
    made = await _machine(akz)
    with pytest.raises(ServiceError) as second:
        await _machine(akz, name="another")
    assert "at most 1 machines" in str(second.value)
    with pytest.raises(ServiceError) as long_lived:
        await akz.admin.post(f"{BASE}/machines/{made['id']}/keys", json={"expires_in_days": 90})
    assert "at most 30 days" in str(long_lived.value)
    await akz.admin.post(f"{BASE}/machines/{made['id']}/keys", json={})
    with pytest.raises(ServiceError) as third:
        await akz.admin.post(f"{BASE}/machines/{made['id']}/keys", json={})
    assert "at most 1 keys" in str(third.value)


async def test_names_are_unique_kinds_are_checked_and_keys_are_never_listed_in_full(akz):
    _on(akz)
    made = await _machine(akz)
    with pytest.raises(ServiceError) as same:
        await _machine(akz)
    assert "already exists" in str(same.value)
    with pytest.raises(ServiceError) as kind:
        await _machine(akz, name="x", kind="robot")
    assert "kind must be" in str(kind.value)
    await akz.admin.post(f"{BASE}/machines/{made['id']}/keys", json={"name": "a"})
    shown = await akz.admin.get(f"{BASE}/machines/{made['id']}")
    assert (
        shown["keys"] == 1
        and "key" not in shown["key_list"][0]
        and shown["key_list"][0]["prefix"].startswith("pbm_")
    )
    listed = (await akz.admin.get(f"{BASE}/machines"))["data"]
    assert [m["name"] for m in listed] == ["report-bot"] and listed[0]["keys"] == 1


async def test_a_machine_token_cannot_use_routes_meant_for_people(akz):
    _on(akz)
    made = await _machine(akz)
    key = await akz.admin.post(f"{BASE}/machines/{made['id']}/keys", json={})
    token = (await _token(akz, made["id"], key["key"])).json()["access_token"]
    me = await akz.http.get("/auth/v1/user", headers=akz.headers(token=token))
    assert me.status_code == 403 and "people, not machines" in me.text


async def test_a_bearer_key_mints_a_short_lived_token_like_a_persons_key(akz):
    _on(akz)
    made = await _machine(akz, permissions=["orders:read"])
    key = await akz.admin.post(f"{BASE}/machines/{made['id']}/keys", json={})
    minted = await machines.mint(
        key["key"], env="development", config=_config(akz), secret=akz.settings.jwt_master_secret
    )
    claims = verify_user_token(minted, akz.settings.jwt_master_secret, env="development")
    assert claims["actor"]["type"] == "machine" and claims["perms"] == ["orders:read"]
    await akz.admin.delete(f"{BASE}/machines/{made['id']}")
    with pytest.raises(machines.MachineRefused):
        await machines.mint(
            key["key"],
            env="development",
            config=_config(akz),
            secret=akz.settings.jwt_master_secret,
        )


def test_a_machine_reads_as_a_machine_in_policies_and_a_person_does_not():
    from pawabase_server.core.principal import Principal, policy_auth

    bot = Principal(
        "user",
        {
            "sub": "m1",
            "perms": ["orders:read"],
            "actor": {"type": "machine", "kind": "agent", "name": "bot"},
        },
    )
    person = Principal("user", {"sub": "u1", "email": "a@b.co"})
    assert (
        policy_auth(bot)["actor_type"] == "machine"
        and policy_auth(bot)["actor"]["kind"] == "agent"
        and bot.is_machine
    )
    assert (
        policy_auth(person)["actor_type"] == "user"
        and policy_auth(person)["actor"] is None
        and not person.is_machine
    )
    assert policy_auth(None)["actor_type"] is None
