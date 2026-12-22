"""Bachs billing: refunds, subscriptions and payouts, on top of the payments integration.

Bachs is played by a stand-in behind the platform's outbound HTTP client, so the real routes, tables, webhook and settlement all run.
The rule under test throughout: a delivery is only a nudge. Rows change from what Bachs says when asked, and each outcome is announced once.
"""

import hashlib
import hmac
import json
import time

import httpx
import pytest

from .conftest import ServiceError
from .test_integrations_bachs import (  # noqa: F401  (fixtures and helpers)
    ENV,
    HOOK,
    FakeBachs,
    bachs,
    install,
    read,
    start,
)

PRODUCT = "prod_plan1"


class FakeBilling(FakeBachs):
    """FakeBachs plus the billing half of Bachs: products, customers, refunds, subscriptions, the portal, balances and payouts."""

    def __init__(self):
        super().__init__()
        self.refunds: dict[str, dict] = {}
        self.subscriptions: dict[str, dict] = {}
        self.customers: dict[str, dict] = {}
        self.payouts: dict[str, dict] = {}
        self.products = {
            PRODUCT: {
                "id": PRODUCT,
                "name": "Pro",
                "status": "active",
                "price": {"currency": "USD", "price_type": "fixed", "amount": "5.00"},
                "billing_cycle": {"interval": "month", "frequency": 1},
                "trial_period": None,
            },
            "prod_once": {
                "id": "prod_once",
                "name": "Ebook",
                "status": "active",
                "price": {"currency": "USD", "price_type": "fixed", "amount": "9.00"},
                "billing_cycle": None,
            },
        }
        self.refund_answer = 201
        self.payout_answer = 200
        self.endpoints = [
            {"endpoint_id": "whe_1", "url": f"https://api.example.com{HOOK}", "event_types": []}
        ]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        body = json.loads(request.content) if request.content else {}
        if request.headers.get("authorization", "").removeprefix("Bearer ") not in self.keys:
            return httpx.Response(401, json={"detail": "bad key"})
        if path == "/v1/checkout-sessions" and method == "POST" and "product_cart" in body:
            self.requests.append(request)
            chk = f"chk_p{len(self.checkouts) + 1:03d}"
            item = self.products[body["product_cart"][0]["product_id"]]
            self.checkouts[chk] = {
                "checkout_id": chk,
                "status": "open",
                "payment_status": "requires_payment_method",
                "amount": item["price"]["amount"],
                "currency": item["price"]["currency"],
                "reference": body["reference"],
                "charge": None,
                "metadata": body.get("metadata"),
                "request": body,
            }
            return httpx.Response(
                201,
                json={
                    "checkout_id": chk,
                    "checkout_url": f"https://checkout.bachs.io/c/{chk}",
                    "status": "open",
                    "expires_at": "2099-01-01T00:00:00Z",
                },
            )
        self.requests.append(request)
        if path.startswith("/v1/products/") and method == "GET":
            found = self.products.get(path.rsplit("/", 1)[1])
            return (
                httpx.Response(200, json=found)
                if found
                else httpx.Response(404, json={"detail": "no"})
            )
        if path == "/v1/products" and method == "GET":
            return httpx.Response(200, json={"items": list(self.products.values())})
        if path == "/v1/products" and method == "POST":
            made = {"id": f"prod_n{len(self.products)}", "status": "active", **body}
            self.products[made["id"]] = made
            return httpx.Response(201, json=made)
        if path.endswith("/archive") and method == "POST":
            return httpx.Response(200, json={})
        if path == "/v1/customers" and method == "POST":
            cid = f"cust_{len(self.customers) + 1}"
            self.customers[cid] = {"customer_id": cid, **body}
            return httpx.Response(201, json=self.customers[cid])
        if path.endswith("/portal-sessions") and method == "POST":
            return httpx.Response(200, json={"id": "psn_1", "url": "https://portal.bachs.io/s/abc"})
        if path == "/v1/refunds" and method == "POST":
            if self.refund_answer != 201:
                return httpx.Response(self.refund_answer, json={"detail": "not refundable"})
            rid = f"rfnd_{len(self.refunds) + 1}"
            self.refunds[rid] = {
                "refund_id": rid,
                "charge_id": body["charge_id"],
                "status": "processing",
                "requested_amount": body.get("amount"),
                "refunded_amount": None,
            }
            return httpx.Response(201, json=self.refunds[rid])
        if path.startswith("/v1/refunds/") and method == "GET":
            found = self.refunds.get(path.rsplit("/", 1)[1])
            return httpx.Response(200, json=found) if found else httpx.Response(404, json={})
        if path.startswith("/v1/subscriptions/"):
            sid = path.rsplit("/", 1)[1]
            sub = self.subscriptions.get(sid)
            if sub is None:
                return httpx.Response(404, json={"detail": "no such subscription"})
            if method == "DELETE":
                if body.get("cancel_at_period_end"):
                    sub["cancel_at_period_end"] = True
                else:
                    sub.update(status="canceled", canceled_at="2099-02-01T00:00:00Z")
            return httpx.Response(200, json=sub)
        if path == "/v1/balances" and method == "GET":
            return httpx.Response(
                200,
                json={
                    "account_id": "acct_1",
                    "balances": [
                        {
                            "currency": "NGN",
                            "available_balance": "120000.00",
                            "pending_balance": "5000.00",
                        }
                    ],
                    "total_balance_usd": "80.00",
                },
            )
        if path == "/v1/payouts/destinations" and method == "GET":
            return httpx.Response(
                200,
                json={
                    "destinations": [
                        {
                            "id": "dest_1",
                            "name": "Main",
                            "type": "bank_account",
                            "currency": "NGN",
                            "status": "approved",
                            "is_usable": True,
                            "is_default": True,
                            "account_number": "0123456789",
                            "bank_name": "Bank",
                        }
                    ],
                    "total": 1,
                },
            )
        if path == "/v1/payouts" and method == "POST":
            if self.payout_answer != 200:
                return httpx.Response(self.payout_answer, json={"detail": "balance too low"})
            pid = f"po_{len(self.payouts) + 1}"
            self.payouts[pid] = {
                "id": pid,
                "status": "processing",
                "amount": body["amount"],
                "currency": "NGN",
                "fee": "50.00",
                "total_debited": str(float(body["amount"]) + 50),
                "destination": body["destination"],
                "reference": body["reference"],
            }
            return httpx.Response(200, json=self.payouts[pid])
        if path.startswith("/v1/payouts/") and method == "GET":
            found = self.payouts.get(path.rsplit("/", 1)[1])
            return httpx.Response(200, json=found) if found else httpx.Response(404, json={})
        if path == "/v1/webhooks/endpoints" and method == "GET":
            return httpx.Response(200, json={"items": self.endpoints})
        if path.startswith("/v1/webhooks/endpoints/") and method == "PATCH":
            self.endpoints[0]["event_types"] = body["event_types"]
            return httpx.Response(200, json=self.endpoints[0])
        self.requests.pop()
        return super().__call__(request)

    def pay_subscription(self, chk: str, sid: str) -> None:
        """A buyer completes a subscription checkout: Bachs makes the subscription for its (pre-existing, unmarked) customer for that email."""
        self.subscribe(sid, user=None)
        self.pay(chk)
        self.checkouts[chk]["charge"] = {
            "payment_id": f"pay_{chk}",
            "status": "succeeded",
            "subscription_id": sid,
        }

    def subscribe(
        self, sid: str, *, user: str | None, env: str = "development", status: str = "active"
    ) -> dict:
        """What Bachs holds once a buyer has completed a subscription checkout."""
        self.subscriptions[sid] = {
            "id": sid,
            "customer": {
                "customer_id": "cust_1",
                "email": "ada@example.com",
                "metadata": {"user_id": user, "pawabase_project": "1" if env == "development" else "other"} if user else {},
            },
            "product": {"id": PRODUCT},
            "status": status,
            "currency": "USD",
            "amount": "5.00",
            "billing_cycle": {"interval": "month", "frequency": 1},
            "current_period_end": "2099-02-01T00:00:00Z",
            "next_billed_at": "2099-02-01T00:00:00Z",
            "trial_end": None,
            "cancel_at_period_end": False,
            "canceled_at": None,
        }
        return self.subscriptions[sid]


@pytest.fixture
async def billing(api):
    fake = FakeBilling()
    api.platform.settings.outbound_allow_hosts = "sandbox-api.bachs.io,api.bachs.io,api.example.com"
    api.platform.outbound = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    api.fake = fake
    return api


async def deliver(api, event: dict, *, secret: str | None = None):
    raw = json.dumps(event).encode()
    stamp = int(time.time())
    digest = hmac.new(
        (secret or api.fake.secret).encode(), f"{stamp}.".encode() + raw, hashlib.sha256
    ).hexdigest()
    response = await api.http.post(
        HOOK,
        content=raw,
        headers={
            "content-type": "application/json",
            "x-bachs-signature-v2": f"t={stamp},v1={digest}",
        },
    )
    await api.drain()
    return response


async def refused(call, status: int):
    """The platform API refused a call with this status; the body says why."""
    with pytest.raises(ServiceError) as err:
        await call
    assert err.value.status == status, err.value.body
    return err.value.body


async def heard(api, name: str) -> list:
    await api.drain()
    return (await api.studio.get(f"{ENV}/events?name={name}"))["data"]


async def paid_payment(api, user="u1", amount="5000.00"):
    """A payment that is started, paid at Bachs and settled by its webhook."""
    made = (await start(api, user=user, amount=amount)).json()
    chk = [k for k, v in api.fake.checkouts.items() if v["reference"] == made["reference"]][0]
    api.fake.pay(chk)
    await deliver(
        api, {"id": f"evt_{chk}", "type": "checkout.completed", "data": {"checkout_id": chk}}
    )
    assert (await read(api, made["reference"], user)).json()["payment"]["status"] == "paid"
    return made["reference"], chk


async def turn_on(api):
    await install(api)
    return await api.studio.post(f"{ENV}/integrations/bachs/billing")


def user_headers(api, user="u1"):
    return api.user_headers("development", user_id=user)


# ── turning billing on ────────────────────────────────────────────────────


async def test_billing_is_off_until_the_owner_turns_it_on(billing):
    api = billing
    await install(api)
    status = await api.studio.get(f"{ENV}/integrations/bachs")
    assert status["billing"]["enabled"] is False
    names = {r["name"] for r in (await api.studio.get(f"{ENV}/resources"))["data"]}
    assert "bachs_subscriptions" not in names and "bachs_payouts" not in names
    response = await api.http.post(
        "/rest/v1/bachs/subscriptions",
        json={"product_id": PRODUCT, "success_url": "https://shop.example.com/x"},
        headers=user_headers(api),
    )
    assert response.status_code == 404  # the route is not even served


async def test_turning_billing_on_adds_tables_routes_and_webhook_events(billing):
    api = billing
    done = await turn_on(api)
    assert sorted(done["created_tables"]) == ["bachs_payouts", "bachs_subscriptions"]
    assert done["webhook"]["status"] == "connected"
    assert set(api.fake.endpoints[0]["event_types"]) >= {
        "refund.paid",
        "customer.subscription.created",
        "invoice.paid",
        "payout.paid",
        "checkout.completed",
    }
    status = await api.studio.get(f"{ENV}/integrations/bachs")
    assert status["billing"]["enabled"] is True
    assert "POST /bachs/subscriptions" in status["billing"]["routes"]
    # Nothing editable appears, and turning it on again changes nothing.
    assert (await api.studio.get(f"{ENV}/flows"))["data"] == []
    again = await api.studio.post(f"{ENV}/integrations/bachs/billing")
    assert again["created_tables"] == []


# ── refunds ───────────────────────────────────────────────────────────────


async def test_a_paid_payment_is_refunded_once_and_finished_by_bachs(billing):
    api = billing
    await turn_on(api)
    ref, _ = await paid_payment(api)
    done = await api.studio.post(
        f"{ENV}/integrations/bachs/payments/{ref}/refund", json={"reason": "Customer asked"}
    )
    assert done["refund"]["status"] == "processing"
    sent = json.loads(api.fake.calls("POST", "/v1/refunds")[0].content)
    assert (
        sent["charge_id"].startswith("pay_chk_")
        and sent["reason"] == "Customer asked"
        and "amount" not in sent
    )
    assert len(await heard(api, "bachs.refund.created")) == 1
    # A payment takes one refund, so a second try (or a double click) is refused and Bachs is asked once.
    again = await refused(
        api.studio.post(f"{ENV}/integrations/bachs/payments/{ref}/refund", json={}), 409
    )
    assert "already" in json.dumps(again)
    assert len(api.fake.calls("POST", "/v1/refunds")) == 1
    # Bachs finishes it: the delivery names it, Pawabase asks Bachs, and it is announced once however often it is delivered.
    rid = next(iter(api.fake.refunds))
    api.fake.refunds[rid].update(status="success", refunded_amount="5000.00")
    event = {"id": "evt_r1", "type": "refund.paid", "data": {"refund_id": rid}}
    await deliver(api, event)
    await deliver(api, event)
    await deliver(api, {**event, "id": "evt_r1b"})
    mine = (await read(api, ref)).json()["payment"]
    assert (mine["refund_status"], mine["refunded_amount"]) == ("refunded", "5000.00")
    assert mine["status"] == "paid"  # a paid payment stays paid; the refund is its own fact
    assert len(await heard(api, "bachs.refund.paid")) == 1


async def test_a_partial_refund_is_partial_and_the_amount_is_checked(billing):
    api = billing
    await turn_on(api)
    ref, _ = await paid_payment(api)
    for bad in ("0", "5000.01", "abc"):
        await refused(
            api.studio.post(
                f"{ENV}/integrations/bachs/payments/{ref}/refund", json={"amount": bad}
            ),
            422,
        )
    assert api.fake.calls("POST", "/v1/refunds") == []
    await api.studio.post(
        f"{ENV}/integrations/bachs/payments/{ref}/refund", json={"amount": "1000.00"}
    )
    rid = next(iter(api.fake.refunds))
    api.fake.refunds[rid].update(status="success", refunded_amount="1000.00")
    await deliver(api, {"id": "evt_p1", "type": "refund.paid", "data": {"refund_id": rid}})
    assert (await read(api, ref)).json()["payment"]["refund_status"] == "partially_refunded"


async def test_only_a_paid_payment_can_be_refunded(billing):
    api = billing
    await turn_on(api)
    pending = (await start(api)).json()["reference"]
    await refused(
        api.studio.post(f"{ENV}/integrations/bachs/payments/{pending}/refund", json={}), 409
    )
    assert api.fake.calls("POST", "/v1/refunds") == []
    await refused(
        api.studio.post(f"{ENV}/integrations/bachs/payments/bp_nope/refund", json={}), 404
    )


async def test_a_refund_bachs_refuses_leaves_the_payment_refundable(billing):
    api = billing
    await turn_on(api)
    ref, _ = await paid_payment(api)
    api.fake.refund_answer = 422
    await refused(api.studio.post(f"{ENV}/integrations/bachs/payments/{ref}/refund", json={}), 422)
    assert (await read(api, ref)).json()["payment"]["refund_status"] in (None, "")
    api.fake.refund_answer = 201
    await api.studio.post(f"{ENV}/integrations/bachs/payments/{ref}/refund", json={})
    rid = next(iter(api.fake.refunds))
    # And one that fails later frees the payment for another try.
    api.fake.refunds[rid].update(status="failed")
    await deliver(api, {"id": "evt_f1", "type": "refund.failed", "data": {"refund_id": rid}})
    assert (await read(api, ref)).json()["payment"]["refund_status"] == "failed"
    assert len(await heard(api, "bachs.refund.failed")) == 1
    await api.studio.post(f"{ENV}/integrations/bachs/payments/{ref}/refund", json={})
    assert len(api.fake.calls("POST", "/v1/refunds")) == 3


async def test_a_buyer_cannot_refund_themselves(billing):
    api = billing
    await turn_on(api)
    ref, _ = await paid_payment(api)
    response = await api.http.post(
        f"/rest/v1/bachs/payments/{ref}/refund", json={}, headers=user_headers(api)
    )
    assert response.status_code in (404, 405)
    assert api.fake.calls("POST", "/v1/refunds") == []


# ── subscriptions ─────────────────────────────────────────────────────────


async def subscribe(api, user="u1", **extra):
    return await api.http.post(
        "/rest/v1/bachs/subscriptions",
        json={
            "product_id": PRODUCT,
            "success_url": "https://shop.example.com/thanks",
            "email": "ada@example.com",
            **extra,
        },
        headers={
            **user_headers(api, user),
            "Idempotency-Key": f"k-{user}-{len(api.fake.requests)}",
        },
    )


async def test_a_subscription_checkout_uses_bachs_price_and_the_buyers_customer(billing):
    api = billing
    await turn_on(api)
    response = await subscribe(
        api, amount="0.01", currency="NGN"
    )  # what the buyer claims is ignored
    assert response.status_code == 201, response.text
    assert response.json()["checkout_url"].startswith("https://checkout.bachs.io/c/chk_p")
    chk = next(iter(api.fake.checkouts.values()))
    assert chk["amount"] == "5.00" and chk["currency"] == "USD"
    assert chk["request"]["product_cart"] == [{"product_id": PRODUCT, "quantity": 1}]
    assert "pricing" not in chk["request"]
    customer = api.fake.customers[chk["request"]["customer"]["customer_id"]]
    assert customer["metadata"] == {"user_id": "u1", "pawabase_project": "1"}
    assert (await read(api, response.json()["reference"])).json()["payment"]["amount"] == "5.00"


async def test_a_paid_subscription_checkout_gives_the_subscription_to_whoever_started_it(billing):
    api = billing
    await turn_on(api)
    made = (await subscribe(api, "u1")).json()
    chk = [k for k, v in api.fake.checkouts.items() if v["reference"] == made["reference"]][0]
    # Bachs keeps one customer per email, so the customer it reports back carries nothing about who this is.
    api.fake.pay_subscription(chk, "sub_9")
    # Its subscription events can arrive before the checkout's: they are not enough to claim it, so they change nothing.
    first = {
        "id": "evt_early",
        "type": "customer.subscription.created",
        "data": {"subscription_id": "sub_9"},
    }
    await deliver(api, first)
    assert (await api.http.get("/rest/v1/bachs_subscriptions", headers=user_headers(api))).json()[
        "data"
    ] == []
    await deliver(api, {"id": "evt_c", "type": "checkout.completed", "data": {"checkout_id": chk}})
    rows = (await api.http.get("/rest/v1/bachs_subscriptions", headers=user_headers(api))).json()[
        "data"
    ]
    assert [(r["subscription_id"], r["user_id"], r["status"]) for r in rows] == [
        ("sub_9", "u1", "active")
    ]
    assert (await read(api, made["reference"])).json()["payment"]["status"] == "paid"
    assert len(await heard(api, "bachs.subscription.created")) == 1
    assert (
        await api.http.get("/rest/v1/bachs_subscriptions", headers=user_headers(api, "u2"))
    ).json()["data"] == []
    # And it is followed from then on.
    api.fake.subscriptions["sub_9"]["status"] = "past_due"
    await deliver(
        api,
        {
            "id": "evt_u",
            "type": "customer.subscription.updated",
            "data": {"subscription_id": "sub_9"},
        },
    )
    assert len(await heard(api, "bachs.subscription.updated")) == 1


async def test_a_one_time_or_missing_product_is_refused_and_a_guest_cannot_subscribe(billing):
    api = billing
    await turn_on(api)
    once = await api.http.post(
        "/rest/v1/bachs/subscriptions",
        json={
            "product_id": "prod_once",
            "success_url": "https://shop.example.com/x",
            "email": "a@example.com",
        },
        headers=user_headers(api),
    )
    assert once.status_code == 422
    nope = await api.http.post(
        "/rest/v1/bachs/subscriptions",
        json={
            "product_id": "prod_nope",
            "success_url": "https://shop.example.com/x",
            "email": "a@example.com",
        },
        headers=user_headers(api),
    )
    assert nope.status_code == 404
    guest = await api.http.post(
        "/rest/v1/bachs/subscriptions",
        json={"product_id": PRODUCT, "success_url": "https://shop.example.com/x"},
    )
    assert guest.status_code == 401
    assert api.fake.checkouts == {}


async def test_bachs_reporting_a_subscription_gives_it_to_the_right_person_once(billing):
    api = billing
    await turn_on(api)
    api.fake.subscribe("sub_1", user="u1")
    created = {
        "id": "evt_s1",
        "type": "customer.subscription.created",
        "data": {"subscription_id": "sub_1", "product_id": PRODUCT},
    }
    await deliver(api, created)
    await deliver(api, created)  # a retried delivery
    rows = (await api.http.get("/rest/v1/bachs_subscriptions", headers=user_headers(api))).json()[
        "data"
    ]
    assert [(r["subscription_id"], r["status"], r["user_id"], r["product_id"]) for r in rows] == [
        ("sub_1", "active", "u1", PRODUCT)
    ]
    assert len(await heard(api, "bachs.subscription.created")) == 1
    # Other people see nothing of it.
    assert (
        await api.http.get("/rest/v1/bachs_subscriptions", headers=user_headers(api, "u2"))
    ).json()["data"] == []
    # A change at Bachs (a failed renewal) is read back and announced; a delivery that changes nothing announces nothing.
    api.fake.subscriptions["sub_1"]["status"] = "past_due"
    await deliver(
        api,
        {
            "id": "evt_s2",
            "type": "customer.subscription.updated",
            "data": {"subscription_id": "sub_1"},
        },
    )
    await deliver(
        api,
        {
            "id": "evt_s3",
            "type": "customer.subscription.updated",
            "data": {"subscription_id": "sub_1"},
        },
    )
    assert len(await heard(api, "bachs.subscription.updated")) == 1
    api.fake.subscriptions["sub_1"].update(status="canceled", canceled_at="2099-03-01T00:00:00Z")
    await deliver(
        api,
        {
            "id": "evt_s4",
            "type": "customer.subscription.deleted",
            "data": {"subscription_id": "sub_1"},
        },
    )
    assert len(await heard(api, "bachs.subscription.canceled")) == 1
    rows = (await api.http.get("/rest/v1/bachs_subscriptions", headers=user_headers(api))).json()[
        "data"
    ]
    assert rows[0]["status"] == "canceled"


async def test_a_subscription_this_environment_did_not_make_is_ignored(billing):
    api = billing
    await turn_on(api)
    api.fake.subscribe("sub_other", user="u1", env="some-other-project")
    api.fake.subscribe("sub_bare", user=None)
    for sid in ("sub_other", "sub_bare"):
        await deliver(
            api,
            {
                "id": f"evt_{sid}",
                "type": "customer.subscription.created",
                "data": {"subscription_id": sid},
            },
        )
    assert (await api.http.get("/rest/v1/bachs_subscriptions", headers=user_headers(api))).json()[
        "data"
    ] == []
    assert await heard(api, "bachs.subscription.created") == []


async def test_a_forged_delivery_cannot_invent_a_subscription(billing):
    api = billing
    await turn_on(api)
    api.fake.subscribe("sub_1", user="u1")
    response = await deliver(
        api,
        {
            "id": "evt_x",
            "type": "customer.subscription.created",
            "data": {"subscription_id": "sub_1"},
        },
        secret="whsec_forged",
    )
    assert response.status_code == 401
    assert (await api.http.get("/rest/v1/bachs_subscriptions", headers=user_headers(api))).json()[
        "data"
    ] == []


async def test_a_person_cancels_their_own_subscription_at_the_end_of_the_period(billing):
    api = billing
    await turn_on(api)
    api.fake.subscribe("sub_1", user="u1")
    await deliver(
        api,
        {
            "id": "evt_s1",
            "type": "customer.subscription.created",
            "data": {"subscription_id": "sub_1"},
        },
    )
    stranger = await api.http.post(
        "/rest/v1/bachs/subscriptions/sub_1/cancel", json={}, headers=user_headers(api, "u2")
    )
    assert stranger.status_code == 404
    assert api.fake.calls("DELETE", "/v1/subscriptions/sub_1") == []
    mine = await api.http.post(
        "/rest/v1/bachs/subscriptions/sub_1/cancel",
        json={"reason": "too dear"},
        headers=user_headers(api),
    )
    assert mine.status_code == 200, mine.text
    assert (
        json.loads(api.fake.calls("DELETE", "/v1/subscriptions/sub_1")[0].content)[
            "cancel_at_period_end"
        ]
        is True
    )
    assert mine.json()["subscription"]["cancel_at_period_end"] is True
    assert (
        mine.json()["subscription"]["status"] == "active"
    )  # it runs to the end of what was paid for


async def test_the_billing_portal_is_the_callers_own(billing):
    api = billing
    await turn_on(api)
    nothing = await api.http.post("/rest/v1/bachs/portal", json={}, headers=user_headers(api))
    assert nothing.status_code == 404
    api.fake.subscribe("sub_1", user="u1")
    await deliver(
        api,
        {
            "id": "evt_s1",
            "type": "customer.subscription.created",
            "data": {"subscription_id": "sub_1"},
        },
    )
    opened = await api.http.post("/rest/v1/bachs/portal", json={}, headers=user_headers(api))
    assert opened.json() == {"url": "https://portal.bachs.io/s/abc"}
    assert (
        await api.http.post("/rest/v1/bachs/portal", json={}, headers=user_headers(api, "u2"))
    ).status_code == 404


async def test_invoices_are_announced_with_the_person_they_belong_to(billing):
    api = billing
    await turn_on(api)
    api.fake.subscribe("sub_1", user="u1")
    await deliver(
        api,
        {
            "id": "evt_s1",
            "type": "customer.subscription.created",
            "data": {"subscription_id": "sub_1"},
        },
    )
    inv = {
        "invoice_id": "inv_1",
        "subscription": {"subscription_id": "sub_1"},
        "total": "5.00",
        "amount_paid": "5.00",
        "currency": "USD",
    }
    await deliver(api, {"id": "evt_i1", "type": "invoice.paid", "data": inv})
    await deliver(api, {"id": "evt_i1", "type": "invoice.paid", "data": inv})
    api.fake.subscriptions["sub_1"]["status"] = "past_due"
    await deliver(
        api, {"id": "evt_i2", "type": "invoice.payment_failed", "data": {**inv, "attempt_count": 1}}
    )
    paid, failed = await heard(api, "bachs.invoice.paid"), await heard(api, "bachs.invoice.failed")
    assert len(paid) == 1 and paid[0]["payload"]["user_id"] == "u1"
    assert len(failed) == 1 and failed[0]["payload"]["attempt_count"] == 1


# ── products ──────────────────────────────────────────────────────────────


async def test_products_are_listed_created_and_archived(billing):
    api = billing
    await turn_on(api)
    listed = await api.studio.get(f"{ENV}/integrations/bachs/products")
    assert {p["id"] for p in listed["data"]} == {PRODUCT, "prod_once"}
    made = await api.studio.post(
        f"{ENV}/integrations/bachs/products",
        json={
            "name": "Team",
            "amount": "20.00",
            "currency": "usd",
            "interval": "month",
            "trial_days": 14,
        },
    )
    sent = json.loads(api.fake.calls("POST", "/v1/products")[0].content)
    assert sent["billing_cycle"] == {"interval": "month", "frequency": 1} and sent[
        "trial_period"
    ] == {"interval": "day", "frequency": 14}
    assert sent["price"] == {"currency": "USD", "price_type": "fixed", "amount": "20.00"}
    assert made["id"].startswith("prod_")
    archived = await api.studio.post(f"{ENV}/integrations/bachs/products/{PRODUCT}/archive")
    assert archived["status"] == "archived"


# ── payouts ───────────────────────────────────────────────────────────────


async def test_payouts_are_off_until_the_project_turns_them_on_and_are_capped(billing):
    api = billing
    await turn_on(api)
    body = {"destination": "dest_1", "amount": "50000.00"}
    await refused(api.studio.post(f"{ENV}/integrations/bachs/payouts", json=body), 403)
    assert api.fake.calls("POST", "/v1/payouts") == []
    await api.studio.put(
        f"{ENV}/integrations/bachs/settings",
        json={"allow_payouts": True, "max_payout_amount": "100000.00"},
    )
    await refused(
        api.studio.post(f"{ENV}/integrations/bachs/payouts", json={**body, "amount": "100000.01"}),
        422,
    )
    assert api.fake.calls("POST", "/v1/payouts") == []
    sent = await api.studio.post(
        f"{ENV}/integrations/bachs/payouts", json={**body, "narration": "December"}
    )
    assert sent["payout"]["status"] == "processing" and sent["payout"]["total_debited"] == "50050.0"
    call = api.fake.calls("POST", "/v1/payouts")[0]
    assert (
        json.loads(call.content)["destination"] == "dest_1"
        and call.headers["idempotency-key"] == json.loads(call.content)["reference"]
    )
    listed = await api.studio.get(f"{ENV}/integrations/bachs/payouts")
    assert [p["payout_id"] for p in listed["data"]] == ["po_1"]


async def test_a_payout_is_announced_once_when_bachs_finishes_it(billing):
    api = billing
    await turn_on(api)
    await api.studio.put(f"{ENV}/integrations/bachs/settings", json={"allow_payouts": True})
    await api.studio.post(
        f"{ENV}/integrations/bachs/payouts", json={"destination": "dest_1", "amount": "1000.00"}
    )
    api.fake.payouts["po_1"]["status"] = "completed"
    api.fake.payouts["po_1"]["completed_at"] = "2099-01-02T00:00:00Z"
    event = {"id": "evt_o1", "type": "payout.paid", "data": {"payout_id": "po_1"}}
    await deliver(api, event)
    await deliver(api, {**event, "id": "evt_o1b"})
    assert len(await heard(api, "bachs.payout.paid")) == 1
    assert (await api.studio.get(f"{ENV}/integrations/bachs/payouts"))["data"][0][
        "status"
    ] == "completed"
    # A payout this project did not send is not its business.
    api.fake.payouts["po_9"] = {
        "id": "po_9",
        "status": "completed",
        "amount": "1.00",
        "currency": "NGN",
    }
    await deliver(api, {"id": "evt_o9", "type": "payout.paid", "data": {"payout_id": "po_9"}})
    assert len(await heard(api, "bachs.payout.paid")) == 1


async def test_a_payout_bachs_refuses_leaves_no_record(billing):
    api = billing
    await turn_on(api)
    await api.studio.put(f"{ENV}/integrations/bachs/settings", json={"allow_payouts": True})
    api.fake.payout_answer = 422
    await refused(
        api.studio.post(
            f"{ENV}/integrations/bachs/payouts", json={"destination": "dest_1", "amount": "1000.00"}
        ),
        422,
    )
    assert (await api.studio.get(f"{ENV}/integrations/bachs/payouts"))["data"] == []


async def test_balances_and_destinations_show_what_is_needed_and_no_more(billing):
    api = billing
    await turn_on(api)
    balances = await api.studio.get(f"{ENV}/integrations/bachs/balances")
    assert balances["balances"] == [
        {"currency": "NGN", "available": "120000.00", "pending": "5000.00"}
    ]
    dests = (await api.studio.get(f"{ENV}/integrations/bachs/payout-destinations"))["data"]
    assert dests[0]["account"] == "••••6789" and "account_number" not in dests[0]
