"""Flows, custom routes, events, webhooks, schedules and jobs."""

import hashlib
import hmac
import json
import textwrap

import httpx
import pytest
from gatekit import KeyRejected

from tests.conftest import ServiceError

ENV = "/platform/v1/envs/development"

ORDERS = {
    "name": "orders",
    "fields": [
        {"name": "total", "type": "number", "required": True},
        {"name": "status", "type": "string", "default": "new"},
    ],
    "operations": {
        "create": {"enabled": True, "policy": "authenticated"},
        "get": {"enabled": True, "policy": "public"},
    },
}


def node(node_id, block, **config):
    return {"id": node_id, "data": {"block": block, "config": config}, "position": {"x": 0, "y": 0}}


def edge(source, target, handle=None):
    return {
        "id": f"{source}-{target}",
        "source": source,
        "target": target,
        **({"sourceHandle": handle} if handle else {}),
    }


PAY_FLOW = {
    "name": "pay-order",
    "definition": {
        "nodes": [
            node("start", "trigger.http", method="POST", path="/orders/{id}/pay"),
            node("load", "resource.get", resource="orders", id="{{ input.params.id }}"),
            node(
                "paid",
                "resource.update",
                resource="orders",
                id="{{ input.params.id }}",
                data={"status": "paid"},
            ),
            node(
                "event",
                "event.emit",
                event="order.paid",
                payload={
                    "id": "{{ steps.load.output.id }}",
                    "total": "{{ steps.load.output.total }}",
                },
            ),
            node(
                "log",
                "log.write",
                level="info",
                category="billing",
                code="order_paid",
                message="Order payment completed",
                tags={"operation": "pay"},
                data={
                    "order_id": "{{ steps.load.output.id }}",
                    "password": "must-not-appear",
                },
            ),
            node(
                "reply",
                "response.return",
                status=200,
                body={"paid": True, "order": "{{ steps.paid.output }}", "by": "{{ auth.user_id }}"},
            ),
            node(
                "missing",
                "error.raise",
                status=404,
                message="no such order",
                code="order_not_found",
            ),
        ],
        "edges": [
            edge("start", "load"),
            edge("load", "paid"),
            edge("load", "missing", "missing"),
            edge("paid", "log"),
            edge("log", "event"),
            edge("event", "reply"),
        ],
    },
}

NOTIFY_FLOW = {
    "name": "on-order-paid",
    "definition": {
        "nodes": [
            node("start", "trigger.event", event="order.paid"),
            node(
                "store", "cache.set", key="last-paid", value="{{ input.event.payload.id }}", ttl=60
            ),
            node("metric", "metric.increment", name="orders.paid"),
        ],
        "edges": [edge("start", "store"), edge("store", "metric")],
    },
}

ROUTES_CODE = textwrap.dedent(
    """
    from sillo import HttpContext, Router

    router = Router(prefix="/x/acme")

    @router.get("/hello")
    async def hello(ctx: HttpContext):
        return {"hello": "from normal Sillo code"}
    """
)


@pytest.fixture
async def acme(api, settings, tmp_path):
    from tests.conftest import reload_code

    code = tmp_path / "code"
    code.mkdir(parents=True)
    (code / "routes.py").write_text(ROUTES_CODE)
    await reload_code(api)
    await api.studio.post(f"{ENV}/resources", json=ORDERS)
    await api.studio.post(f"{ENV}/resources/orders/migrate")
    for flow in (PAY_FLOW, NOTIFY_FLOW):
        await api.studio.post(f"{ENV}/flows", json=flow)
    await api.studio.post(
        f"{ENV}/routes",
        json={
            "method": "POST",
            "path": "/orders/{id}/pay",
            "handler": "pay-order",
            "policy": "authenticated",
            "name": "Pay order",
        },
    )
    return api


async def test_custom_route_flow_and_event_consumer(acme):
    api = acme
    ada = api.user_headers("development", user_id="7")
    order = (await api.http.post("/rest/v1/orders", json={"total": 42.5}, headers=ada)).json()
    paid = await api.http.post(f"/rest/v1/orders/{order['id']}/pay", headers=ada)
    assert paid.status_code == 200, paid.text
    assert (
        paid.json()["paid"] is True
        and paid.json()["order"]["status"] == "paid"
        and paid.json()["by"] == "7"
    )

    missing = await api.http.post("/rest/v1/orders/999/pay", headers=ada)
    assert missing.status_code == 404 and missing.json()["error"] == "order_not_found"
    assert (
        await api.http.post(
            f"/rest/v1/orders/{order['id']}/pay", headers=api.context_headers("development")
        )
    ).status_code == 401

    await api.drain()
    await api.app.state["request_rollup"].flush()
    state = await api.platform.state("development")
    assert await api.platform.cache_get(state, "user:last-paid") == order["id"]
    events = (await api.studio.get(f"{ENV}/events?name=order.paid"))["data"]
    consumer = events[0]["consumers"][0] if events else {}
    assert {k: consumer.get(k) for k in ("type", "target", "status")} == {
        "type": "flow",
        "target": "on-order-paid",
        "status": "queued",
    }
    assert consumer["ref"] and consumer["node"]  # which trigger node of the flow the event entered
    assert events[0]["routed_at"]
    runs = (await api.studio.get(f"{ENV}/flow-runs"))["data"]
    assert {run["flow"] for run in runs} == {"pay-order", "on-order-paid"}
    graph = (await api.studio.get(f"{ENV}/events-graph"))["data"]
    paid_edge = next(item for item in graph if item["event"] == "order.paid")
    assert (
        "flow:pay-order" in paid_edge["producers"]
        and paid_edge["consumers"][0]["target"] == "on-order-paid"
    )
    metrics = (await api.studio.get(f"{ENV}/metrics?name=orders.paid"))["data"]
    assert metrics and metrics[0]["value"] == 1

    request_id = paid.headers["x-request-id"]
    request_rows = (await api.studio.get(f"{ENV}/requests", params={"request_id": request_id}))[
        "data"
    ]
    assert request_rows and request_rows[0]["user"] == "7"
    detail = await api.studio.get(f"{ENV}/requests/{request_id}")
    assert {run["flow"] for run in detail["flow_runs"]} == {"pay-order", "on-order-paid"}
    assert "order.paid" in {event["name"] for event in detail["events"]}
    assert detail["jobs"] and detail["summary"]["logs"] == 1
    assert detail["logs"][0]["code"] == "order_paid"
    assert detail["logs"][0]["data"]["password"] == "[redacted]"


async def test_python_routes(acme):
    api = acme
    anon = api.context_headers("development")
    hello = await api.http.get("/rest/v1/x/acme/hello", headers=anon)
    assert hello.json() == {"hello": "from normal Sillo code"}
    assert api.platform.code.router is not None


async def test_manual_run_and_validation(acme):
    api = acme
    order = await api.studio.post(f"{ENV}/resources/orders/records", json={"total": 10})
    run = await api.studio.post(
        f"{ENV}/flows/pay-order/run", json={"input": {"params": {"id": str(order["id"])}}}
    )
    assert run["status"] == "succeeded" and run["response"]["status"] == 200
    assert [step["node"] for step in run["trace"]] == [
        "start",
        "load",
        "paid",
        "log",
        "event",
        "reply",
    ]
    broken = {"name": "broken", "definition": {"nodes": [node("a", "nope")], "edges": []}}
    from tests.conftest import ServiceError

    with pytest.raises(ServiceError) as refused:
        await api.studio.post(f"{ENV}/flows", json=broken)
    assert refused.value.status == 422 and refused.value.body["problems"]
    blocks = await api.studio.get("/platform/v1/blocks")
    assert blocks["count"] >= 50


async def test_outbound_webhooks_are_signed_and_retried(acme):
    api = acme
    received = []
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(503)
        received.append(request)
        return httpx.Response(200, json={"ok": True})

    api.platform.outbound = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    hook = await api.studio.post(
        f"{ENV}/webhooks",
        json={"name": "erp", "url": "https://erp.example.com/hooks", "events": ["orders.*"]},
    )
    secret = hook["secret"]
    await api.studio.post(f"{ENV}/resources/orders/records", json={"total": 5})
    await api.drain(timeout=15)
    assert received, "the endpoint never got a delivery"
    request = received[0]
    body = request.content
    signature = dict(
        part.split("=", 1) for part in request.headers["pawabase-signature"].split(",")
    )
    expected = hmac.new(
        secret.encode(), f"{signature['t']}.".encode() + body, hashlib.sha256
    ).hexdigest()
    assert signature["v1"] == expected
    assert json.loads(body)["event"] == "orders.created"
    deliveries = (await api.studio.get(f"{ENV}/webhook-deliveries"))["data"]
    assert deliveries[0]["status"] == "delivered" and deliveries[0]["attempts"] == 2


async def test_inbound_hooks_verify_signatures(acme):
    api = acme
    hook = await api.studio.post(
        f"{ENV}/inbound-hooks", json={"slug": "stripe", "target": "payment.completed"}
    )
    secret = hook["secret"]
    body = json.dumps({"amount": 100}).encode()
    good = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert (
        await api.http.post(
            "/hooks/v1/development/stripe", content=body, headers={"x-signature": "bad"}
        )
    ).status_code == 401
    ok = await api.http.post(
        "/hooks/v1/development/stripe",
        content=body,
        headers={"x-signature": f"sha256={good}", "content-type": "application/json"},
    )
    assert ok.status_code == 202
    await api.drain()
    events = (await api.studio.get(f"{ENV}/events?name=payment.completed"))["data"]
    assert events[0]["payload"]["body"] == {"amount": 100}


async def test_inbound_hooks_verify_paystack_sha512_signatures(acme):
    api = acme
    hook = await api.studio.post(
        f"{ENV}/inbound-hooks",
        json={
            "slug": "paystack",
            "target": "payment.completed",
            "verification": "hmac-sha512",
            "signature_header": "x-paystack-signature",
        },
    )
    secret = hook["secret"]
    body = json.dumps({"event": "charge.success", "data": {"reference": "PAY-1"}}).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha512).hexdigest()
    response = await api.http.post(
        "/hooks/v1/development/paystack",
        content=body,
        headers={"x-paystack-signature": signature, "content-type": "application/json"},
    )
    assert response.status_code == 202
    await api.drain()
    events = (await api.studio.get(f"{ENV}/events?name=payment.completed"))["data"]
    assert events[0]["payload"]["body"]["event"] == "charge.success"


async def test_inbound_hooks_verify_timestamped_signatures(acme):
    import time

    api = acme
    hook = await api.studio.post(
        f"{ENV}/inbound-hooks",
        json={
            "slug": "bachs",
            "target": "payment.completed",
            "verification": "hmac-sha256-ts",
            "signature_header": "x-bachs-signature-v2",
        },
    )
    secret = hook["secret"]
    body = json.dumps({"type": "collection.succeeded", "data": {"checkout_id": "chk_1"}}).encode()

    def sign(stamp, key=secret):
        return hmac.new(key.encode(), f"{stamp}.".encode() + body, hashlib.sha256).hexdigest()

    async def post(headers):
        return await api.http.post(
            "/hooks/v1/development/bachs",
            content=body,
            headers={"content-type": "application/json", **headers},
        )

    now = int(time.time())
    # The t=…,v1=… form, with a second v1 as during a secret rotation.
    header = f"t={now},v1={sign(now, 'the-old-secret')},v1={sign(now)}"
    assert (await post({"x-bachs-signature-v2": header})).status_code == 202
    # A stale delivery, a wrong secret, and a body signed without the timestamp are all refused.
    old = now - 3600
    assert (await post({"x-bachs-signature-v2": f"t={old},v1={sign(old)}"})).status_code == 401
    assert (
        await post({"x-bachs-signature-v2": f"t={now},v1={sign(now, 'nope')}"})
    ).status_code == 401
    bare = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert (await post({"x-bachs-signature-v2": f"t={now},v1={bare}"})).status_code == 401


async def test_schedules_and_jobs(acme):
    api = acme
    await api.studio.post(
        f"{ENV}/schedules",
        json={
            "name": "nightly",
            "cron": "0 3 * * *",
            "target_type": "event",
            "target": "reports.due",
            "payload": {"kind": "daily"},
        },
    )
    from tests.conftest import ServiceError

    with pytest.raises(ServiceError):
        await api.studio.post(
            f"{ENV}/schedules",
            json={"name": "bad", "cron": "nope", "target_type": "event", "target": "x"},
        )
    fired = await api.studio.post(f"{ENV}/schedules/nightly/run")
    assert fired["last_status"] == "emitted" and fired["run_count"] == 1
    workers = (await api.studio.get("/platform/v1/workers"))["data"]
    assert workers[0]["name"].startswith("inline")


async def lookup_key(api, key, env=None):
    """Kessi resolves keys. The old lookup_key assertions stay; this asks the fake kessi."""
    body = {"key": key}
    if env is not None:
        body["env"] = env
    answered = api.kessi.handle(httpx.Request("POST", "http://kessi.test/internal/v1/keys/resolve", content=json.dumps(body).encode()))
    parsed = answered.json() if answered.content else None
    if answered.status_code != 200:
        raise KeyRejected(parsed if isinstance(parsed, str) else str(parsed))
    return parsed


async def test_internal_key_resolution_and_config(acme, settings):
    api = acme
    created = await api.studio.post(
        f"{ENV}/keys", json={"name": "ci", "role": "secret", "scopes": ["resource:read"]}
    )
    resolved = await lookup_key(api, created["key"])
    assert resolved == {
        **resolved,
        "env": "development",
        "role": "service",
        "scopes": ["resource:read"],
    }
    with pytest.raises(KeyRejected, match="environment"):
        await lookup_key(api, created["key"], "production")
    assert (await lookup_key(api, created["key"], "development"))["env"] == "development"
    await api.studio.post(f"{ENV}/keys/{created['id']}/revoke")
    with pytest.raises(KeyRejected):
        await lookup_key(api, created["key"])
    await api.studio.put(f"{ENV}/secrets/GOOGLE_SECRET", json={"value": "s3cr3t-value-123"})
    await api.studio.patch(
        ENV,
        json={
            "auth": {
                "providers": {
                    "google": {"client_id": "abc", "client_secret": "secret://GOOGLE_SECRET"}
                }
            }
        },
    )
    config = await api.platform.auth_settings("development")
    assert config["auth"]["providers"]["google"]["client_secret"] == "s3cr3t-value-123"
    listing = (await api.studio.get(f"{ENV}/secrets"))["data"]
    assert listing[0]["name"] == "GOOGLE_SECRET" and "s3cr3t" not in json.dumps(listing)


async def test_dispatch_tolerates_a_worker_recording_the_job_first(api):
    """With a separate worker, a job can be picked up and recorded between
    the push and the dispatcher's own record. Neither side may fail, and the
    worker's status must survive."""
    from hustl.jobs.flows import RunFlowJob
    from hustl.jobs.models import JobRun

    platform = api.platform
    push = platform.queue.push

    async def racing_push(queue, *, env, job, params, delay=0, id=None, using=None):
        # Held back an hour so the test's own worker can't run it (and mark it failed) before the
        # assertion: what is being tested is the dispatcher's record, not the run.
        job_id = await push(queue, env=env, job=job, params=params, delay=3600, id=id, using=using)
        await JobRun.create(
            id=job_id, project="p", env="e", queue=queue, job="RunFlowJob", status="active"
        )
        return job_id

    platform.queue.push = racing_push
    try:
        job_id = await platform.dispatch(
            RunFlowJob, project="p", env="e", flow="f", target="f", source="event"
        )
    finally:
        platform.queue.push = push
    row = await JobRun.get(id=job_id)
    assert (row.status, row.target, row.source) == ("active", "f", "event")


async def test_flows_carry_tags(acme):
    api = acme
    flow = {**NOTIFY_FLOW, "tags": [" Billing ", "billing", "Orders"]}
    saved = await api.studio.post(f"{ENV}/flows", json={**flow, "name": "tagged-flow"})
    assert saved["tags"] == ["billing", "orders"]
    listed = await api.studio.get(f"{ENV}/flows")
    assert next(f for f in listed["data"] if f["name"] == "tagged-flow")["tags"] == [
        "billing",
        "orders",
    ]
    plain = next(f for f in listed["data"] if f["name"] == "pay-order")
    assert plain["tags"] == []


async def test_inbound_calls_are_kept_and_an_accepted_one_can_be_replayed(acme):
    api = acme
    hook = await api.studio.post(f"{ENV}/inbound-hooks", json={"slug": "shop", "target": "shop.paid"})
    secret = hook["secret"]
    body = json.dumps({"order": 7}).encode()
    good = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    bad = await api.http.post("/hooks/v1/development/shop", content=body, headers={"x-signature": "nope", "authorization": "Bearer keep-out"})
    assert bad.status_code == 401
    missing = await api.http.post("/hooks/v1/development/shop", content=body)
    assert missing.status_code == 401
    ok = await api.http.post("/hooks/v1/development/shop", content=body, headers={"x-signature": good, "content-type": "application/json"})
    assert ok.status_code == 202
    await api.drain()

    calls = (await api.studio.get(f"{ENV}/inbound-calls?hook=shop"))["data"]
    assert [c["status"] for c in calls] == ["accepted", "rejected", "rejected"]
    assert calls[1]["error"].startswith("no signature") and calls[2]["error"] == "invalid signature"
    assert "body" not in calls[0] and calls[0]["result"]["event_id"]
    # A refused call keeps what came, never the credentials or the signature itself.
    refused = await api.studio.get(f"{ENV}/inbound-calls/{calls[2]['id']}")
    assert "authorization" not in refused["headers"] and refused["headers"]["x-signature"] == "(present)"
    assert json.loads(refused["body"]) == {"order": 7}
    assert (await api.studio.get(f"{ENV}/inbound-calls/{calls[1]['id']}"))["headers"]["x-signature"] == "(missing)"

    # Only a call that was let in can be sent again; it fires the event once more and is kept as a replay.
    with pytest.raises(ServiceError) as refused_replay:
        await api.studio.post(f"{ENV}/inbound-calls/{calls[2]['id']}/replay")
    assert refused_replay.value.status == 409
    again = await api.studio.post(f"{ENV}/inbound-calls/{calls[0]['id']}/replay")
    assert again["event_id"] and again["call_id"]
    await api.drain()
    events = (await api.studio.get(f"{ENV}/events?name=shop.paid"))["data"]
    assert len(events) == 2 and all(e["payload"]["body"] == {"order": 7} for e in events)
    newest = (await api.studio.get(f"{ENV}/inbound-calls?hook=shop&limit=1"))["data"][0]
    assert newest["replay_of"] == calls[0]["id"] and newest["status"] == "accepted"


async def test_an_outbound_endpoint_secret_can_be_rotated(acme):
    api = acme
    received = []
    api.platform.outbound = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: received.append(request) or httpx.Response(200)))
    first = await api.studio.post(f"{ENV}/webhooks", json={"name": "crm", "url": "https://crm.example.com/in", "events": ["pawabase.test"]})
    rotated = await api.studio.post(f"{ENV}/webhooks/crm/rotate-secret")
    assert rotated["secret"].startswith("whsec_") and rotated["secret"] != first["secret"]
    await api.studio.post(f"{ENV}/webhooks/crm/test")
    await api.drain(timeout=15)
    request = received[-1]
    signature = dict(part.split("=", 1) for part in request.headers["pawabase-signature"].split(","))
    expected = hmac.new(rotated["secret"].encode(), f"{signature['t']}.".encode() + request.content, hashlib.sha256).hexdigest()
    assert signature["v1"] == expected
