"""Bachs billing: refunds, subscriptions and payouts. Pawabase's own code, like :mod:`.payments`; see :mod:`.bachs`.

The rule is the one payments follow: a delivery from Bachs is only a nudge. Whatever it names is read back from Bachs with the API key, and
the project's rows are written from that answer, never from the delivery. Each outcome is announced once, to the project's flows, by whoever
moved the row.

* **Refunds** start from the owner (Studio or the management API), never from the buyer. One refund a payment; Bachs finishes it
  asynchronously (``refund.paid`` / ``refund.failed``).
* **Subscriptions** are made by a buyer completing a checkout for a recurring product (Bachs has no create-subscription call). The buyer is
  recognised afterwards by the Bachs customer Pawabase made for them, which carries their user id.
* **Payouts** move the owner's money out of the Bachs balance. Off until the project turns ``allow_payouts`` on, capped by
  ``max_payout_amount`` when set, and recorded in ``bachs_payouts``.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from sillo.helpers.strings import random_token

from pawabase_server.integrations import bachs
from pawabase_server.integrations.payments import (
    _decimal,
    _find,
    _has,
    _text,
    ask_bachs,
    credentials,
    public,
    refuse,
)

if TYPE_CHECKING:
    from pawabase_server.db.models import Integration
    from pawabase_server.flows.api_runtime import ApiRuntime


def enabled(rt: ApiRuntime) -> bool:
    """Whether billing's tables exist in this environment."""
    return all(name in rt.state.resources for name in bachs.BILLING_TABLES)


def _need_billing(rt: ApiRuntime) -> None:
    if not enabled(rt):
        raise refuse(
            "Billing is not turned on for Bachs here. Turn it on first.", 409, "billing_off"
        )


async def _api(
    rt: ApiRuntime,
    row: Integration,
    method: str,
    path: str,
    *,
    body: Any = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
    retries: int = 2,
) -> tuple[int, Any]:
    """One call to Bachs: its status and body. No answer at all is a 502 to report."""
    creds = credentials(rt.platform, rt.state.env_name, row)
    reply = await ask_bachs(
        rt, creds, method, path, body=body, headers=headers, timeout=timeout, retries=retries
    )
    status = int(reply.get("status") or 0)
    if status == 0:
        raise refuse("Bachs could not be reached.", 502, "bachs_unavailable")
    return status, reply.get("body")


def _said(answer: Any) -> str:
    """What Bachs said was wrong, in its own words."""
    if isinstance(answer, dict):
        return str(answer.get("detail") or answer.get("message") or answer.get("error_code") or "")
    return ""


def _fail(status: int, answer: Any, what: str) -> Any:
    """A refusal from Bachs as the caller's error. A bad key or a refused scope is ours to explain; the rest is the request's."""
    said = _said(answer)
    code = 502 if status >= 500 or status in (401, 403) else 409 if status == 409 else 422
    return refuse(
        f"Bachs refused {what} ({status}){': ' + said if said else ''}",
        code,
        "bachs_refused",
    )


# ── products (the catalogue subscriptions are sold from) ───────────────────


async def products(rt: ApiRuntime, row: Integration) -> list[dict[str, Any]]:
    status, answer = await _api(rt, row, "GET", "/v1/products")
    if status != 200 or not isinstance(answer, (dict, list)):
        raise _fail(status, answer, "the product list")
    items = answer.get("items") if isinstance(answer, dict) else answer
    return [_product_view(p) for p in (items or []) if isinstance(p, dict)]


def _product_view(p: dict[str, Any]) -> dict[str, Any]:
    price = p.get("price") if isinstance(p.get("price"), dict) else {}
    cycle = p.get("billing_cycle") if isinstance(p.get("billing_cycle"), dict) else None
    trial = p.get("trial_period") if isinstance(p.get("trial_period"), dict) else None
    return {
        "id": p.get("id"),
        "name": p.get("name"),
        "description": p.get("description"),
        "status": p.get("status"),
        "amount": price.get("amount"),
        "currency": price.get("currency"),
        "price_type": price.get("price_type"),
        "interval": cycle.get("interval") if cycle else None,
        "frequency": cycle.get("frequency") if cycle else None,
        "trial": trial,
        "recurring": bool(cycle),
    }


async def create_product(rt: ApiRuntime, row: Integration, body: dict[str, Any]) -> dict[str, Any]:
    name = str(body.get("name") or "").strip()
    amount = str(body.get("amount") if body.get("amount") is not None else "")
    currency = str(body.get("currency") or "").strip().upper()
    if not name or len(name) > 200:
        raise refuse("name is required (up to 200 characters)")
    if not bachs.AMOUNT.match(amount) or not (_decimal(amount) or 0) > 0:
        raise refuse('amount is required: a decimal string above zero, such as "5.00"')
    if len(currency) != 3 or not currency.isalpha():
        raise refuse("currency is required: three letters, such as USD")
    request: dict[str, Any] = {
        "name": name,
        "price": {"currency": currency, "price_type": "fixed", "amount": amount},
    }
    if body.get("description"):
        request["description"] = str(body["description"])[:1000]
    interval = body.get("interval")
    if interval:
        frequency = body.get("frequency", 1)
        if interval not in ("day", "week", "month", "year") or (
            isinstance(frequency, bool) or not isinstance(frequency, int) or frequency < 1
        ):
            raise refuse("interval is day, week, month or year; frequency is a whole number from 1")
        request["billing_cycle"] = {"interval": interval, "frequency": frequency}
        trial = body.get("trial_days")
        if trial not in (None, 0):
            if isinstance(trial, bool) or not isinstance(trial, int) or not 1 <= trial <= 365:
                raise refuse("trial_days is a whole number from 1 to 365")
            request["trial_period"] = {"interval": "day", "frequency": trial}
    status, answer = await _api(rt, row, "POST", "/v1/products", body=request)
    if status not in (200, 201) or not isinstance(answer, dict):
        raise _fail(status, answer, "the product")
    return _product_view(answer)


async def archive_product(rt: ApiRuntime, row: Integration, product_id: str) -> dict[str, Any]:
    if not product_id.startswith("prod_"):
        raise refuse("product_id looks like prod_…")
    status, answer = await _api(rt, row, "POST", f"/v1/products/{product_id}/archive")
    if status not in (200, 201, 204):
        raise _fail(status, answer, "archiving the product")
    return {"id": product_id, "status": "archived"}


# ── refunds ────────────────────────────────────────────────────────────────

#: One change to a payment's refund at a time in this process, so two clicks cannot start two refunds.
_refunding: dict[Any, asyncio.Lock] = {}
REFUND_OPEN = ("processing", "refunded", "partially_refunded")


def _refund_state(pay: dict[str, Any], seen: dict[str, Any]) -> str:
    """Where a refund stands, as the payment's ``refund_status``: still processing, refunded (all of it or part), or failed."""
    status = str(seen.get("status") or "")
    if status == "failed":
        return "failed"
    if status != "success":
        return "processing"
    owed, back = _decimal(pay.get("amount")), _decimal(seen.get("refunded_amount"))
    return (
        "refunded"
        if owed is not None and back is not None and back >= owed
        else "partially_refunded"
    )


def _refund_summary(pay: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {
        "reference": pay.get("reference"),
        "payment_id": pay.get("id"),
        "user_id": pay.get("user_id"),
        "amount": pay.get("amount"),
        "currency": pay.get("currency"),
        "refund_id": pay.get("refund_id"),
        "refund_status": pay.get("refund_status"),
        "refunded_amount": pay.get("refunded_amount"),
        "reason": pay.get("refund_reason"),
        **more,
    }


async def refund(
    rt: ApiRuntime,
    row: Integration,
    reference: str,
    *,
    amount: Any = None,
    reason: str | None = None,
    simulate: str | None = None,
) -> dict[str, Any]:
    """Refund a paid payment, in full or in part. The owner's action: a buyer cannot refund themselves.

    ``simulate`` (``success`` or ``failed``) asks Bachs's sandbox to finish the refund that way, so the whole path can be tried; a live key
    refuses it."""
    if not _has(rt, "refund_id"):
        raise refuse(
            "Refunds need the latest Bachs release. Update the integration first.",
            409,
            "update_needed",
        )
    pay = await _find(rt, reference=reference)
    if pay is None:
        raise refuse("No such payment", 404, "not_found")
    async with _refunding.setdefault(pay["id"], asyncio.Lock()):
        pay = await _find(rt, reference=reference) or pay
        if pay["status"] != "paid" or not pay.get("charge_id"):
            raise refuse("Only a paid payment can be refunded.", 409, "not_refundable")
        if pay.get("refund_status") in REFUND_OPEN:
            raise refuse(
                f"This payment already has a refund ({pay['refund_status']}). A payment takes one refund.",
                409,
                "already_refunded",
            )
        paid = _decimal(pay["amount"])
        asked = None
        if amount not in (None, ""):
            asked = _decimal(amount)
            if (
                not bachs.AMOUNT.match(str(amount))
                or asked is None
                or asked <= 0
                or paid is None
                or asked > paid
            ):
                raise refuse(f"amount is a decimal above zero and no more than {pay['amount']}")
        request: dict[str, Any] = {
            "charge_id": pay["charge_id"],
            "reference": f"rf_{random_token(20)}",
            **({"amount": str(amount)} if asked is not None else {}),
            **({"reason": str(reason)[:300]} if reason else {}),
        }
        request["idempotency_key"] = request["reference"]
        if simulate:
            key = credentials(rt.platform, rt.state.env_name, row).get("api_key", "")
            if simulate not in ("success", "failed") or bachs.base_url(key) != bachs.SANDBOX:
                raise refuse("simulate is success or failed, and only with a sandbox key.")
            request["simulated_outcome"] = simulate
        status, answer = await _api(rt, row, "POST", "/v1/refunds", body=request)
        if status not in (200, 201) or not isinstance(answer, dict) or not answer.get("refund_id"):
            raise _fail(status, answer, "the refund")
        state = _refund_state(pay, answer)
        changed = await rt.resource_update(
            bachs.PAYMENTS,
            pay["id"],
            {
                "refund_id": str(answer["refund_id"])[:64],
                "refund_status": state,
                "refunded_amount": _text(answer.get("refunded_amount"), 32)
                or (str(amount) if asked is not None else pay["amount"]),
                "refund_reason": _text(reason, 300),
            },
        )
    await rt.emit("bachs.refund.created", _refund_summary(changed))
    if state in ("refunded", "partially_refunded", "failed"):
        await rt.emit(
            "bachs.refund.paid" if state != "failed" else "bachs.refund.failed",
            _refund_summary(changed),
        )
    return {"payment": public(rt, changed), "refund": {"id": answer["refund_id"], "status": state}}


async def settle_refund(rt: ApiRuntime, row: Integration, refund_id: str) -> str:
    """A refund's outcome, read from Bachs. Moves the payment out of ``processing`` once and announces it once."""
    if not _has(rt, "refund_id"):
        return "ignored"
    pay = await _find(rt, refund_id=refund_id)
    if pay is None:
        return "unknown"
    if pay.get("refund_status") != "processing":
        return str(pay.get("refund_status") or "ignored")
    status, seen = await _api(rt, row, "GET", f"/v1/refunds/{refund_id}", timeout=8.0, retries=0)
    if status != 200 or not isinstance(seen, dict):
        raise refuse("Bachs could not confirm the refund.", 502, "bachs_unavailable")
    state = _refund_state(pay, seen)
    if state == "processing":
        return "processing"
    async with _refunding.setdefault(pay["id"], asyncio.Lock()):
        fresh = await _find(rt, reference=pay["reference"]) or pay
        if fresh.get("refund_status") != "processing":
            return str(
                fresh.get("refund_status")
            )  # someone else settled it a moment ago: they announced it
        changed = await rt.resource_update(
            bachs.PAYMENTS,
            pay["id"],
            {
                "refund_status": state,
                "refunded_amount": _text(seen.get("refunded_amount"), 32)
                or fresh.get("refunded_amount"),
            },
        )
    await rt.emit(
        "bachs.refund.failed" if state == "failed" else "bachs.refund.paid",
        _refund_summary(
            changed,
            failure=_text(seen.get("failure_reason") or seen.get("reason"), 200)
            if state == "failed"
            else None,
        ),
    )
    return state


# ── subscriptions ──────────────────────────────────────────────────────────


async def _product(rt: ApiRuntime, row: Integration, product_id: str) -> dict[str, Any]:
    """A catalogue product the buyer may subscribe to: active, recurring, at a fixed price. Its price is Bachs's, never the buyer's."""
    if not product_id.startswith("prod_") or len(product_id) > 64:
        raise refuse("product_id is required: a recurring product, prod_…")
    status, answer = await _api(rt, row, "GET", f"/v1/products/{product_id}")
    if status == 404:
        raise refuse("No such product", 404, "not_found")
    if status != 200 or not isinstance(answer, dict):
        raise _fail(status, answer, "the product")
    view = _product_view(answer)
    if view["status"] != "active" or not view["recurring"] or view["price_type"] != "fixed":
        raise refuse(
            "That product is not an active recurring product at a fixed price.",
            422,
            "not_subscribable",
        )
    return view


async def _customer_for(
    rt: ApiRuntime, row: Integration, user_id: str, email: str | None, name: str | None
) -> str:
    """The Bachs customer for this person, made once and remembered: its metadata carries their user id, which is how a subscription
    is matched to them when Bachs reports it."""
    known = (await rt.resource_list(bachs.SUBSCRIPTIONS, filters={"user_id": user_id}, limit=1))[
        "data"
    ]
    if known and known[0].get("customer_id"):
        return str(known[0]["customer_id"])
    if not email:
        raise refuse("email is required to start a subscription")
    request: dict[str, Any] = {
        "email": email,
        "metadata": {"user_id": user_id, "pawabase_env": rt.state.env_name},
    }
    if name:
        request["name"] = name
    status, answer = await _api(rt, row, "POST", "/v1/customers", body=request)
    if status not in (200, 201) or not isinstance(answer, dict):
        raise _fail(status, answer, "the customer")
    customer = answer.get("customer_id") or answer.get("id")
    if not customer:
        raise refuse("Bachs did not give a customer id.", 502, "bachs_unavailable")
    return str(customer)


async def start_subscription(
    rt: ApiRuntime,
    row: Integration,
    body: dict[str, Any],
    *,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Start a subscription: the same safe path as a payment (settings, limits, retries), for a recurring product at Bachs's price."""
    from pawabase_server.integrations import payments

    _need_billing(rt)
    user = rt.auth.get("user_id")
    if user is None:
        raise refuse("Sign in to subscribe.", 401, "unauthenticated")
    product = await _product(rt, row, str(body.get("product_id") or ""))
    customer = await _customer_for(
        rt,
        row,
        str(user),
        str(body.get("email") or "").strip() or None,
        str(body.get("name") or "").strip() or None,
    )
    asked = {
        "amount": product["amount"],
        "currency": product["currency"],
        "success_url": body.get("success_url"),
        "cancel_url": body.get("cancel_url"),
        "email": body.get("email"),
        "name": body.get("name"),
        "description": body.get("description") or product["name"],
        "metadata": {
            **(body.get("metadata") or {}),
            "kind": "subscription",
            "product_id": product["id"],
        }
        if isinstance(body.get("metadata") or {}, dict)
        else None,
    }
    return await payments.start(
        rt, row, asked, idempotency_key=idempotency_key, product=product, customer_id=customer
    )


async def _subscription_row(rt: ApiRuntime, subscription_id: str) -> dict[str, Any] | None:
    rows = (
        await rt.resource_list(
            bachs.SUBSCRIPTIONS, filters={"subscription_id": subscription_id}, limit=1
        )
    )["data"]
    return rows[0] if rows else None


def _sub_fields(seen: dict[str, Any], event_product: str | None) -> dict[str, Any]:
    customer = seen.get("customer") if isinstance(seen.get("customer"), dict) else {}
    cycle = seen.get("billing_cycle") if isinstance(seen.get("billing_cycle"), dict) else {}
    product = seen.get("product")
    product_id = (
        (product.get("id") or product.get("product_id") if isinstance(product, dict) else product)
        or seen.get("product_id")
        or event_product
    )
    if not product_id:
        for item in seen.get("items") or []:
            inner = item.get("product") if isinstance(item, dict) else None
            product_id = (inner.get("id") if isinstance(inner, dict) else inner) or product_id
    return {
        "customer_id": _text(customer.get("customer_id") or customer.get("id"), 64),
        "email": _text(customer.get("email"), 200),
        "product_id": _text(product_id, 64),
        "status": _text(seen.get("status"), 16),
        "amount": _text(seen.get("amount"), 32),
        "currency": _text(seen.get("currency"), 8),
        "interval": _text(cycle.get("interval"), 16),
        "frequency": cycle.get("frequency") if isinstance(cycle.get("frequency"), int) else None,
        "current_period_end": _text(seen.get("current_period_end"), 40),
        "next_billed_at": _text(seen.get("next_billed_at"), 40),
        "trial_end": _text(seen.get("trial_end"), 40),
        "cancel_at_period_end": bool(seen.get("cancel_at_period_end")),
        "canceled_at": _text(seen.get("canceled_at"), 40),
    }


def _sub_summary(sub: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {
        "subscription_id": sub.get("subscription_id"),
        "user_id": sub.get("user_id"),
        "customer_id": sub.get("customer_id"),
        "product_id": sub.get("product_id"),
        "status": sub.get("status"),
        "amount": sub.get("amount"),
        "currency": sub.get("currency"),
        "current_period_end": sub.get("current_period_end"),
        "cancel_at_period_end": sub.get("cancel_at_period_end"),
        **more,
    }


async def sync_subscription(
    rt: ApiRuntime,
    row: Integration,
    subscription_id: str,
    *,
    event_product: str | None = None,
    quick: bool = True,
    owner: str | None = None,
) -> str:
    """Make the project's copy of a subscription match Bachs's, and announce what changed: created, updated, or canceled, each once.

    A subscription is the project's when its checkout was started here: ``owner`` is the person who started it, known from the paid checkout.
    Without one, only a subscription already kept, or one whose Bachs customer is marked with this environment, is followed; Bachs keeps one
    customer per email, so a customer's own notes can't be trusted to say who a subscription belongs to."""
    if not enabled(rt):
        return "ignored"
    status, seen = await _api(
        rt,
        row,
        "GET",
        f"/v1/subscriptions/{subscription_id}",
        timeout=8.0 if quick else 30.0,
        retries=0 if quick else 2,
    )
    if status == 404:
        return "unknown"
    if status != 200 or not isinstance(seen, dict):
        raise refuse("Bachs could not confirm the subscription.", 502, "bachs_unavailable")
    fields = _sub_fields(seen, event_product)
    customer = seen.get("customer") if isinstance(seen.get("customer"), dict) else {}
    meta = customer.get("metadata") if isinstance(customer.get("metadata"), dict) else {}
    existing = await _subscription_row(rt, subscription_id)
    marked = meta.get("pawabase_env") == rt.state.env_name
    user_id = (
        (existing or {}).get("user_id")
        or owner
        or (_text(meta.get("user_id"), 128) if marked else None)
    )
    if existing is None:
        if not owner and not marked:
            return "ignored"  # not one this environment made: the Bachs account may serve other projects too
        try:
            made = await rt.resource_create(
                bachs.SUBSCRIPTIONS,
                {"subscription_id": subscription_id, "user_id": user_id, **fields},
            )
        except Exception:  # noqa: BLE001 - a concurrent delivery made it first: treat this one as an update
            existing = await _subscription_row(rt, subscription_id)
            if existing is None:
                raise
        else:
            await rt.emit("bachs.subscription.created", _sub_summary(made))
            return str(made.get("status") or "created")
    changes = {
        k: v
        for k, v in {
            **fields,
            **({"user_id": user_id} if user_id and not existing.get("user_id") else {}),
        }.items()
        if existing.get(k) != v
    }
    if not changes:
        return str(existing.get("status") or "unchanged")
    changed = await rt.resource_update(bachs.SUBSCRIPTIONS, existing["id"], changes)
    canceled = changed.get("status") == "canceled" and existing.get("status") != "canceled"
    await rt.emit(
        "bachs.subscription.canceled" if canceled else "bachs.subscription.updated",
        _sub_summary(changed, was=existing.get("status")),
    )
    return str(changed.get("status") or "updated")


async def link_paid_subscription(rt: ApiRuntime, row: Integration, pay: dict[str, Any]) -> None:
    """Give a paid subscription checkout's subscription to the person who started it, if it has not been given yet. Safe to repeat: a
    subscription already kept is only brought up to date."""
    if not enabled(rt):
        return
    status, seen = await _api(
        rt, row, "GET", f"/v1/checkout-sessions/{pay['checkout_id']}", timeout=8.0, retries=0
    )
    charge = seen.get("charge") if status == 200 and isinstance(seen, dict) else None
    sid = charge.get("subscription_id") if isinstance(charge, dict) else None
    if sid and await _subscription_row(rt, str(sid)) is None:
        await sync_subscription(rt, row, str(sid), owner=pay.get("user_id"))


async def cancel_subscription(
    rt: ApiRuntime,
    row: Integration,
    subscription_id: str,
    *,
    now: bool = False,
    reason: str | None = None,
) -> dict[str, Any]:
    """Cancel one of the caller's own subscriptions, at the end of the period it paid for (or at once, when the project allows ``now``)."""
    _need_billing(rt)
    user = rt.auth.get("user_id")
    if user is None:
        raise refuse("Sign in to manage a subscription.", 401, "unauthenticated")
    mine = await _subscription_row(rt, subscription_id)
    if mine is None or mine.get("user_id") != str(user):
        raise refuse("No such subscription", 404, "not_found")
    if mine.get("status") == "canceled":
        return {"subscription": public_sub(mine)}
    status, answer = await _api(
        rt,
        row,
        "DELETE",
        f"/v1/subscriptions/{subscription_id}",
        body={"cancel_at_period_end": not now, **({"reason": reason[:300]} if reason else {})},
    )
    if status not in (200, 204):
        raise _fail(status, answer, "the cancellation")
    await sync_subscription(rt, row, subscription_id, quick=False)
    return {"subscription": public_sub(await _subscription_row(rt, subscription_id) or mine)}


def public_sub(sub: dict[str, Any]) -> dict[str, Any]:
    keep = (
        "subscription_id",
        "product_id",
        "status",
        "amount",
        "currency",
        "interval",
        "frequency",
        "current_period_end",
        "next_billed_at",
        "trial_end",
        "cancel_at_period_end",
        "canceled_at",
    )
    return {k: sub.get(k) for k in keep}


async def portal(rt: ApiRuntime, row: Integration) -> dict[str, Any]:
    """A short-lived link to Bachs's customer portal, where the caller manages their own cards, invoices and plan."""
    _need_billing(rt)
    user = rt.auth.get("user_id")
    if user is None:
        raise refuse("Sign in to manage billing.", 401, "unauthenticated")
    mine = (await rt.resource_list(bachs.SUBSCRIPTIONS, filters={"user_id": str(user)}, limit=1))[
        "data"
    ]
    if not mine or not mine[0].get("customer_id"):
        raise refuse("There is no billing to manage yet.", 404, "no_customer")
    status, answer = await _api(
        rt, row, "POST", f"/v1/customers/{mine[0]['customer_id']}/portal-sessions"
    )
    if status not in (200, 201) or not isinstance(answer, dict) or not answer.get("url"):
        raise _fail(status, answer, "the billing portal")
    return {"url": answer["url"]}


# ── payouts ────────────────────────────────────────────────────────────────


async def balances(rt: ApiRuntime, row: Integration) -> dict[str, Any]:
    status, answer = await _api(rt, row, "GET", "/v1/balances")
    if status != 200 or not isinstance(answer, dict):
        raise _fail(status, answer, "the balance")
    return {
        "balances": [
            {
                "currency": b.get("currency"),
                "available": b.get("available_balance"),
                "pending": b.get("pending_balance"),
            }
            for b in answer.get("balances") or []
            if isinstance(b, dict)
        ],
        "total_usd": answer.get("total_balance_usd"),
    }


async def destinations(rt: ApiRuntime, row: Integration) -> list[dict[str, Any]]:
    status, answer = await _api(rt, row, "GET", "/v1/payouts/destinations")
    if status != 200 or not isinstance(answer, dict):
        raise _fail(status, answer, "the destinations")
    out = []
    for d in answer.get("destinations") or []:
        if not isinstance(d, dict):
            continue
        number = str(d.get("account_number") or "")
        out.append(
            {
                "id": d.get("id"),
                "name": d.get("name"),
                "type": d.get("type"),
                "currency": d.get("currency"),
                "status": d.get("status"),
                "usable": bool(d.get("is_usable")),
                "default": bool(d.get("is_default")),
                "bank": d.get("bank_name"),
                "account": f"••••{number[-4:]}"
                if number
                else None,  # enough to recognise it, never the whole number
            }
        )
    return out


async def create_payout(
    rt: ApiRuntime, row: Integration, body: dict[str, Any], *, by: str | None = None
) -> dict[str, Any]:
    """Send money out of the Bachs balance to a saved destination. Money leaves, so it is off until the project turns it on."""
    _need_billing(rt)
    cfg = bachs.settings(row.config)
    if not cfg["allow_payouts"]:
        raise refuse(
            "Payouts are off. Turn on allow_payouts in the settings first.", 403, "payouts_off"
        )
    destination = str(body.get("destination") or "")
    if not destination.startswith("dest_") and not destination:
        raise refuse("destination is required: one of your saved payout destinations")
    amount = str(body.get("amount") if body.get("amount") is not None else "")
    value = _decimal(amount)
    if not bachs.AMOUNT.match(amount) or value is None or value <= 0:
        raise refuse('amount is required: a decimal string above zero, such as "50000.00"')
    cap = _decimal(cfg["max_payout_amount"]) if cfg["max_payout_amount"] else None
    if cap is not None and value > cap:
        raise refuse(
            f"amount is more than the most one payout may be here ({cfg['max_payout_amount']})",
            422,
            "over_cap",
        )
    reference = str(body.get("reference") or f"po_{random_token(20)}")[:128]
    request: dict[str, Any] = {
        "destination": destination,
        "amount": amount,
        "reference": reference,
        "metadata": {"source": "pawabase", **({"by": by} if by else {})},
    }
    if body.get("narration"):
        request["narration"] = str(body["narration"])[:200]
    status, answer = await _api(
        rt, row, "POST", "/v1/payouts", body=request, headers={"Idempotency-Key": reference}
    )
    if status not in (200, 201, 202) or not isinstance(answer, dict) or not answer.get("id"):
        raise _fail(status, answer, "the payout")
    record = await _record_payout(rt, answer, reference, by)
    return {"payout": record}


async def _record_payout(
    rt: ApiRuntime, seen: dict[str, Any], reference: str, by: str | None
) -> dict[str, Any]:
    values = {
        "payout_id": str(seen["id"])[:64],
        "reference": reference,
        "destination": _text(seen.get("destination"), 64),
        "amount": _text(seen.get("amount"), 32),
        "currency": _text(seen.get("currency"), 8),
        "fee": _text(seen.get("fee"), 32),
        "total_debited": _text(seen.get("total_debited"), 32),
        "status": _text(seen.get("status"), 16),
        "narration": _text(seen.get("narration"), 300),
        "failure": _text(seen.get("failure_reason"), 300),
        "created_by": by,
        "completed_at": _text(seen.get("completed_at"), 40),
    }
    existing = (
        await rt.resource_list(bachs.PAYOUTS, filters={"payout_id": values["payout_id"]}, limit=1)
    )["data"]
    if existing:
        return await rt.resource_update(
            bachs.PAYOUTS, existing[0]["id"], {k: v for k, v in values.items() if k != "created_by"}
        )
    return await rt.resource_create(bachs.PAYOUTS, values)


async def list_payouts(rt: ApiRuntime, limit: int = 50) -> list[dict[str, Any]]:
    _need_billing(rt)
    return (await rt.resource_list(bachs.PAYOUTS, limit=limit))["data"]


async def settle_payout(rt: ApiRuntime, row: Integration, payout_id: str) -> str:
    """A payout's outcome, read from Bachs and announced once, when it leaves ``pending``/``processing``."""
    if not enabled(rt) or not payout_id:
        return "ignored"
    status, seen = await _api(rt, row, "GET", f"/v1/payouts/{payout_id}", timeout=8.0, retries=0)
    if status != 200 or not isinstance(seen, dict):
        raise refuse("Bachs could not confirm the payout.", 502, "bachs_unavailable")
    known = (await rt.resource_list(bachs.PAYOUTS, filters={"payout_id": payout_id}, limit=1))[
        "data"
    ]
    if not known:
        return "unknown"  # not a payout this project sent from here
    was = known[0].get("status")
    now = await _record_payout(rt, seen, str(known[0].get("reference") or ""), None)
    if was == now.get("status") or now.get("status") not in ("completed", "failed"):
        return str(now.get("status"))
    await rt.emit(
        "bachs.payout.paid" if now["status"] == "completed" else "bachs.payout.failed",
        {
            "payout_id": payout_id,
            "reference": now.get("reference"),
            "amount": now.get("amount"),
            "currency": now.get("currency"),
            "status": now.get("status"),
            "failure": now.get("failure"),
        },
    )
    return str(now["status"])


# ── the webhook ────────────────────────────────────────────────────────────


async def handle_event(rt: ApiRuntime, row: Integration, event: dict[str, Any]) -> str:
    """What a billing delivery names, read back from Bachs and applied. Anything this project did not start is acknowledged and ignored."""
    kind = str(event.get("type") or "")
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    if kind.startswith("refund."):
        refund_id = data.get("refund_id")
        return await settle_refund(rt, row, str(refund_id)) if refund_id else "ignored"
    if kind.startswith("customer.subscription."):
        sid = data.get("subscription_id")
        return (
            await sync_subscription(
                rt, row, str(sid), event_product=_text(data.get("product_id"), 64)
            )
            if sid
            else "ignored"
        )
    if kind in ("invoice.paid", "invoice.payment_failed"):
        if not enabled(rt):
            return "ignored"
        inner = data.get("subscription") if isinstance(data.get("subscription"), dict) else {}
        sid = inner.get("subscription_id")
        outcome = "paid" if kind == "invoice.paid" else "failed"
        if sid:
            await sync_subscription(rt, row, str(sid))
            sub = await _subscription_row(rt, str(sid))
        else:
            sub = None
        await rt.emit(
            f"bachs.invoice.{outcome}",
            {
                "invoice_id": data.get("invoice_id"),
                "subscription_id": sid,
                "user_id": (sub or {}).get("user_id"),
                "total": data.get("total"),
                "amount_paid": data.get("amount_paid"),
                "currency": data.get("currency"),
                "attempt_count": data.get("attempt_count"),
                "next_payment_attempt": data.get("next_payment_attempt"),
            },
        )
        return outcome
    if kind.startswith("payout."):
        pid = data.get("payout_id") or data.get("id") or data.get("withdrawal_id")
        return await settle_payout(rt, row, str(pid)) if pid else "ignored"
    return "ignored"
