"""Bachs (bachs.io): accept a payment and know, for certain, that it was paid.

How it is built. The *logic* is Pawabase's own code (:mod:`.payments`), served by Pawabase: the two payment endpoints under ``/rest/v1``
and the webhook at ``/hooks/v1/{env}/bachs``. None of it is code in the project, so nobody can open it, change it or
delete it by accident. The *data* is the project's own: installing adds two ordinary tables, ``bachs_payments`` and ``bachs_events``, which
the project reads, queries and builds on like any other.

What a project may shape is offered as interfaces, never as code to edit:

* **settings** (:data:`DEFAULTS`): currencies, limits, redirect hosts, expiry, whether an email is required;
* **a "before start" function**: the project's own function, asked about each payment before it begins. It may refuse the payment, or price it on
  the server (``amount``, ``currency``) and add ``metadata``;
* **events** (:data:`PAYMENT_EVENTS`): what happened to a payment, for the project's functions to answer.

How a payment is trusted. A delivery is signed (HMAC-SHA256 of ``timestamp.body``, five minutes' tolerance) and refused unless the signature
checks. Even then it is only a nudge: the payment is settled by asking Bachs for the checkout with the API key, and marked paid only when
the checkout is completed and succeeded and its reference, currency and amount are the ones recorded when the payment was started. A paid
payment is never changed again, and an event id is processed once.
"""

from __future__ import annotations

import re
from typing import Any

KEY = "bachs"
NAME = "Bachs"
SANDBOX = "https://sandbox-api.bachs.io"
LIVE = "https://api.bachs.io"
HOOK_SLUG = "bachs"
#: What Bachs may send that this integration acts on; anything else is recorded and ignored.
EVENTS = ("collection.succeeded", "collection.failed", "checkout.completed", "checkout.expired")
#: What this integration tells the project's own functions.
PAYMENT_EVENTS = (
    "bachs.payment.created",
    "bachs.payment.paid",
    "bachs.payment.flagged",
    "bachs.payment.expired",
    "bachs.payment.cancelled",
)
#: What Bachs sends once billing is on (refunds, subscriptions and their invoices, payouts), and what each becomes for the project's functions.
BILLING_EVENTS = (
    "refund.created",
    "refund.paid",
    "refund.failed",
    "customer.subscription.created",
    "customer.subscription.updated",
    "customer.subscription.deleted",
    "invoice.paid",
    "invoice.payment_failed",
    "payout.paid",
    "payout.failed",
)
BILLING_EVENT_NAMES = (
    "bachs.refund.created",
    "bachs.refund.paid",
    "bachs.refund.failed",
    "bachs.subscription.created",
    "bachs.subscription.updated",
    "bachs.subscription.canceled",
    "bachs.invoice.paid",
    "bachs.invoice.failed",
    "bachs.payout.paid",
    "bachs.payout.failed",
)

#: Bumped when a release changes what the integration keeps in a project's tables. A project stays on the version it installed until its
#: owner chooses to update; every version keeps working on the tables it installed.
VERSION = 3
#: What each version added, shown to the owner before they update.
RELEASES = {
    3: "Refunds. Adds four columns to bachs_payments: refund_id, refund_status, refunded_amount, refund_reason. Your rows are kept. Subscriptions and payouts are separate: turn on billing to add their tables.",
    2: "Safe retries (an Idempotency-Key never starts a second payment) and settlement that cannot be applied twice. Adds four internal columns to bachs_payments: idempotency_key, request_hash, settle_token, checkout_request. Your rows are kept.",
}

PAYMENTS = "bachs_payments"
EVENTS_TABLE = "bachs_events"
#: The project's tables this integration needs. Names that must be free to install.
TABLES = (PAYMENTS, EVENTS_TABLE)
#: Added only when the owner turns billing on, so an install that never asks is never changed.
SUBSCRIPTIONS = "bachs_subscriptions"
PAYOUTS = "bachs_payouts"
BILLING_TABLES = (SUBSCRIPTIONS, PAYOUTS)

AMOUNT = re.compile(r"^[0-9]+(\.[0-9]+)?$")
HOST = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$")

#: The settings a project may change, and what they are until it does.
DEFAULTS: dict[str, Any] = {
    "currencies": [],  # empty: any currency Bachs supports
    "min_amount": None,  # a decimal string, or none
    "max_amount": None,
    "redirect_hosts": [],  # empty: any address; otherwise success_url and cancel_url must be on one of these hosts
    "expires_in_minutes": 60,
    "require_email": False,
    "before_start_function": "",  # the name of the project's own function, or none
    "max_pending_per_user": 20,  # unpaid payments one person may have open at once; 0 is no limit
    "allow_guest_payments": False,  # let someone who is not signed in start a payment (a public checkout); off until the project chooses
    "allow_payouts": False,  # let the owner send money out of the Bachs balance from Pawabase; off until the project chooses
    "max_payout_amount": None,  # the most one payout may be, as a decimal string, or none for no cap of Pawabase's own
    "guest_starts_per_minute": 5,  # payments one address may start in a minute without signing in (signed-in people get 20)
}


def base_url(key: str) -> str | None:
    """Bachs's sandbox for a ``sk_sandbox_`` key and production for a ``sk_live_`` one; anything else is not a Bachs key."""
    if key.startswith("sk_sandbox_"):
        return SANDBOX
    if key.startswith("sk_live_"):
        return LIVE
    return None


def settings(row_config: dict[str, Any] | None) -> dict[str, Any]:
    """The saved settings over the defaults."""
    config = dict(row_config or {})
    if config.get("before_start_flow"):  # a rule from when this was a flow still holds: payments stop until a function takes its place
        config.setdefault("before_start_function", config["before_start_flow"])
    return {**DEFAULTS, **{k: v for k, v in config.items() if k in DEFAULTS}}


def clean_settings(body: dict[str, Any], functions: set[str]) -> dict[str, Any]:
    """Settings as the project sent them, checked. Raises ``ValueError`` naming the first thing that is wrong."""
    unknown = sorted(set(body) - set(DEFAULTS))
    if unknown:
        raise ValueError(f"{unknown[0]} is not a setting (they are {', '.join(DEFAULTS)})")
    out: dict[str, Any] = {}
    if "currencies" in body:
        values = body["currencies"]
        if not isinstance(values, list) or not all(
            isinstance(v, str) and re.fullmatch(r"[A-Za-z]{3}", v) for v in values
        ):
            raise ValueError("currencies is a list of three-letter codes, such as NGN and USD")
        out["currencies"] = sorted({v.upper() for v in values})
    for name in ("min_amount", "max_amount"):
        if name in body:
            value = body[name]
            if value in (None, ""):
                out[name] = None
            elif isinstance(value, (str, int, float)) and AMOUNT.match(str(value)):
                out[name] = str(value)
            else:
                raise ValueError(f'{name} is a decimal such as "100.00", or empty')
    if "redirect_hosts" in body:
        hosts = body["redirect_hosts"]
        if not isinstance(hosts, list) or not all(
            isinstance(h, str) and HOST.match(h.strip().lower()) for h in hosts
        ):
            raise ValueError("redirect_hosts is a list of host names, such as shop.example.com")
        out["redirect_hosts"] = sorted({h.strip().lower() for h in hosts})
    if "expires_in_minutes" in body:
        minutes = body["expires_in_minutes"]
        if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= 1440:
            raise ValueError("expires_in_minutes is a whole number from 1 to 1440")
        out["expires_in_minutes"] = minutes
    if "require_email" in body:
        if not isinstance(body["require_email"], bool):
            raise ValueError("require_email is true or false")
        out["require_email"] = body["require_email"]
    if "max_pending_per_user" in body:
        cap = body["max_pending_per_user"]
        if isinstance(cap, bool) or not isinstance(cap, int) or not 0 <= cap <= 1000:
            raise ValueError("max_pending_per_user is a whole number from 0 (no limit) to 1000")
        out["max_pending_per_user"] = cap
    if "allow_guest_payments" in body:
        if not isinstance(body["allow_guest_payments"], bool):
            raise ValueError("allow_guest_payments is true or false")
        out["allow_guest_payments"] = body["allow_guest_payments"]
    if "guest_starts_per_minute" in body:
        rate = body["guest_starts_per_minute"]
        if isinstance(rate, bool) or not isinstance(rate, int) or not 1 <= rate <= 60:
            raise ValueError("guest_starts_per_minute is a whole number from 1 to 60")
        out["guest_starts_per_minute"] = rate
    if "allow_payouts" in body:
        if not isinstance(body["allow_payouts"], bool):
            raise ValueError("allow_payouts is true or false")
        out["allow_payouts"] = body["allow_payouts"]
    if "max_payout_amount" in body:
        value = body["max_payout_amount"]
        if value in (None, ""):
            out["max_payout_amount"] = None
        elif isinstance(value, (str, int, float)) and AMOUNT.match(str(value)):
            out["max_payout_amount"] = str(value)
        else:
            raise ValueError('max_payout_amount is a decimal such as "500000.00", or empty')
    if "before_start_function" in body:
        name = body["before_start_function"] or ""
        if not isinstance(name, str) or (name and name not in functions):
            raise ValueError("before_start_function names one of your functions (or is empty)")
        out["before_start_function"] = name
    merged = {**DEFAULTS, **out}
    low, high = merged["min_amount"], merged["max_amount"]
    if low is not None and high is not None and float(low) > float(high):
        raise ValueError("min_amount is more than max_amount")
    return out


def tables() -> list[dict[str, Any]]:
    """The project's own tables. Payments are readable by the person who made them; nobody creates, edits or deletes one through the API."""

    def field(name: str, kind: str = "string", **extra: Any) -> dict[str, Any]:
        return {"name": name, "type": kind, **extra}

    return [
        {
            "name": PAYMENTS,
            "description": "Every payment started through Bachs. Only Pawabase's Bachs integration changes a payment's status, never a client.",
            "fields": [
                field("reference", max_length=128, required=True, unique=True, indexed=True),
                field("user_id", max_length=128, indexed=True),
                field("email", max_length=200),
                field("name", max_length=200),
                field("description", max_length=500),
                field("amount", max_length=32, required=True),
                field("currency", max_length=8, required=True),
                field("status", max_length=16, default="pending", indexed=True),
                field("checkout_id", max_length=64, indexed=True),
                field("checkout_url", max_length=500),
                field("expires_at", max_length=40),
                field("charge_id", max_length=64),
                field("payment_method", max_length=40),
                field("paid_at", max_length=40),
                field("failure", max_length=300),
                field("metadata", "json"),
                # Pawabase's own bookkeeping: never shown through the API. Tables made before these existed get them added.
                field(
                    "idempotency_key", max_length=160, unique=True, indexed=True, write_only=True
                ),
                field("request_hash", max_length=64, write_only=True),
                field("settle_token", max_length=40, write_only=True),
                field("checkout_request", "json", write_only=True),
                # Refunds (release 3): one refund a payment, started by the owner and finished by Bachs.
                field("refund_id", max_length=64, indexed=True),
                field("refund_status", max_length=24, indexed=True),
                field("refunded_amount", max_length=32),
                field("refund_reason", max_length=300),
            ],
            "operations": {
                "list": {"enabled": True, "policy": "owner:user_id"},
                "get": {"enabled": True, "policy": "owner:user_id"},
            },
        },
        {
            "name": EVENTS_TABLE,
            "description": "Every Bachs delivery that was handled. An event id is processed once.",
            "fields": [
                field("event_id", max_length=128, required=True, unique=True, indexed=True),
                field("type", max_length=64, indexed=True),
                field("reference", max_length=128),
                field("outcome", max_length=32),
                field("payload", "json"),
            ],
        },
    ]


#: Columns Pawabase added after the first release: a table without them is still usable, and gets them when the integration installs.
OPTIONAL_COLUMNS = frozenset(
    {
        "idempotency_key",
        "request_hash",
        "settle_token",
        "checkout_request",
        "refund_id",
        "refund_status",
        "refunded_amount",
        "refund_reason",
    }
)


def billing_tables() -> list[dict[str, Any]]:
    """The tables billing adds: the subscriptions Bachs keeps for the project's people, and the payouts the owner sent."""

    def field(name: str, kind: str = "string", **extra: Any) -> dict[str, Any]:
        return {"name": name, "type": kind, **extra}

    return [
        {
            "name": SUBSCRIPTIONS,
            "description": "Each person's subscriptions, as Bachs reports them. Only Pawabase's Bachs integration changes a row.",
            "fields": [
                field("subscription_id", max_length=64, required=True, unique=True, indexed=True),
                field("user_id", max_length=128, indexed=True),
                field("customer_id", max_length=64, indexed=True),
                field("email", max_length=200),
                field("product_id", max_length=64, indexed=True),
                field("status", max_length=16, indexed=True),
                field("amount", max_length=32),
                field("currency", max_length=8),
                field("interval", max_length=16),
                field("frequency", "integer"),
                field("current_period_end", max_length=40),
                field("next_billed_at", max_length=40),
                field("trial_end", max_length=40),
                field("cancel_at_period_end", "boolean"),
                field("canceled_at", max_length=40),
            ],
            "operations": {
                "list": {"enabled": True, "policy": "owner:user_id"},
                "get": {"enabled": True, "policy": "owner:user_id"},
            },
        },
        {
            "name": PAYOUTS,
            "description": "Money sent out of the Bachs balance from Pawabase. Readable by the project's members only.",
            "fields": [
                field("payout_id", max_length=64, required=True, unique=True, indexed=True),
                field("reference", max_length=128, unique=True, indexed=True),
                field("destination", max_length=64),
                field("amount", max_length=32),
                field("currency", max_length=8),
                field("fee", max_length=32),
                field("total_debited", max_length=32),
                field("status", max_length=16, indexed=True),
                field("narration", max_length=300),
                field("failure", max_length=300),
                field("created_by", max_length=128),
                field("completed_at", max_length=40),
            ],
        },
    ]
