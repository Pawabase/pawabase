import json

import fakeredis.aioredis as fakeredis
import pytest
from sillo import HttpContext, SilloApp
from sillo.testclient import TestClient
from sillo.websockets import WebSocketContext

from gatekit import GateMiddleware, client_ip, install_errors, manage, policy_context, require_context, require_principal, wire
from gatekit.testing import SECRET, FakeKessi


@pytest.fixture
def kessi():
    return FakeKessi()


@pytest.fixture
def redis():
    return fakeredis.FakeRedis(decode_responses=True)


@pytest.fixture
def client(kessi, redis):
    kit = kessi.kit(redis=redis)
    app = SilloApp()
    app.use(GateMiddleware, kit=kit)
    install_errors(app)

    @app.get("/rest/v1/open")
    async def open_(ctx: HttpContext):
        return {"env": require_context(ctx).env, "ip": client_ip(ctx)}

    @app.get("/rest/v1/me")
    async def me(ctx: HttpContext):
        return {"sub": require_principal(ctx).identity}

    @app.get("/rest/v1/editors")
    async def editors(ctx: HttpContext):
        decision = await (await kit.engine(require_context(ctx).env)).check("editors", policy_context(ctx))
        return {"allowed": bool(decision)}

    @app.get("/platform/v1/envs/{env}/things")
    async def things(ctx: HttpContext, env: str):
        manage(ctx, env)
        return {"ok": True}

    @app.get("/healthz")
    async def healthz(ctx: HttpContext):
        return {"ok": True}

    @app.ws_route("/realtime/v1/ws")
    async def ws(ctx: WebSocketContext):
        await ctx.accept()
        await ctx.send_json({"sub": require_principal(ctx).identity})
        await ctx.close()

    app.state["kit"] = kit
    with TestClient(app) as c:
        yield c


def test_a_key_is_needed_and_must_be_right(client, kessi):
    assert client.get("/healthz").status_code == 200
    missing = client.get("/rest/v1/open")
    assert missing.status_code == 401 and missing.json()["error"] == "missing_api_key"
    wrong = client.get("/rest/v1/open", headers={"apikey": "pb_pk_wrong"})
    assert wrong.status_code == 401 and wrong.json()["error"] == "invalid_api_key"
    assert client.get("/rest/v1/open", headers=kessi.headers()).json()["env"] == "development"
    assert client.get("/rest/v1/open", headers=kessi.headers(env="production")).json()["env"] == "production"
    assert client.get("/rest/v1/open", headers=kessi.headers(env="nowhere")).status_code == 401


def test_people_and_their_keys(client, kessi):
    assert client.get("/rest/v1/me", headers=kessi.headers()).status_code == 401
    assert client.get("/rest/v1/me", headers=kessi.headers("u1")).json() == {"sub": "u1"}
    crossed = {**kessi.headers(env="production"), "authorization": f"Bearer {kessi.token('u1', 'development')}"}
    assert client.get("/rest/v1/me", headers=crossed).json()["error"] == "invalid_token"
    old = {**kessi.headers(), "authorization": f"Bearer {kessi.token('u1', ttl=-60)}"}
    assert client.get("/rest/v1/me", headers=old).json()["error"] == "token_expired"
    kessi.exchanges["pbu_abc"] = {"sub": "u2"}
    assert client.get("/rest/v1/me", headers={**kessi.headers(), "authorization": "Bearer pbu_abc"}).json() == {"sub": "u2"}
    assert client.get("/rest/v1/me", headers={**kessi.headers(), "authorization": "Bearer pbu_no"}).json()["error"] == "invalid_credentials"


def test_management_routes_need_a_secret_key_that_reaches_the_environment(client, kessi):
    path = "/platform/v1/envs/production/things"
    assert client.get(path, headers=kessi.headers()).status_code == 401
    assert client.get(path, headers=kessi.headers(secret=True)).status_code == 200
    kessi.keys["pb_sk_dev"] = {"role": "service", "key_id": "dev", "environments": ["development"]}
    assert client.get(path, headers={"apikey": "pb_sk_dev"}).status_code == 403


def test_a_keys_own_rules(client, kessi):
    kessi.keys["pb_sk_ip"] = {"role": "service", "key_id": "ip", "allowed_ips": ["10.0.0.0/8"]}
    assert client.get("/rest/v1/open", headers={"apikey": "pb_sk_ip"}).json()["error"] == "ip_not_allowed"
    kessi.keys["pb_sk_scoped"] = {"role": "service", "key_id": "s", "scopes": ["storage:read"]}
    assert client.get("/rest/v1/open", headers={"apikey": "pb_sk_scoped"}).json()["error"] == "scope_not_allowed"
    kessi.keys["pb_pk_down"] = {"role": "anon", "key_id": "m", "maintenance": {"enabled": True}}
    assert client.get("/rest/v1/open", headers={"apikey": "pb_pk_down"}).status_code == 503


def test_named_policies_follow_a_change(client, kessi, redis):
    kessi.policies["development"]["editors"] = {"role": "editor"}
    assert client.get("/rest/v1/editors", headers=kessi.headers("u1", roles=["editor"])).json() == {"allowed": True}
    assert client.get("/rest/v1/editors", headers=kessi.headers("u1")).json() == {"allowed": False}
    kessi.policies["development"]["editors"] = True
    client.portal.call(redis.incr, "pawabase:policy_version")
    client.app.state["kit"]._polled = 0
    assert client.get("/rest/v1/editors", headers=kessi.headers("u1")).json() == {"allowed": True}


def test_a_revoked_key_stops_and_an_outage_does_not(client, kessi, redis):
    kit = client.app.state["kit"]
    headers = {"apikey": SECRET}
    assert client.get("/rest/v1/open", headers=headers).status_code == 200
    kessi.down = True
    for key in kit._answers:
        kit._answers[key] = (0.0, kit._answers[key][1])
    assert client.get("/rest/v1/open", headers=headers).status_code == 200  # the last good answer
    assert client.get("/rest/v1/open", headers={"apikey": "pb_pk_new"}).status_code == 503
    client.portal.call(redis.sadd, "pawabase:revoked_keys", "sk")
    kit._polled = 0
    assert client.get("/rest/v1/open", headers=headers).status_code == 401


def test_websockets_pass_the_same_gate(client, kessi):
    with client.websocket_connect(f"/realtime/v1/ws?apikey=pb_pk_test_publishable&access_token={kessi.token('u9')}") as ws:
        assert ws.receive_json() == {"sub": "u9"}
    with pytest.raises(Exception), client.websocket_connect("/realtime/v1/ws?apikey=pb_pk_bad") as ws:
        ws.receive_json()


def test_wire_records_requests_for_nesto(kessi, redis):
    app = SilloApp()
    wire(app, service="demo", kit=kessi.kit(redis=redis), redis=redis)

    @app.get("/rest/v1/open")
    async def open_(ctx: HttpContext):
        return {"env": require_context(ctx).env}

    with TestClient(app) as c:
        c.get("/rest/v1/open?apikey=" + SECRET, headers=kessi.headers("u1"))
        entries = c.portal.call(redis.xrange, "pawabase:requests")
    row = json.loads(entries[0][1]["request"])
    assert (row["service"], row["env"], row["status"], row["user"], row["path"]) == ("demo", "development", 200, "u1", "/rest/v1/open")
    assert SECRET not in json.dumps(row)
