"""The Bachs integration: install it, start a payment, and trust only what Bachs itself confirms.

Bachs is played by a stand-in behind the platform's outbound HTTP client, so the real flows, routes, hook and installer all run.
"""

import asyncio
import hashlib
import hmac
import json
import time

import httpx
import pytest

ENV = "/platform/v1/envs/development"
KEY = "sk_sandbox_testkey_000000000000"
LIVE_KEY = "sk_live_testkey_111111111111"
HOOK = "/hooks/v1/development/bachs"
PUBLIC = "https://api.example.com"


class FakeBachs:
    """Just enough of Bachs: keys, checkouts, the checkout you can read back, and webhook endpoints."""

    def __init__(self):
        self.checkouts: dict[str, dict] = {}
        self.requests: list[httpx.Request] = []
        self.key_answer = 200  # what GET /v1/payments says: 200, 401 or 403
        self.endpoint_answer = 201
        self.keys = {KEY}
        self.by_key: dict[str, dict] = {}
        self.fail_checkouts = 0
        self.secret = "whsec_" + "ab12" * 10

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path, method = request.url.path, request.method
        if request.headers.get("authorization", "").removeprefix("Bearer ") not in self.keys:
            return httpx.Response(401, json={"detail": "bad key"})
        if path == "/v1/payments" and method == "GET":
            return httpx.Response(self.key_answer, json={"items": []})
        if path == "/v1/checkout-sessions" and method == "POST":
            if self.fail_checkouts:
                self.fail_checkouts -= 1
                return httpx.Response(500, json={"detail": "try again"})
            body = json.loads(request.content)
            remembered = self.by_key.get(request.headers.get("idempotency-key", ""))
            if remembered:  # Bachs answers a repeat of the same key with the same checkout
                return httpx.Response(201, json=remembered)
            chk = f"chk_{len(self.checkouts) + 1:04d}"
            self.checkouts[chk] = {
                "checkout_id": chk,
                "status": "open",
                "payment_status": "requires_payment_method",
                "amount": body["pricing"]["amount"],
                "currency": body["pricing"]["currency"],
                "reference": body["reference"],
                "charge": None,
                "payment_method": None,
                "metadata": body.get("metadata"),
            }
            made = {
                "checkout_id": chk,
                "checkout_url": f"https://checkout.bachs.io/c/{chk}",
                "status": "open",
                "expires_at": "2099-01-01T00:00:00Z",
                "reference": body["reference"],
            }
            self.by_key[request.headers.get("idempotency-key", "")] = made
            return httpx.Response(201, json=made)
        if path.startswith("/v1/checkout-sessions/") and method == "GET":
            found = self.checkouts.get(path.rsplit("/", 1)[1])
            return (
                httpx.Response(200, json=found)
                if found
                else httpx.Response(404, json={"detail": "no such checkout"})
            )
        if path == "/v1/webhooks/endpoints" and method == "POST":
            if self.endpoint_answer != 201:
                return httpx.Response(self.endpoint_answer, json={"detail": "no"})
            return httpx.Response(201, json={"endpoint_id": "whe_1", "signing_secret": self.secret})
        return httpx.Response(404, json={"detail": f"unexpected {method} {path}"})

    def pay(self, chk: str, *, amount: str | None = None, currency: str | None = None) -> None:
        row = self.checkouts[chk]
        row.update(
            status="completed",
            payment_status="succeeded",
            completed_at="2099-01-01T00:05:00Z",
            payment_method="CARD",
            charge={"payment_id": f"pay_{chk}", "status": "succeeded"},
        )
        if amount:
            row["amount"] = amount
        if currency:
            row["currency"] = currency

    def calls(self, method: str, path: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == method and r.url.path == path]


@pytest.fixture
async def bachs(api):
    fake = FakeBachs()
    api.platform.settings.outbound_allow_hosts = "sandbox-api.bachs.io,api.bachs.io,api.example.com"
    api.platform.outbound = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    api.fake = fake
    return api


async def install(api, **extra):
    return await api.studio.post(
        f"{ENV}/integrations/bachs/install", json={"api_key": KEY, "public_url": PUBLIC, **extra}
    )


def signed(body: dict, secret: str, *, at: int | None = None) -> tuple[bytes, dict]:
    raw = json.dumps(body).encode()
    stamp = at or int(time.time())
    digest = hmac.new(secret.encode(), f"{stamp}.".encode() + raw, hashlib.sha256).hexdigest()
    return raw, {
        "content-type": "application/json",
        "x-bachs-signature-v2": f"t={stamp},v1={digest}",
    }


async def deliver(api, event_id: str, kind: str, checkout: str, *, secret: str | None = None):
    body = {"id": event_id, "type": kind, "data": {"checkout_id": checkout, "status": "SUCCEEDED"}}
    raw, headers = signed(body, secret or api.fake.secret)
    response = await api.http.post(HOOK, content=raw, headers=headers)
    await api.drain()
    return response


async def start(api, user="u1", amount="5000.00", key=None, **extra):
    headers = api.user_headers("development", user_id=user)
    if key:
        headers["Idempotency-Key"] = key
    return await api.http.post(
        "/rest/v1/bachs/payments",
        json={
            "amount": amount,
            "currency": "ngn",
            "success_url": "https://shop.example.com/thanks",
            "email": "ada@example.com",
            **extra,
        },
        headers=headers,
    )


async def read(api, reference: str, user="u1"):
    return await api.http.get(
        f"/rest/v1/bachs/payments/{reference}",
        headers=api.user_headers("development", user_id=user),
    )


# ── installing ────────────────────────────────────────────────────────────


def flow(name, *nodes, edges=()):
    return {
        "name": name,
        "definition": {
            "nodes": [
                {"id": i, "data": {"block": b, "config": c}, "position": {"x": 0, "y": 0}}
                for i, b, c in nodes
            ],
            "edges": [{"id": f"{a}-{b}", "source": a, "target": b} for a, b in edges],
        },
    }


async def test_install_adds_the_projects_tables_and_nothing_anyone_can_edit(bachs):
    api = bachs
    done = await install(api)
    assert done["mode"] == "sandbox"
    assert done["webhook"]["status"] == "connected"
    status = done["status"]
    assert status["installed"] and status["connected"] and status["webhook"]["enabled"]
    # The data is the project's own: two ordinary tables.
    assert {r["name"] for r in (await api.studio.get(f"{ENV}/resources"))["data"]} >= {
        "bachs_payments",
        "bachs_events",
    }
    # The logic is Pawabase's: no flow, route or webhook was created for anyone to open, change or delete.
    assert (await api.studio.get(f"{ENV}/flows"))["data"] == []
    assert (await api.studio.get(f"{ENV}/routes"))["data"] == []
    assert (await api.studio.get(f"{ENV}/inbound-hooks"))["data"] == []
    # The endpoint was made at Bachs for this server's address, for the events the integration acts on.
    made = json.loads(api.fake.calls("POST", "/v1/webhooks/endpoints")[0].content)
    assert made["url"] == f"{PUBLIC}{HOOK}"
    assert set(made["event_types"]) == {
        "collection.succeeded",
        "collection.failed",
        "checkout.completed",
        "checkout.expired",
    }
    # The keys are Pawabase's too: sealed, not in the project's secrets, and never shown again.
    secrets = json.dumps((await api.studio.get(f"{ENV}/secrets"))["data"])
    assert "BACHS" not in secrets and KEY not in secrets and api.fake.secret not in secrets
    assert KEY not in json.dumps(status) and api.fake.secret not in json.dumps(status)


async def test_install_checks_the_key_first_and_changes_nothing_when_it_is_refused(bachs):
    from pawabase_server.core.clients import ServiceError

    api = bachs
    api.fake.key_answer = 401
    with pytest.raises(ServiceError) as err:
        await install(api)
    assert err.value.status == 401
    assert not (await api.studio.get(f"{ENV}/integrations/bachs"))["installed"]
    assert not [
        r
        for r in (await api.studio.get(f"{ENV}/resources"))["data"]
        if r["name"].startswith("bachs_")
    ]

    api.fake.key_answer = 403  # a key that cannot read or create payments
    with pytest.raises(ServiceError) as err:
        await install(api)
    assert err.value.status == 403 and "scopes" in json.dumps(err.value.body)

    with pytest.raises(ServiceError) as err:  # not a Bachs key at all
        await api.studio.post(
            f"{ENV}/integrations/bachs/install", json={"api_key": "pk_123456789012"}
        )
    assert err.value.status == 422


async def test_install_refuses_to_overwrite_what_is_already_there(bachs):
    from pawabase_server.core.clients import ServiceError

    api = bachs
    await api.studio.post(
        f"{ENV}/resources",
        json={"name": "bachs_payments", "fields": [{"name": "x", "type": "string"}]},
    )
    with pytest.raises(ServiceError) as err:
        await install(api)
    assert err.value.status == 409
    assert "table bachs_payments" in json.dumps(err.value.body)
    assert not (await api.studio.get(f"{ENV}/integrations/bachs"))["connected"]
    with pytest.raises(ServiceError) as again:  # and installing twice is the same refusal
        await api.studio.delete(f"{ENV}/resources/bachs_payments")
        await install(api)
        await install(api)
    assert again.value.status == 409


async def test_a_webhook_that_cannot_be_made_for_you_is_made_by_hand(bachs):
    api = bachs
    api.fake.endpoint_answer = 403
    done = await install(api)
    assert done["webhook"]["status"] == "manual" and "manage webhooks" in done["webhook"]["reason"]
    assert not done["status"]["webhook"]["enabled"]  # nothing can be verified yet
    pasted = await api.studio.post(
        f"{ENV}/integrations/bachs/webhook", json={"secret": api.fake.secret}
    )
    assert pasted["status"] == "connected" and pasted["integration"]["webhook"]["enabled"]


async def test_nobody_can_take_over_the_built_in_endpoints(bachs):
    api = bachs
    await install(api)
    await api.studio.post(
        f"{ENV}/flows",
        json=flow(
            "hijack",
            ("start", "trigger.http", {"method": "POST", "path": "/bachs/payments"}),
            ("reply", "response.return", {"body": {"hijacked": True}}),
            edges=[("start", "reply")],
        ),
    )
    await api.studio.post(
        f"{ENV}/routes",
        json={"method": "POST", "path": "/bachs/payments", "handler": "hijack", "policy": "public"},
    )
    started = await start(api)
    assert started.status_code == 201 and started.json()["checkout_url"].startswith(
        "https://checkout.bachs.io/"
    )  # still Pawabase's code


# ── starting a payment ────────────────────────────────────────────────────


async def test_starting_a_payment_records_it_and_returns_the_checkout(bachs):
    api = bachs
    await install(api)
    started = await start(api, description="Order 77", metadata={"order": "77"})
    assert started.status_code == 201, started.text
    payment = started.json()
    assert payment["status"] == "pending" and payment["checkout_url"].startswith(
        "https://checkout.bachs.io/c/"
    )
    sent = api.fake.calls("POST", "/v1/checkout-sessions")[0]
    body = json.loads(sent.content)
    assert body["pricing"] == {"currency": "NGN", "amount": "5000.00"}
    assert body["reference"] == payment["reference"] and body["customer"] == {
        "email": "ada@example.com"
    }
    assert sent.headers["idempotency-key"] == payment["reference"]
    mine = await read(api, payment["reference"])
    assert mine.json()["payment"]["status"] == "pending"
    assert mine.json()["payment"]["metadata"] == {"order": "77"}


async def test_a_payment_belongs_to_the_person_who_started_it(bachs):
    api = bachs
    await install(api)
    reference = (await start(api, user="u1")).json()["reference"]
    assert (await read(api, reference, user="u2")).status_code == 404
    listed = await api.http.get(
        "/rest/v1/bachs_payments", headers=api.user_headers("development", user_id="u2")
    )
    assert listed.status_code == 200 and listed.json()["data"] == []


async def test_nobody_can_mark_a_payment_paid_through_the_table(bachs):
    api = bachs
    await install(api)
    reference = (await start(api)).json()["reference"]
    me = api.user_headers("development", user_id="u1")
    for attempt in (
        await api.http.post(
            "/rest/v1/bachs_payments",
            json={"reference": "x", "amount": "1", "currency": "NGN", "status": "paid"},
            headers=me,
        ),
        await api.http.patch(
            f"/rest/v1/bachs_payments/{reference}", json={"status": "paid"}, headers=me
        ),
    ):
        assert attempt.status_code in (403, 404, 405), attempt.text
    assert (await read(api, reference)).json()["payment"]["status"] == "pending"


async def test_a_bad_request_is_refused_before_anything_is_recorded(bachs):
    api = bachs
    await install(api)
    me = api.user_headers("development", user_id="u1")
    for body in (
        {"currency": "NGN", "success_url": "https://x.test"},
        {"amount": "five", "currency": "NGN", "success_url": "https://x.test"},
    ):
        assert (
            await api.http.post("/rest/v1/bachs/payments", json=body, headers=me)
        ).status_code == 422
    assert not api.fake.calls("POST", "/v1/checkout-sessions")
    assert (
        await api.http.post(
            "/rest/v1/bachs/payments",
            json={"amount": "1.00", "currency": "NGN", "success_url": "https://x.test"},
        )
    ).status_code in (401, 403)


# ── knowing it was paid ───────────────────────────────────────────────────


async def test_a_signed_delivery_marks_the_payment_paid_after_bachs_confirms_it(bachs):
    api = bachs
    await install(api)
    payment = (await start(api)).json()
    chk = payment["checkout_url"].rsplit("/", 1)[1]
    api.fake.pay(chk)
    assert (await deliver(api, "evt_1", "collection.succeeded", chk)).status_code == 200
    paid = (await read(api, payment["reference"])).json()["payment"]
    assert (
        paid["status"] == "paid"
        and paid["charge_id"] == f"pay_{chk}"
        and paid["payment_method"] == "CARD"
    )
    heard = (await api.studio.get(f"{ENV}/events?name=bachs.payment.paid"))["data"]
    assert (
        len(heard) == 1
        and heard[0]["payload"]["reference"] == payment["reference"]
        and heard[0]["payload"]["user_id"] == "u1"
    )


async def test_an_unsigned_or_stale_delivery_is_refused_and_changes_nothing(bachs):
    api = bachs
    await install(api)
    payment = (await start(api)).json()
    chk = payment["checkout_url"].rsplit("/", 1)[1]
    api.fake.pay(chk)
    body = {"id": "evt_x", "type": "collection.succeeded", "data": {"checkout_id": chk}}
    wrong, headers = signed(body, "whsec_not_the_real_one_at_all_0000")
    assert (await api.http.post(HOOK, content=wrong, headers=headers)).status_code == 401
    old, headers = signed(body, api.fake.secret, at=int(time.time()) - 3600)
    assert (await api.http.post(HOOK, content=old, headers=headers)).status_code == 401
    assert (
        await api.http.post(HOOK, content=old, headers={"content-type": "application/json"})
    ).status_code == 401
    await api.drain()
    assert (await api.studio.get(f"{ENV}/events?name=bachs.payment.paid"))["data"] == []


async def test_a_signed_delivery_alone_is_not_enough_bachs_must_agree(bachs):
    api = bachs
    await install(api)
    payment = (await start(api)).json()
    chk = payment["checkout_url"].rsplit("/", 1)[1]
    # Correctly signed, and claims success, but Bachs says the checkout is still open.
    await deliver(api, "evt_2", "collection.succeeded", chk)
    assert (await read(api, payment["reference"])).json()["payment"]["status"] == "pending"
    assert (await api.studio.get(f"{ENV}/events?name=bachs.payment.paid"))["data"] == []


async def test_a_checkout_paid_for_the_wrong_amount_is_flagged_not_paid(bachs):
    api = bachs
    await install(api)
    payment = (await start(api, amount="5000.00")).json()
    chk = payment["checkout_url"].rsplit("/", 1)[1]
    api.fake.pay(chk, amount="50.00")
    await deliver(api, "evt_3", "collection.succeeded", chk)
    flagged = (await read(api, payment["reference"])).json()["payment"]
    assert flagged["status"] == "flagged" and "does not match" in flagged["failure"]
    assert len((await api.studio.get(f"{ENV}/events?name=bachs.payment.flagged"))["data"]) == 1
    assert (await api.studio.get(f"{ENV}/events?name=bachs.payment.paid"))["data"] == []


async def test_amounts_that_differ_only_in_formatting_still_match(bachs):
    api = bachs
    await install(api)
    payment = (await start(api, amount="5000")).json()  # recorded as sent
    chk = payment["checkout_url"].rsplit("/", 1)[1]
    api.fake.pay(chk, amount="5000.00")  # Bachs spells it at the currency's precision
    await deliver(api, "evt_4", "checkout.completed", chk)
    assert (await read(api, payment["reference"])).json()["payment"]["status"] == "paid"


async def test_a_repeated_delivery_is_handled_once(bachs):
    api = bachs
    await install(api)
    payment = (await start(api)).json()
    chk = payment["checkout_url"].rsplit("/", 1)[1]
    api.fake.pay(chk)
    for _ in range(3):
        assert (await deliver(api, "evt_5", "collection.succeeded", chk)).status_code == 200
    assert len((await api.studio.get(f"{ENV}/events?name=bachs.payment.paid"))["data"]) == 1
    # Another event for the same checkout finds it already paid and changes nothing.
    await deliver(api, "evt_6", "checkout.completed", chk)
    assert len((await api.studio.get(f"{ENV}/events?name=bachs.payment.paid"))["data"]) == 1


async def test_a_paid_payment_never_goes_back(bachs):
    api = bachs
    await install(api)
    payment = (await start(api)).json()
    chk = payment["checkout_url"].rsplit("/", 1)[1]
    api.fake.pay(chk)
    await deliver(api, "evt_7", "collection.succeeded", chk)
    api.fake.checkouts[chk].update(
        status="expired"
    )  # Bachs now says something else, wrongly or not
    await deliver(api, "evt_8", "checkout.expired", chk)
    assert (await read(api, payment["reference"])).json()["payment"]["status"] == "paid"


async def test_an_expired_checkout_is_marked_expired(bachs):
    api = bachs
    await install(api)
    payment = (await start(api)).json()
    chk = payment["checkout_url"].rsplit("/", 1)[1]
    api.fake.checkouts[chk].update(status="expired")
    await deliver(api, "evt_9", "checkout.expired", chk)
    assert (await read(api, payment["reference"])).json()["payment"]["status"] == "expired"


async def test_reading_a_pending_payment_asks_bachs_so_it_does_not_wait_for_the_webhook(bachs):
    api = bachs
    await install(api)
    payment = (await start(api)).json()
    chk = payment["checkout_url"].rsplit("/", 1)[1]
    api.fake.pay(chk)  # no delivery arrives
    assert (await read(api, payment["reference"])).json()["payment"]["status"] == "paid"


async def test_deliveries_for_other_things_are_recorded_and_ignored(bachs):
    api = bachs
    await install(api)
    raw, headers = signed({"id": "evt_10", "type": "payout.paid", "data": {}}, api.fake.secret)
    assert (await api.http.post(HOOK, content=raw, headers=headers)).status_code == 200
    await api.drain()
    rows = (await api.studio.get(f"{ENV}/resources/bachs_events/records"))["data"]
    assert [(r["event_id"], r["outcome"]) for r in rows] == [("evt_10", "ignored")]
    assert not api.fake.calls("GET", "/v1/checkout-sessions/chk_0001")  # nothing was asked of Bachs


async def test_the_studio_test_payment_goes_through_the_same_flow(bachs):
    api = bachs
    await install(api)
    studio_page = "https://studio.pawabase.test/envs/development/integrations/bachs"
    await settings(
        api, redirect_hosts=["shop.example.com"]
    )  # the project's own hosts never include Studio
    made = await api.studio.post(
        f"{ENV}/integrations/bachs/test-payment",
        json={
            "amount": "100.00",
            "currency": "NGN",
            "success_url": studio_page,
            "cancel_url": studio_page,
        },
    )
    assert made["status"] == "pending" and made["checkout_url"].startswith(
        "https://checkout.bachs.io/"
    )
    sent = api.fake.calls("POST", "/v1/checkout-sessions")[-1]
    import json as _json

    body = _json.loads(sent.content)
    assert body["success_url"] == studio_page and "example.com/thanks" not in sent.content.decode()
    # without an address the test is refused rather than sending the buyer to a made-up one
    from pawabase_server.core.clients import ServiceError

    with pytest.raises(ServiceError) as err:
        await api.studio.post(
            f"{ENV}/integrations/bachs/test-payment", json={"amount": "100.00", "currency": "NGN"}
        )
    assert err.value.status == 422


async def test_the_list_shows_each_integration_and_where_it_stands(bachs):
    api = bachs
    before = (await api.studio.get(f"{ENV}/integrations"))["data"]
    assert [
        (i["key"], i["name"], i["category"], i["installed"], i["connected"]) for i in before
    ] == [
        ("bachs", "Bachs", "payments", False, False),
        ("sendly", "Sendly", "messaging", False, False),
    ]
    assert "Hosted checkout" in before[0]["tags"] and before[0]["summary"]
    await install(api)
    after = (await api.studio.get(f"{ENV}/integrations"))["data"]
    assert after[0]["installed"] and after[0]["connected"] and after[0]["mode"] == "sandbox"


async def test_the_key_can_be_replaced_and_only_when_bachs_accepts_it(bachs):
    from pawabase_server.core.clients import ServiceError

    api = bachs
    await install(api)
    before = await api.studio.get(f"{ENV}/integrations/bachs")
    assert (
        before["mode"] == "sandbox"
        and before["key_hint"] == "sk_sandbox_…0000"
        and KEY not in json.dumps(before)
    )
    with pytest.raises(ServiceError) as err:  # Bachs does not know this key yet
        await api.studio.post(f"{ENV}/integrations/bachs/key", json={"api_key": LIVE_KEY})
    assert err.value.status == 401
    assert (await api.studio.get(f"{ENV}/integrations/bachs"))["mode"] == "sandbox"
    api.fake.keys.add(LIVE_KEY)
    swapped = await api.studio.post(f"{ENV}/integrations/bachs/key", json={"api_key": LIVE_KEY})
    assert (
        swapped["mode"] == "live"
        and swapped["integration"]["mode"] == "live"
        and swapped["integration"]["key_hint"] == "sk_live_…1111"
    )
    # New payments use the new key and the live address.
    await start(api)
    assert any(r.url.host == "api.bachs.io" for r in api.fake.requests)


async def test_a_replacement_key_needs_bachs_installed_first(bachs):
    from pawabase_server.core.clients import ServiceError

    with pytest.raises(ServiceError) as err:
        await bachs.studio.post(f"{ENV}/integrations/bachs/key", json={"api_key": KEY})
    assert err.value.status == 409


async def test_a_payment_can_be_checked_with_bachs_from_studio(bachs):
    api = bachs
    await install(api)
    payment = (await start(api)).json()
    chk = payment["checkout_url"].rsplit("/", 1)[1]
    api.fake.pay(chk)
    checked = await api.studio.post(
        f"{ENV}/integrations/bachs/payments/{payment['reference']}/check"
    )
    assert checked["status"] == "paid"
    assert (await read(api, payment["reference"])).json()["payment"]["status"] == "paid"
    assert (await api.studio.post(f"{ENV}/integrations/bachs/payments/bp_nope/check"))[
        "status"
    ] == "unknown"


# ── the interfaces a project has instead of editing anything ──────────────


async def settings(api, **changes):
    return await api.studio.put(f"{ENV}/integrations/bachs/settings", json=changes)


async def test_settings_limit_what_may_be_started(bachs):
    from pawabase_server.core.clients import ServiceError

    api = bachs
    await install(api)
    saved = await settings(
        api,
        currencies=["ngn", "usd"],
        min_amount="100",
        max_amount="10000.00",
        redirect_hosts=["Shop.Example.com"],
        require_email=True,
        expires_in_minutes=30,
    )
    assert saved["settings"]["currencies"] == ["NGN", "USD"] and saved["settings"][
        "redirect_hosts"
    ] == ["shop.example.com"]
    ok = dict(
        amount="500.00",
        currency="NGN",
        email="ada@example.com",
        success_url="https://shop.example.com/thanks",
    )
    me = api.user_headers("development", user_id="u1")

    async def post(**over):
        return await api.http.post("/rest/v1/bachs/payments", json={**ok, **over}, headers=me)

    assert (await post()).status_code == 201
    assert (
        json.loads(api.fake.calls("POST", "/v1/checkout-sessions")[0].content)["expires_in_minutes"]
        == 30
    )
    for over, why in (
        ({"currency": "EUR"}, "not accepted"),
        ({"amount": "50.00"}, "at least 100"),
        ({"amount": "20000.00"}, "at most 10000.00"),
        ({"success_url": "https://evil.example.net/x"}, "success_url must be"),
        ({"email": ""}, "email is required"),
    ):
        refused = await post(**over)
        assert refused.status_code == 422 and why in json.dumps(refused.json()), (
            over,
            refused.text,
        )
    assert (
        len(api.fake.calls("POST", "/v1/checkout-sessions")) == 1
    )  # nothing refused reached Bachs
    with pytest.raises(ServiceError) as err:
        await settings(api, min_amount="900", max_amount="100")
    assert err.value.status == 422
    with pytest.raises(ServiceError) as err:
        await settings(api, before_start_flow="no_such_flow")
    assert err.value.status == 422


async def test_a_before_start_flow_can_price_a_payment_on_the_server(bachs):
    api = bachs
    await install(api)
    await api.studio.post(
        f"{ENV}/flows",
        json=flow(
            "price_order",
            ("start", "trigger.manual", {}),
            (
                "reply",
                "response.return",
                {
                    "body": {
                        "amount": "250.00",
                        "metadata": {"priced_by": "server", "asked_for": "{{ input.amount }}"},
                    }
                },
            ),
            edges=[("start", "reply")],
        ),
    )
    await settings(api, before_start_flow="price_order")
    payment = (await start(api, amount="1.00", metadata={"order": "77"})).json()
    sent = json.loads(api.fake.calls("POST", "/v1/checkout-sessions")[0].content)
    assert (
        sent["pricing"]["amount"] == "250.00"
    )  # what the buyer's browser said did not decide the price
    row = (await read(api, payment["reference"])).json()["payment"]
    assert row["amount"] == "250.00" and row["metadata"] == {
        "order": "77",
        "priced_by": "server",
        "asked_for": "1.00",
    }


async def test_a_before_start_flow_can_refuse_a_payment(bachs):
    api = bachs
    await install(api)
    await api.studio.post(
        f"{ENV}/flows",
        json=flow(
            "stock",
            ("start", "trigger.manual", {}),
            ("no", "error.raise", {"status": 409, "message": "Out of stock", "code": "sold_out"}),
            edges=[("start", "no")],
        ),
    )
    await api.studio.post(
        f"{ENV}/flows",
        json=flow(
            "closed",
            ("start", "trigger.manual", {}),
            (
                "reply",
                "response.return",
                {"body": {"allow": False, "message": "We are closed today"}},
            ),
            edges=[("start", "reply")],
        ),
    )
    await settings(api, before_start_flow="stock")
    refused = await start(api)
    assert refused.status_code == 409 and "Out of stock" in refused.text
    await settings(api, before_start_flow="closed")
    closed = await start(api)
    assert closed.status_code == 403 and "We are closed today" in closed.text
    assert not api.fake.calls("POST", "/v1/checkout-sessions")
    listed = await api.http.get(
        "/rest/v1/bachs_payments", headers=api.user_headers("development", user_id="u1")
    )
    assert listed.json()["data"] == []  # a refused payment leaves nothing behind


async def test_the_before_start_flow_hears_who_is_paying_and_what_they_asked_for(bachs):
    api = bachs
    await install(api)
    await api.studio.post(
        f"{ENV}/flows",
        json=flow(
            "whoami",
            ("start", "trigger.manual", {}),
            (
                "reply",
                "response.return",
                {
                    "body": {
                        "metadata": {
                            "who": "{{ input.user_id }}",
                            "ccy": "{{ input.currency }}",
                            "studio": "{{ input.studio }}",
                        }
                    }
                },
            ),
            edges=[("start", "reply")],
        ),
    )
    await settings(api, before_start_flow="whoami")
    reference = (await start(api, user="u42")).json()["reference"]
    assert (await read(api, reference, user="u42")).json()["payment"]["metadata"] == {
        "who": "u42",
        "ccy": "NGN",
        "studio": False,
    }


async def test_if_the_before_start_flow_is_deleted_payments_stop_rather_than_skip_the_check(bachs):
    api = bachs
    await install(api)
    await api.studio.post(
        f"{ENV}/flows",
        json=flow(
            "rule",
            ("start", "trigger.manual", {}),
            ("reply", "response.return", {"body": {}}),
            edges=[("start", "reply")],
        ),
    )
    await settings(api, before_start_flow="rule")
    await api.studio.delete(f"{ENV}/flows/rule")
    stopped = await start(api)
    assert stopped.status_code == 500 and "before-start" in stopped.text
    assert not api.fake.calls("POST", "/v1/checkout-sessions")


async def test_disconnecting_keeps_every_payment_and_stops_serving(bachs):
    api = bachs
    await install(api)
    payment = (await start(api)).json()
    chk = payment["checkout_url"].rsplit("/", 1)[1]
    await api.studio.delete(f"{ENV}/integrations/bachs")
    assert not (await api.studio.get(f"{ENV}/integrations/bachs"))["installed"]
    assert (await start(api)).status_code == 404  # the built-in endpoint is gone
    api.fake.pay(chk)
    raw, headers = signed(
        {"id": "evt_after", "type": "collection.succeeded", "data": {"checkout_id": chk}},
        api.fake.secret,
    )
    assert (
        await api.http.post(HOOK, content=raw, headers=headers)
    ).status_code == 404  # and so is the webhook
    rows = (await api.studio.get(f"{ENV}/resources/bachs_payments/records"))["data"]
    assert [r["reference"] for r in rows] == [payment["reference"]]  # the project keeps its data


async def test_the_status_counts_genuine_deliveries_only(bachs):
    api = bachs
    await install(api)
    payment = (await start(api)).json()
    chk = payment["checkout_url"].rsplit("/", 1)[1]
    api.fake.pay(chk)
    assert (await api.studio.get(f"{ENV}/integrations/bachs"))["webhook"]["received"] == 0
    wrong, headers = signed(
        {"id": "evt_bad", "type": "collection.succeeded", "data": {"checkout_id": chk}},
        "whsec_wrong_wrong_wrong_wrong_0000",
    )
    assert (await api.http.post(HOOK, content=wrong, headers=headers)).status_code == 401
    assert (await api.studio.get(f"{ENV}/integrations/bachs"))["webhook"]["received"] == 0
    await deliver(api, "evt_good", "collection.succeeded", chk)
    hook = (await api.studio.get(f"{ENV}/integrations/bachs"))["webhook"]
    assert hook["received"] == 1 and hook["last_received_at"]


# ── tables the project already has, and the first version's leftovers ──────


async def test_reinstalling_reuses_the_projects_tables_and_keeps_every_payment(bachs):
    api = bachs
    await install(api)
    payment = (await start(api)).json()
    await api.studio.delete(f"{ENV}/integrations/bachs")  # disconnect: the tables stay
    again = await install(api)
    assert (
        again["reused_tables"] == ["bachs_payments", "bachs_events"]
        and again["created_tables"] == []
    )
    assert again["status"]["installed"] and all(
        t["state"] == "usable" for t in again["status"]["table_state"]
    )
    assert (await read(api, payment["reference"])).json()["payment"]["reference"] == payment[
        "reference"
    ]


async def test_a_missing_table_is_created_and_the_other_reused(bachs):
    api = bachs
    await install(api)
    await api.studio.delete(f"{ENV}/integrations/bachs")
    await api.studio.delete(f"{ENV}/resources/bachs_events")  # the project removed one of them
    again = await install(api)
    assert again["created_tables"] == ["bachs_events"] and again["reused_tables"] == [
        "bachs_payments"
    ]
    assert again["status"]["installed"]


async def test_a_table_that_cannot_be_used_is_refused_and_says_why(bachs):
    from pawabase_server.core.clients import ServiceError

    api = bachs
    await api.studio.post(
        f"{ENV}/resources",
        json={"name": "bachs_payments", "fields": [{"name": "x", "type": "string"}]},
    )
    status = await api.studio.get(f"{ENV}/integrations/bachs")
    unusable = next(t for t in status["table_state"] if t["name"] == "bachs_payments")
    assert unusable["state"] == "unusable" and "no column reference" in unusable["problems"][0]
    with pytest.raises(ServiceError) as err:
        await install(api)
    assert (
        err.value.status == 409
        and "table bachs_payments already exists" in json.dumps(err.value.body)
        and "no column reference" in json.dumps(err.value.body)
    )

    # Columns are right but clients may write: a payment's status must never be writable from outside.
    await api.studio.delete(f"{ENV}/resources/bachs_payments")
    await install(api)
    await api.studio.delete(f"{ENV}/integrations/bachs")
    mine = await api.studio.get(f"{ENV}/resources/bachs_payments")
    await api.studio.put(
        f"{ENV}/resources/bachs_payments",
        json={
            **{k: mine[k] for k in ("name", "fields")},
            "operations": {
                "list": {"enabled": True, "policy": "public"},
                "update": {"enabled": True, "policy": "public"},
            },
        },
    )
    with pytest.raises(ServiceError) as err:
        await install(api)
    assert "lets clients update rows" in json.dumps(err.value.body)


async def test_the_first_versions_editable_pieces_are_found_and_removed_on_request(bachs):
    from pawabase_server.core.clients import ServiceError

    api = bachs
    for name in ("bachs_start_payment", "bachs_settle", "bachs_receive"):
        await api.studio.post(
            f"{ENV}/flows",
            json=flow(
                name,
                ("start", "trigger.manual", {}),
                ("reply", "response.return", {"body": {}}),
                edges=[("start", "reply")],
            ),
        )
    await api.studio.post(
        f"{ENV}/routes",
        json={
            "method": "POST",
            "path": "/bachs/payments",
            "handler": "bachs_start_payment",
            "policy": "authenticated",
        },
    )
    await api.studio.post(
        f"{ENV}/inbound-hooks",
        json={
            "slug": "bachs",
            "target_type": "flow",
            "target": "bachs_receive",
            "verification": "hmac-sha256-ts",
            "signature_header": "x-bachs-signature-v2",
        },
    )
    await api.studio.put(f"{ENV}/secrets/BACHS_API_KEY", json={"value": KEY})
    found = (await api.studio.get(f"{ENV}/integrations/bachs"))["legacy"]
    assert (
        found["flows"] == ["bachs_start_payment", "bachs_settle", "bachs_receive"]
        and found["routes"] == ["POST /bachs/payments"]
        and found["hooks"] == ["bachs"]
        and found["secrets"] == ["BACHS_API_KEY"]
    )
    with pytest.raises(ServiceError) as err:  # nothing is deleted without asking
        await install(api)
    assert err.value.status == 409 and "first version" in json.dumps(err.value.body)
    assert (await api.studio.get(f"{ENV}/flows"))["data"]
    done = await install(api, replace_legacy=True)
    assert done["removed_legacy"]["flows"] and done["status"]["installed"]
    assert (await api.studio.get(f"{ENV}/flows"))["data"] == [] and (
        await api.studio.get(f"{ENV}/routes")
    )["data"] == []
    assert (await api.studio.get(f"{ENV}/inbound-hooks"))["data"] == []
    assert not any(
        s["name"].startswith("BACHS") for s in (await api.studio.get(f"{ENV}/secrets"))["data"]
    )
    assert (await start(api)).status_code == 201  # the built-in endpoint serves now
    assert (await api.studio.get(f"{ENV}/integrations/bachs"))["legacy"] == {
        "flows": [],
        "routes": [],
        "hooks": [],
        "secrets": [],
    }


async def test_a_flow_that_only_looks_like_the_old_one_is_left_alone(bachs):
    api = bachs
    await api.studio.post(
        f"{ENV}/flows",
        json=flow(
            "my_checkout",
            ("start", "trigger.manual", {}),
            ("reply", "response.return", {"body": {}}),
            edges=[("start", "reply")],
        ),
    )
    await api.studio.post(
        f"{ENV}/routes",
        json={
            "method": "POST",
            "path": "/bachs/payments",
            "handler": "my_checkout",
            "policy": "authenticated",
        },
    )
    assert (await api.studio.get(f"{ENV}/integrations/bachs"))["legacy"][
        "routes"
    ] == []  # not what the old version made
    await install(api)
    assert [f["name"] for f in (await api.studio.get(f"{ENV}/flows"))["data"]] == ["my_checkout"]


# ── idempotency, atomic settlement and hardening ───────────────────────────


async def payment_rows(api):
    return (await api.studio.get(f"{ENV}/resources/bachs_payments/records"))["data"]


async def test_asking_again_with_the_same_key_gives_back_the_same_payment(bachs):
    api = bachs
    await install(api)
    first = await start(api, key="order-77-try-1")
    again = await start(api, key="order-77-try-1")
    assert first.status_code == 201 and again.status_code == 200
    assert again.headers.get("idempotent-replayed") == "true" and again.json()["replayed"] is True
    assert {k: v for k, v in again.json().items() if k != "replayed"} == first.json()
    assert (
        len(await payment_rows(api)) == 1
        and len(api.fake.calls("POST", "/v1/checkout-sessions")) == 1
    )
    body_key = await api.http.post(
        "/rest/v1/bachs/payments",
        json={
            "amount": "5000.00",
            "currency": "NGN",
            "success_url": "https://shop.example.com/thanks",
            "email": "ada@example.com",
            "idempotency_key": "order-77-try-1",
        },
        headers=api.user_headers("development", user_id="u1"),
    )
    assert (
        body_key.json()["reference"] == first.json()["reference"]
    )  # the key may also come in the body


async def test_the_same_key_for_a_different_payment_is_refused(bachs):
    api = bachs
    await install(api)
    await start(api, key="order-77-try-1")
    different = await start(api, key="order-77-try-1", amount="9000.00")
    assert different.status_code == 409 and different.json()["error"] == "idempotency_conflict"
    assert len(await payment_rows(api)) == 1


async def test_one_persons_key_is_not_anothers(bachs):
    api = bachs
    await install(api)
    mine = (await start(api, user="u1", key="same-key-123")).json()
    theirs = (await start(api, user="u2", key="same-key-123")).json()
    assert mine["reference"] != theirs["reference"] and len(await payment_rows(api)) == 2


async def test_a_key_that_is_not_a_key_is_refused(bachs):
    api = bachs
    await install(api)
    assert (await start(api, key="no spaces allowed")).status_code == 422
    assert not await payment_rows(api)


async def test_an_attempt_that_failed_is_finished_as_the_same_payment_not_a_second_one(bachs):
    api = bachs
    await install(api)
    api.fake.fail_checkouts = 3  # Bachs is down for the first request, retries included
    first = await start(api, key="order-5-try-1")
    assert first.status_code == 502
    stuck = await payment_rows(api)
    assert len(stuck) == 1 and stuck[0]["status"] == "failed"
    retry = await start(api, key="order-5-try-1")
    assert retry.status_code in (200, 201) and retry.json()["status"] == "pending"
    rows = await payment_rows(api)
    assert (
        len(rows) == 1
        and rows[0]["reference"] == retry.json()["reference"]
        and rows[0]["status"] == "pending"
    )
    sent = api.fake.calls("POST", "/v1/checkout-sessions")
    assert {r.headers["idempotency-key"] for r in sent} == {
        rows[0]["reference"]
    }  # Bachs is always told it is the same checkout


async def test_two_requests_with_one_key_at_the_same_moment_make_one_payment(bachs):
    api = bachs
    await install(api)
    a, b = await asyncio.gather(start(api, key="double-click-1"), start(api, key="double-click-1"))
    assert a.status_code in (200, 201) and b.status_code in (200, 201), (a.text, b.text)
    assert a.json()["reference"] == b.json()["reference"]
    assert len(await payment_rows(api)) == 1 and len(api.fake.checkouts) == 1


async def test_two_settlements_at_once_mark_it_paid_and_announce_it_once(bachs):
    api = bachs
    await install(api)
    payment = (await start(api)).json()
    chk = payment["checkout_url"].rsplit("/", 1)[1]
    api.fake.pay(chk)
    results = await asyncio.gather(
        deliver(api, "evt_race_1", "collection.succeeded", chk),
        deliver(api, "evt_race_2", "checkout.completed", chk),
        read(api, payment["reference"]),
        api.studio.post(f"{ENV}/integrations/bachs/payments/{payment['reference']}/check"),
    )
    assert results[0].status_code == 200 and results[1].status_code == 200
    assert (await read(api, payment["reference"])).json()["payment"]["status"] == "paid"
    assert len((await api.studio.get(f"{ENV}/events?name=bachs.payment.paid"))["data"]) == 1


async def test_a_live_key_only_sends_buyers_to_https_addresses(bachs):
    api = bachs
    await install(api)
    api.fake.keys.add(LIVE_KEY)
    await api.studio.post(f"{ENV}/integrations/bachs/key", json={"api_key": LIVE_KEY})
    refused = await start(api, success_url="http://shop.example.com/thanks")
    assert refused.status_code == 422 and "https" in refused.text
    assert (await start(api)).status_code == 201
    assert {r.url.host for r in api.fake.requests} <= {
        "sandbox-api.bachs.io",
        "api.bachs.io",
        "checkout.bachs.io",
    }  # the key only ever goes to Bachs


async def test_one_person_cannot_open_unlimited_unpaid_payments(bachs):
    api = bachs
    await install(api)
    await settings(api, max_pending_per_user=2)
    assert [(await start(api)).status_code for _ in range(2)] == [201, 201]
    refused = await start(api)
    assert refused.status_code == 429 and refused.json()["error"] == "too_many_pending"
    assert (await start(api, user="u2")).status_code == 201  # per person
    first = next(r for r in await payment_rows(api) if r["user_id"] == "u1")
    api.fake.checkouts[first["checkout_id"]].update(status="expired")
    await api.studio.post(f"{ENV}/integrations/bachs/payments/{first['reference']}/check")
    assert (
        await start(api)
    ).status_code == 201  # a payment that is no longer pending frees a place
    await settings(api, max_pending_per_user=0)
    assert (await start(api)).status_code == 201  # 0 is no limit


async def test_internal_columns_are_never_shown_to_the_person(bachs):
    api = bachs
    await install(api)
    await start(api, key="order-1-try-1")
    row = (
        await api.http.get(
            "/rest/v1/bachs_payments", headers=api.user_headers("development", user_id="u1")
        )
    ).json()["data"][0]
    assert not {"idempotency_key", "request_hash", "settle_token", "checkout_request"} & set(row)
    one = (await read(api, row["reference"])).json()["payment"]
    assert not {"idempotency_key", "request_hash", "settle_token", "checkout_request"} & set(one)


async def test_a_table_from_before_the_internal_columns_gets_them_and_keeps_its_data(bachs):
    api = bachs
    await install(api)
    kept = (await start(api)).json()
    await api.studio.delete(f"{ENV}/integrations/bachs")
    table = await api.studio.get(f"{ENV}/resources/bachs_payments")
    old = [
        f
        for f in table["fields"]
        if f["name"] not in {"idempotency_key", "request_hash", "settle_token", "checkout_request"}
    ]
    await api.studio.put(
        f"{ENV}/resources/bachs_payments",
        json={"name": "bachs_payments", "fields": old, "operations": table["operations"]},
    )
    again = await install(api)
    assert again["reused_tables"][0] == "bachs_payments"
    names = {f["name"] for f in (await api.studio.get(f"{ENV}/resources/bachs_payments"))["fields"]}
    assert {"idempotency_key", "settle_token"} <= names
    assert (await read(api, kept["reference"])).json()["payment"]["reference"] == kept["reference"]
    assert (
        await start(api, key="after-upgrade-1")
    ).status_code == 201  # and idempotency works on it


async def test_a_check_copes_with_bachs_describing_the_method_as_an_object(bachs):
    api = bachs
    await install(api)
    payment = (await start(api)).json()
    chk = payment["checkout_url"].rsplit("/", 1)[1]
    api.fake.pay(chk)
    api.fake.checkouts[chk]["payment_method"] = {"type": "card", "brand": "visa"}
    api.fake.checkouts[chk]["charge"]["payment_id"] = {"id": "pay_obj"}
    checked = await api.studio.post(
        f"{ENV}/integrations/bachs/payments/{payment['reference']}/check"
    )
    assert checked["status"] == "paid"
    assert (
        checked["payment"]["payment_method"] == "card"
        and checked["payment"]["charge_id"] == "pay_obj"
    )


async def make_old(api):
    """Make the project look like it installed before the internal columns existed."""
    from pawabase_server.db.models import Integration, Resource
    from pawabase_server.environments.state import bump

    resource = await Resource.get(name="bachs_payments")
    resource.fields_ = [
        f
        for f in resource.fields_
        if f["name"] not in ("settle_token", "idempotency_key", "request_hash", "checkout_request")
    ]
    await resource.save()
    row = await Integration.get(key="bachs")
    row.state = {}
    await row.save()
    await bump(resource.environment_id)
    state = await api.platform.state("development")
    store = await state.store("bachs_payments")
    await store.source.execute('DROP TABLE "bachs_payments"')
    from pawabase_server.data import schema

    await schema.apply_safe("development", store.source, store.spec, actor=None, origin="test")


async def test_an_older_install_keeps_working_and_is_not_touched_until_updated(bachs):
    api = bachs
    await install(api)
    await make_old(api)
    payment = (await start(api, key="k-1")).json()  # a key is ignored: the table cannot keep it
    api.fake.pay(payment["checkout_url"].rsplit("/", 1)[1])
    assert (
        await api.studio.post(f"{ENV}/integrations/bachs/payments/{payment['reference']}/check")
    )["status"] == "paid"
    status = await api.studio.get(f"{ENV}/integrations/bachs")
    assert status["release"]["available"] is True and status["release"]["notes"]
    source = await (await api.platform.state("development")).source()
    cols = {r["name"] for r in await source.fetch('PRAGMA table_info("bachs_payments")')}
    assert "settle_token" not in cols  # opening Studio and checking did not alter the table


async def test_the_owner_can_update_and_keeps_every_row(bachs):
    api = bachs
    await install(api)
    await make_old(api)
    resp = await start(api)
    payment = resp.json()
    done = await api.studio.post(f"{ENV}/integrations/bachs/update")
    assert done["updated"] is True and done["available"] is False
    source = await (await api.platform.state("development")).source()
    cols = {r["name"] for r in await source.fetch('PRAGMA table_info("bachs_payments")')}
    assert {"settle_token", "idempotency_key", "request_hash", "checkout_request"} <= cols
    assert (await read(api, payment["reference"])).json()["payment"]["reference"] == payment[
        "reference"
    ]
    assert (await api.studio.post(f"{ENV}/integrations/bachs/update"))["updated"] is False


#: The columns release 1 put in a project's tables. A later release may add columns, never remove or retype these, because the
#: projects that installed release 1 keep their tables until their owners choose to update.
RELEASE_1 = {
    "bachs_payments": {
        "reference": "string",
        "user_id": "string",
        "email": "string",
        "name": "string",
        "description": "string",
        "amount": "string",
        "currency": "string",
        "status": "string",
        "checkout_id": "string",
        "checkout_url": "string",
        "expires_at": "string",
        "charge_id": "string",
        "payment_method": "string",
        "paid_at": "string",
        "failure": "string",
        "metadata": "json",
    },
    "bachs_events": {
        "event_id": "string",
        "type": "string",
        "reference": "string",
        "outcome": "string",
        "payload": "json",
    },
}


def test_a_release_never_removes_or_retypes_what_an_earlier_one_installed():
    from pawabase_server.integrations import bachs

    now = {t["name"]: {f["name"]: f["type"] for f in t["fields"]} for t in bachs.tables()}
    for table, columns in RELEASE_1.items():
        for name, kind in columns.items():
            assert now[table].get(name) == kind, (
                f"{table}.{name} changed: projects on an earlier release would break"
            )
    added = {n for t, cols in now.items() for n in cols if n not in RELEASE_1[t]}
    assert added <= bachs.OPTIONAL_COLUMNS, (
        "a new column must be optional (the code must work without it) until the owner updates"
    )


async def test_studio_finds_the_payment_when_the_buyer_comes_back_with_the_checkout_id(bachs):
    api = bachs
    await install(api)
    page = "https://studio.pawabase.test/envs/development/integrations/bachs"
    made = await api.studio.post(
        f"{ENV}/integrations/bachs/test-payment",
        json={"amount": "100.00", "currency": "NGN", "success_url": page},
    )
    checkout = made["checkout_url"]
    rows = (await api.studio.get(f"{ENV}/resources/bachs_payments/records"))["data"]
    assert rows and rows[0]["checkout_id"], rows
    found = (
        await api.studio.get(
            f"{ENV}/resources/bachs_payments/records",
            params={"filter[checkout_id]": f"eq.{rows[0]['checkout_id']}"},
        )
    )["data"]
    assert [r["reference"] for r in found] == [made["reference"]], (checkout, rows)


async def test_the_studio_test_payment_keeps_the_buyer_details_and_metadata(bachs):
    api = bachs
    await install(api)
    page = "https://studio.pawabase.test/envs/development/integrations/bachs?section=overview"
    made = await api.studio.post(
        f"{ENV}/integrations/bachs/test-payment",
        json={
            "amount": "100.00",
            "currency": "NGN",
            "success_url": page,
            "email": "ada@example.com",
            "name": "Ada",
            "description": "Pro plan",
            "metadata": {"order": "77"},
        },
    )
    row = (
        await api.studio.get(
            f"{ENV}/resources/bachs_payments/records",
            params={"filter[reference]": f"eq.{made['reference']}"},
        )
    )["data"][0]
    assert (row["email"], row["name"], row["description"]) == ("ada@example.com", "Ada", "Pro plan")
    assert row["metadata"] == {"order": "77"}


# ── guests: a payment with no account behind it, only when the project allows it ──


async def guest_start(api, key=None, **extra):
    headers = api.context_headers("development")
    if key:
        headers["Idempotency-Key"] = key
    return await api.http.post(
        "/rest/v1/bachs/payments",
        json={
            "amount": "2500.00",
            "currency": "ngn",
            "success_url": "https://shop.example.com/thanks",
            **extra,
        },
        headers=headers,
    )


async def guest_read(api, reference: str):
    return await api.http.get(
        f"/rest/v1/bachs/payments/{reference}", headers=api.context_headers("development")
    )


async def test_a_guest_cannot_start_a_payment_unless_the_project_allows_it(bachs):
    api = bachs
    await install(api)
    refused = await guest_start(api, email="g@example.com")
    assert refused.status_code == 401 and refused.json()["error"] == "unauthenticated"
    assert (await payment_rows(api)) == []  # nothing was recorded
    await settings(api, allow_guest_payments=True)
    ok = await guest_start(api, email="g@example.com")
    assert ok.status_code == 201 and ok.json()["checkout_url"].startswith(
        "https://checkout.bachs.io/"
    )
    (row,) = await payment_rows(api)
    assert row["user_id"] is None and row["email"] == "g@example.com"
    await settings(api, allow_guest_payments=False)  # turning it off stops new guests...
    assert (await guest_start(api, email="g@example.com")).status_code == 401
    assert (
        await guest_read(api, ok.json()["reference"])
    ).status_code == 200  # ...but a receipt link still works


async def test_a_guest_payment_is_read_by_its_reference_and_belongs_to_nobody_else(bachs):
    api = bachs
    await install(api)
    await settings(api, allow_guest_payments=True)
    mine = (await start(api, user="u1")).json()
    guest = (await guest_start(api, email="g@example.com")).json()
    assert (await guest_read(api, guest["reference"])).json()["payment"]["status"] == "pending"
    assert (
        await read(api, guest["reference"], user="u2")
    ).status_code == 200  # whoever holds the reference
    # a signed-in person's payment stays theirs alone
    assert (await guest_read(api, mine["reference"])).status_code == 404
    assert (await read(api, mine["reference"], user="u2")).status_code == 404
    assert (await guest_read(api, "bp_nothing")).status_code == 404


async def test_a_guest_payment_is_verified_and_marked_paid_like_any_other(bachs):
    api = bachs
    await install(api)
    await settings(api, allow_guest_payments=True)
    guest = (await guest_start(api, email="g@example.com")).json()
    chk = guest["checkout_url"].rsplit("/", 1)[1]
    api.fake.pay(chk)
    assert (await deliver(api, "evt_g1", "collection.succeeded", chk)).status_code == 200
    assert (await guest_read(api, guest["reference"])).json()["payment"]["status"] == "paid"


async def test_guests_are_held_to_the_open_payment_cap_by_email_and_keys_do_not_mix(bachs):
    api = bachs
    await install(api)
    await settings(api, allow_guest_payments=True, max_pending_per_user=1)
    assert (await guest_start(api, email="a@example.com")).status_code == 201
    assert (await guest_start(api, email="a@example.com")).status_code == 429
    assert (
        await guest_start(api, email="b@example.com")
    ).status_code == 201  # someone else is not held back
    await settings(api, max_pending_per_user=20)
    # the same key from two different guests starts two payments; from the same guest it replays
    one = (await guest_start(api, key="order-1", email="c@example.com")).json()
    two = (await guest_start(api, key="order-1", email="d@example.com")).json()
    again = await guest_start(api, key="order-1", email="c@example.com")
    assert one["reference"] != two["reference"]
    assert again.status_code == 200 and again.json()["reference"] == one["reference"]


async def test_the_guest_setting_must_be_true_or_false(bachs):
    from pawabase_server.core.clients import ServiceError

    api = bachs
    await install(api)
    with pytest.raises(ServiceError) as err:
        await api.studio.put(
            f"{ENV}/integrations/bachs/settings", json={"allow_guest_payments": "maybe"}
        )
    assert err.value.status == 422


async def test_guests_have_a_stricter_rate_limit_of_their_own(bachs):
    api = bachs
    await install(api)
    await settings(api, allow_guest_payments=True, guest_starts_per_minute=2)
    codes = [(await guest_start(api, email=f"g{i}@example.com")).status_code for i in range(3)]
    assert codes == [201, 201, 429]
    refused = await guest_start(api, email="g9@example.com")
    assert refused.json()["error"] == "rate_limit_exceeded" and refused.headers["retry-after"]
    # signed-in people keep the normal limit: the guest limit is not theirs
    assert (await start(api, user="u1")).status_code == 201
    from pawabase_server.core.clients import ServiceError

    for wrong in (0, 61):
        try:
            await settings(api, guest_starts_per_minute=wrong)
        except ServiceError as exc:
            assert exc.status == 422 and "guest_starts_per_minute" in str(exc.body)
        else:
            raise AssertionError(f"{wrong!r} should be refused")
