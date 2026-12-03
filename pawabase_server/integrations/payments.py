"""Bachs payments: starting one, reading one, settling one, and handling Bachs's webhook. Pawabase's own code; see :mod:`.bachs`.

Everything that changes a payment's status happens in :func:`settle`, and only after Bachs itself has confirmed the checkout.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from sillo import json as json_response
from sillo.helpers.strings import random_token

from pawabase_server.automation.webhooks import verify_timestamped_hmac
from pawabase_server.db.models import Integration
from pawabase_server.flows import FlowError
from pawabase_server.integrations import bachs

if TYPE_CHECKING:
    from sillo import SilloApp

    from pawabase_server.environments.state import EnvironmentState
    from pawabase_server.flows.api_runtime import ApiRuntime
    from pawabase_server.platform import Platform

#: The routes this integration serves under ``/rest/v1``. A project's own route may not use them.
ROUTES = (("POST", "/bachs/payments"), ("GET", "/bachs/payments/{reference}"))
#: The routes billing adds, served only once the owner turns billing on.
BILLING_ROUTES = (
    ("POST", "/bachs/subscriptions"),
    ("POST", "/bachs/subscriptions/{subscription_id}/cancel"),
    ("POST", "/bachs/portal"),
)


def refuse(message: str, status: int = 422, code: str = "invalid") -> FlowError:
    return FlowError(message, status=status, code=code)


# ── credentials ───────────────────────────────────────────────────────────


def credentials(platform: Platform, env: str, row: Integration | None) -> dict[str, str]:
    """The provider's key and signing secret, opened. Never leaves the server."""
    if row is None or not row.credentials:
        return {}
    return json.loads(platform.box.open(row.credentials, env))


def seal(platform: Platform, env: str, values: dict[str, str]) -> str:
    return platform.box.seal(json.dumps(values), env)


# ── Bachs ─────────────────────────────────────────────────────────────────


async def ask_bachs(
    rt: ApiRuntime,
    creds: dict[str, str],
    method: str,
    path: str,
    *,
    body: Any = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
    retries: int = 2,
) -> dict[str, Any]:
    """One call to Bachs with the key. An unreachable Bachs is a 502 to report, never a crash."""
    key = creds.get("api_key")
    # The address is worked out from the key every time, never read from anything stored: the key can only ever be sent to Bachs.
    base = bachs.base_url(key) if key else None
    if not key or not base:
        raise refuse("Bachs is not connected here.", 503, "not_connected")
    try:
        return await rt.http_request(
            method,
            f"{base}{path}",
            headers={"Authorization": f"Bearer {key}", **(headers or {})},
            json=body,
            timeout=timeout,
            retries=retries,
        )
    except Exception as exc:  # noqa: BLE001 - any network failure reads the same to the caller
        raise refuse("Bachs could not be reached.", 502, "bachs_unavailable") from exc


# ── a payment's draft: what was asked, checked against the project's settings ──


def _decimal(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _host_ok(url: str, hosts: list[str]) -> bool:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    return not hosts or parts.hostname.lower() in hosts


def draft_of(body: dict[str, Any], cfg: dict[str, Any], *, live: bool = False) -> dict[str, Any]:
    """The payment as asked for, tidied and checked. Raises a 422 naming what is wrong. With a live key, return addresses must be https."""
    amount = str(body.get("amount") if body.get("amount") is not None else "")
    if not bachs.AMOUNT.match(amount) or not (_decimal(amount) or 0) > 0:
        raise refuse('amount is required: a decimal string above zero, such as "5000.00"')
    currency = str(body.get("currency") or "").strip().upper()
    if len(currency) != 3 or not currency.isalpha():
        raise refuse("currency is required: three letters, such as NGN")
    if cfg["currencies"] and currency not in cfg["currencies"]:
        raise refuse(f"{currency} is not accepted here (accepted: {', '.join(cfg['currencies'])})")
    value = _decimal(amount)
    for name, test in (
        ("min_amount", lambda v, limit: v < limit),
        ("max_amount", lambda v, limit: v > limit),
    ):
        limit = _decimal(cfg[name]) if cfg[name] is not None else None
        if limit is not None and test(value, limit):
            raise refuse(
                f"amount must be {'at least' if name == 'min_amount' else 'at most'} {cfg[name]}"
            )
    urls: dict[str, str | None] = {}
    for name, required in (("success_url", True), ("cancel_url", False)):
        url = str(body.get(name) or "").strip()
        if not url:
            if required:
                raise refuse("success_url is required: where to send the buyer after paying")
            urls[name] = None
        elif live and not url.lower().startswith("https://"):
            raise refuse(f"{name} must be an https address (real money moves with a live key)")
        elif len(url) > 500 or not _host_ok(url, cfg["redirect_hosts"]):
            raise refuse(
                f"{name} must be an http(s) address"
                + (
                    f" on one of: {', '.join(cfg['redirect_hosts'])}"
                    if cfg["redirect_hosts"]
                    else ""
                )
            )
        else:
            urls[name] = url
    email = str(body.get("email") or "").strip() or None
    if email and ("@" not in email or len(email) > 200):
        raise refuse("email is not an email address")
    if cfg["require_email"] and not email:
        raise refuse("email is required")
    metadata = body.get("metadata")
    if metadata is not None and (
        not isinstance(metadata, dict) or len(json.dumps(metadata, default=str)) > 4000
    ):
        raise refuse("metadata is an object, up to about 4 KB")
    return {
        "amount": amount,
        "currency": currency,
        **urls,
        "email": email,
        "name": (str(body.get("name") or "").strip()[:200]) or None,
        "description": (str(body.get("description") or "").strip()[:500]) or None,
        "metadata": metadata,
    }


async def _ask_project(
    rt: ApiRuntime, flow: str, draft: dict[str, Any], cfg: dict[str, Any], studio: bool, live: bool
) -> dict[str, Any]:
    """The project's own rule, if it has one: its flow may refuse the payment, or price it on the server and add metadata."""
    if flow not in rt.state.flows:
        # The project named a rule and it is gone: starting a payment without it would skip a check it relied on.
        raise refuse(
            f"The before-start flow {flow!r} no longer exists.", 500, "before_start_missing"
        )
    result = await rt.call_flow(
        flow, {**draft, "user_id": rt.auth.get("user_id"), "studio": studio}
    )
    if not isinstance(result, dict):
        return draft
    if result.get("allow") is False:
        raise refuse(str(result.get("message") or "This payment is not allowed."), 403, "refused")
    merged = {**draft}
    for name in ("amount", "currency", "description", "name", "email"):
        if result.get(name) not in (None, ""):
            merged[name] = result[name]
    if isinstance(result.get("metadata"), dict):
        merged["metadata"] = {**(draft.get("metadata") or {}), **result["metadata"]}
    # What the flow decided is held to the same settings as what the buyer asked for.
    return draft_of(merged, cfg, live=live)


def _has(rt: ApiRuntime, column: str) -> bool:
    """Whether the project's payments table has a column. A table from an older release lacks the newer internal ones until its owner
    updates the integration; everything keeps working without them."""
    return any(f.get("name") == column for f in (rt.state.resources[bachs.PAYMENTS].fields_ or []))


#: One settlement at a time per payment in this process: what stands in for the settle token on a table that has none.
_settling: dict[Any, asyncio.Lock] = {}


def _text(value: Any, limit: int) -> str | None:
    """A value Bachs sent, as text that fits a column. Bachs may describe a method or a charge as an object rather than a word."""
    if value is None or value == "":
        return None
    if isinstance(value, dict):
        value = value.get("type") or value.get("name") or value.get("id") or value.get("brand")
        if value is None:
            return None
    return str(value)[:limit]


def _kind(pay: dict[str, Any]) -> str | None:
    meta = pay.get("metadata")
    return meta.get("kind") if isinstance(meta, dict) else None


def _summary(pay: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {
        "reference": pay.get("reference"),
        "payment_id": pay.get("id"),
        "user_id": pay.get("user_id"),
        "email": pay.get("email"),
        "amount": pay.get("amount"),
        "currency": pay.get("currency"),
        "metadata": pay.get("metadata"),
        "status": pay.get("status"),
        **more,
    }


# ── starting and reading ──────────────────────────────────────────────────

IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def _fingerprint(draft: dict[str, Any], product_id: str | None = None) -> str:
    """What the buyer asked for, as one value: a repeat of a request is recognised by it, and a different request under the same key is not.
    A payment without a product hashes exactly as it always did, so a retry begun before an update still matches."""
    asked = {
        k: draft.get(k)
        for k in (
            "amount",
            "currency",
            "success_url",
            "cancel_url",
            "email",
            "name",
            "description",
            "metadata",
        )
    }
    if product_id:
        asked["product_id"] = product_id
    return hashlib.sha256(json.dumps(asked, sort_keys=True, default=str).encode()).hexdigest()


def _answer(pay: dict[str, Any]) -> dict[str, Any]:
    return {
        "payment_id": pay["id"],
        "reference": pay["reference"],
        "status": pay["status"],
        "checkout_url": pay.get("checkout_url"),
        "expires_at": pay.get("expires_at"),
    }


async def _open_checkout(
    rt: ApiRuntime,
    creds: dict[str, str],
    pay: dict[str, Any],
    request: dict[str, Any],
    *,
    announce: bool = True,
) -> dict[str, Any]:
    """Ask Bachs for the payment's checkout. The payment's reference is the idempotency key, so asking again, after a crash or a retry,
    gets the same checkout and never a second one."""
    why = "Bachs could not be reached."
    made = None
    try:
        reply = await ask_bachs(
            rt,
            creds,
            "POST",
            "/v1/checkout-sessions",
            body=request,
            headers={"Idempotency-Key": pay["reference"]},
        )
        status, answer = int(reply.get("status") or 0), reply.get("body")
        if status in (200, 201) and isinstance(answer, dict) and answer.get("checkout_url"):
            made = answer
        else:
            # Say what Bachs said, so the owner can fix it (a bad address, a currency their account lacks, a wrong key).
            said = (
                (answer.get("detail") or answer.get("message") or answer.get("error_code"))
                if isinstance(answer, dict)
                else None
            )
            fields = answer.get("errors") if isinstance(answer, dict) else None
            why = f"Bachs refused the checkout ({status}): {said or 'no reason given'}" + (
                f" {json.dumps(fields, default=str)[:200]}" if fields else ""
            )
    except FlowError as exc:
        why = str(exc)
    if not made:
        await rt.resource_update(
            bachs.PAYMENTS, pay["id"], {"status": "failed", "failure": why[:300]}
        )
        raise refuse(f"The payment could not be started. {why}", 502, "bachs_unavailable")
    linked = await rt.resource_update(
        bachs.PAYMENTS,
        pay["id"],
        {
            "status": "pending",
            "failure": None,
            "checkout_id": made.get("checkout_id"),
            "checkout_url": made.get("checkout_url"),
            "expires_at": made.get("expires_at"),
        },
    )
    if announce:
        await rt.emit("bachs.payment.created", _summary(linked))
    return _answer(linked)


async def _replay(
    rt: ApiRuntime, creds: dict[str, str], found: dict[str, Any], fingerprint: str
) -> dict[str, Any]:
    """The same request again: answer with the payment it made.

    If the first request is still on its way (a double click), wait a moment for it rather than fail. If the first attempt never got its
    checkout, finish it, as the same payment: Bachs is asked with the same reference, so it is the same checkout.
    """
    if found.get("request_hash") not in (None, fingerprint):
        raise refuse(
            "This Idempotency-Key was already used for a different payment. Use a new key for a different one.",
            409,
            "idempotency_conflict",
        )
    for _ in range(13):  # up to about three seconds
        if found.get("checkout_url"):
            return {**_answer(found), "replayed": True}
        request = found.get("checkout_request")
        if isinstance(request, dict):
            # Announce only if the first attempt failed outright: while it is merely slow, it will announce itself.
            return {
                **await _open_checkout(
                    rt, creds, found, request, announce=found.get("status") == "failed"
                ),
                "replayed": True,
            }
        await asyncio.sleep(0.25)
        found = await _find(rt, idempotency_key=found["idempotency_key"]) or found
    raise refuse(
        "The first attempt with this Idempotency-Key is still being started. Try again in a moment.",
        409,
        "idempotency_in_progress",
    )


async def start(
    rt: ApiRuntime,
    row: Integration,
    body: dict[str, Any],
    *,
    studio: bool = False,
    idempotency_key: str | None = None,
    product: dict[str, Any] | None = None,
    customer_id: str | None = None,
) -> dict[str, Any]:
    """Record the payment, ask Bachs for a checkout, and give the link back. With a ``product`` (a recurring one, from billing), the checkout is
    for that product at Bachs's own price and for ``customer_id``, and the payment records what the first charge will be.

    With an ``Idempotency-Key`` (a header, or ``idempotency_key`` in the body), asking again for the same payment gives back the payment the
    first request made, whatever happened to the first response on its way; the same key for a different payment is refused.
    """
    cfg = bachs.settings(row.config)
    creds = credentials(rt.platform, rt.state.env_name, row)
    if not creds.get("api_key"):
        raise refuse("Bachs is not connected here.", 503, "not_connected")
    user = rt.auth.get("user_id")
    user_id = str(user) if user is not None else None
    if user_id is None and not cfg["allow_guest_payments"]:
        raise refuse("Sign in to start a payment.", 401, "unauthenticated")
    live = bachs.base_url(creds["api_key"]) == bachs.LIVE
    # A test from Studio comes back to Studio, which is never one of the project's own redirect hosts.
    draft = draft_of(body, {**cfg, "redirect_hosts": []} if studio else cfg, live=live)
    fingerprint = _fingerprint(draft, product["id"] if product else None)

    scoped = None
    key = idempotency_key or (str(body["idempotency_key"]) if body.get("idempotency_key") else None)
    if key and _has(rt, "idempotency_key"):
        if not IDEMPOTENCY_KEY.match(key):
            raise refuse("Idempotency-Key is 1 to 128 letters, digits and _ . : -")
        # One person's key is never another's. A guest has no account, so their key belongs to their email.
        who = (
            user_id
            or "guest:" + hashlib.sha256((draft["email"] or "-").lower().encode()).hexdigest()[:16]
        )
        scoped = f"{who}:{key}"
        if found := await _find(rt, idempotency_key=scoped):
            return await _replay(rt, creds, found, fingerprint)

    # A signed-in person is counted by account; a guest by the email they gave (a guest with none is held back by the rate limit alone).
    owner = (
        {"user_id": user_id} if user_id else ({"email": draft["email"]} if draft["email"] else None)
    )
    if owner and cfg["max_pending_per_user"]:
        open_now = (
            await rt.resource_list(bachs.PAYMENTS, filters={**owner, "status": "pending"}, limit=1)
        )["total"]
        if open_now >= cfg["max_pending_per_user"]:
            raise refuse(
                "There are too many unpaid payments open. Finish them, or let them expire, first.",
                429,
                "too_many_pending",
            )

    if cfg["before_start_flow"]:
        draft = await _ask_project(rt, cfg["before_start_flow"], draft, cfg, studio, live)
    if product:
        # A subscription's price is the product's at Bachs, whatever the buyer or the project's flow asked for.
        draft = {**draft, "amount": product["amount"], "currency": product["currency"]}
    reference = f"bp_{random_token(24)}"
    try:
        pay = await rt.resource_create(
            bachs.PAYMENTS,
            {
                "reference": reference,
                "user_id": user_id,
                "email": draft["email"],
                "name": draft["name"],
                "description": draft["description"],
                "amount": draft["amount"],
                "currency": draft["currency"],
                "status": "pending",
                "metadata": draft["metadata"],
                **(
                    {"idempotency_key": scoped, "request_hash": fingerprint if scoped else None}
                    if _has(rt, "idempotency_key")
                    else {}
                ),
            },
        )
    except Exception as exc:
        # Two requests with one key at the same moment: the database lets only one in, and the other answers with the first's payment.
        if (
            scoped
            and getattr(exc, "code", None) == "unique_violation"
            and (found := await _find(rt, idempotency_key=scoped))
        ):
            return await _replay(rt, creds, found, fingerprint)
        raise
    request: dict[str, Any] = {
        "pricing": {"currency": draft["currency"], "amount": draft["amount"]},
        "success_url": draft["success_url"],
        "reference": reference,
        "metadata": {
            "payment_id": str(pay["id"]),
            **({"user_id": str(user_id)} if user_id else {}),
        },
        "expires_in_minutes": cfg["expires_in_minutes"],
    }
    if draft["email"]:
        request["customer"] = {"email": draft["email"]}
    if product:
        del request["pricing"]
        request["product_cart"] = [{"product_id": product["id"], "quantity": 1}]
        request["customer"] = {"customer_id": customer_id}
    if draft["cancel_url"]:
        request["cancel_url"] = draft["cancel_url"]
    # Kept, so an attempt that is cut short can be finished later as the same payment.
    if _has(rt, "checkout_request"):
        pay = await rt.resource_update(bachs.PAYMENTS, pay["id"], {"checkout_request": request})
    return await _open_checkout(rt, creds, pay, request)


def public(rt: ApiRuntime, pay: dict[str, Any] | None) -> dict[str, Any] | None:
    """A payment as a person may see it: without Pawabase's internal columns, exactly as the table's own API shows it."""
    from pawabase_server.data.presentation import public_record

    return public_record(rt.state, rt.state.resources[bachs.PAYMENTS], pay) if pay else pay


async def _find(rt: ApiRuntime, **filters: Any) -> dict[str, Any] | None:
    rows = (await rt.resource_list(bachs.PAYMENTS, filters=filters, limit=1))["data"]
    return rows[0] if rows else None


async def read(rt: ApiRuntime, row: Integration, reference: str) -> dict[str, Any]:
    """One of the caller's own payments, settled first if it is still pending, so the answer does not wait for the webhook."""
    user_id = rt.auth.get("user_id")
    pay = (
        await _find(rt, reference=reference, user_id=str(user_id)) if user_id is not None else None
    )
    if pay is None:
        # A guest payment belongs to no account: whoever holds its reference (a long random token, like a receipt link) may read it.
        guest = await _find(rt, reference=reference)
        pay = guest if guest is not None and not guest.get("user_id") else None
    if pay is None:
        raise refuse("No such payment", 404, "not_found")
    if pay["status"] == "pending":
        await settle(rt, row, reference=reference)
        pay = await _find(rt, reference=reference) or pay
    return {"payment": public(rt, pay)}


# ── settling ──────────────────────────────────────────────────────────────


async def _move(
    rt: ApiRuntime, pay: dict[str, Any], changes: dict[str, Any]
) -> dict[str, Any] | None:
    """Move a payment out of ``pending``, once. The database applies the change only if the payment is still pending, so two settlements
    racing (two deliveries, a delivery and a read) cannot both win: the loser gets ``None`` and must not announce anything."""
    from pawabase_server.data.resources import after_write

    store = await rt.state.store(bachs.PAYMENTS)
    if _has(rt, "settle_token"):
        token = random_token(20)
        await store.update_if(pay["id"], {**changes, "settle_token": token}, {"status": "pending"})
        fresh = await store.get(pay["id"])
        if fresh is None or fresh.get("settle_token") != token:
            return None
    else:
        # An older table has no token to tell who won: one at a time here, and only a payment still pending is moved.
        async with _settling.setdefault(pay["id"], asyncio.Lock()):
            current = await store.get(pay["id"])
            if current is None or current.get("status") != "pending":
                _settling.pop(pay["id"], None)
                return None
            await store.update_if(pay["id"], changes, {"status": "pending"})
            fresh = await store.get(pay["id"])
            _settling.pop(pay["id"], None)
    await after_write(
        rt.platform,
        rt.state,
        bachs.PAYMENTS,
        "updated",
        fresh,
        actor=rt.auth.get("user_id"),
        request_id=getattr(rt, "request_id", None),
    )
    return fresh


async def settle(
    rt: ApiRuntime,
    row: Integration,
    *,
    reference: str | None = None,
    checkout_id: str | None = None,
    quick: bool = False,
) -> dict[str, Any]:
    """Ask Bachs what happened to one payment and update it. The only place a payment becomes paid.

    A payment is paid only when Bachs says the checkout is completed and succeeded and its reference, currency and amount are the ones
    recorded when the payment started. A completed checkout that does not match is flagged for review, never paid. Only a pending payment is
    settled, and it is moved exactly once: a paid payment never changes, and the event for it is announced by whoever won the move.
    ``quick`` is for a webhook, which must answer within seconds.
    """
    pay = await (
        _find(rt, reference=reference) if reference else _find(rt, checkout_id=checkout_id)
    )
    if pay is None:
        return {"status": "unknown"}
    if pay["status"] == "paid" and pay.get("checkout_id") and _kind(pay) == "subscription":
        from pawabase_server.integrations import billing

        # A subscription's payment that was paid but never linked to its subscription (Bachs was out of reach at the time): link it now.
        await billing.link_paid_subscription(rt, row, pay)
    if pay["status"] != "pending" or not pay.get("checkout_id"):
        return {"status": pay["status"], "payment": pay}
    creds = credentials(rt.platform, rt.state.env_name, row)
    reply = await ask_bachs(
        rt,
        creds,
        "GET",
        f"/v1/checkout-sessions/{pay['checkout_id']}",
        timeout=8.0 if quick else 30.0,
        retries=0 if quick else 2,
    )
    seen = reply.get("body")
    if int(reply.get("status") or 0) != 200 or not isinstance(seen, dict):
        raise refuse("Bachs could not confirm the payment.", 502, "bachs_unavailable")

    owed, paid = _decimal(pay["amount"]), _decimal(seen.get("amount"))
    exact = (
        seen.get("status") == "completed"
        and seen.get("payment_status") == "succeeded"
        and seen.get("reference") == pay["reference"]
        and str(seen.get("currency") or "").upper() == pay["currency"]
        and owed is not None
        and owed == paid
    )
    if exact:
        charge = seen.get("charge") if isinstance(seen.get("charge"), dict) else {}
        if _kind(pay) == "subscription" and charge.get("subscription_id"):
            # The paid checkout names the subscription it made, and this payment names who started it: that is how the person gets
            # their subscription. Done before the payment is marked paid, so a failure here is retried with the delivery.
            from pawabase_server.integrations import billing

            await billing.sync_subscription(
                rt, row, str(charge["subscription_id"]), owner=pay.get("user_id"), quick=quick
            )
        done = await _move(
            rt,
            pay,
            {
                "status": "paid",
                "charge_id": _text(charge.get("payment_id") or charge.get("id"), 64),
                "payment_method": _text(
                    seen.get("payment_method") or charge.get("payment_method"), 40
                ),
                "paid_at": _text(seen.get("completed_at"), 40) or datetime.now(UTC).isoformat(),
                "failure": None,
            },
        )
        if done is None:  # someone else settled it a moment ago: they announced it
            return {
                "status": (await _find(rt, reference=pay["reference"]) or pay)["status"],
                "payment": await _find(rt, reference=pay["reference"]),
            }
        await rt.emit(
            "bachs.payment.paid",
            _summary(done, charge_id=_text(charge.get("payment_id") or charge.get("id"), 64)),
        )
        return {"status": "paid", "payment": done}

    outcome = {
        "completed": (
            "flagged",
            "Bachs completed this checkout but the amount, currency or reference does not match",
        ),
        "expired": ("expired", None),
        "cancelled": ("cancelled", None),
    }.get(str(seen.get("status")))
    if outcome is None:
        return {"status": "pending", "payment": pay}  # still open: the buyer may yet pay
    status, failure = outcome
    changed = await _move(rt, pay, {"status": status, **({"failure": failure} if failure else {})})
    if changed is None:
        current = await _find(rt, reference=pay["reference"])
        return {"status": (current or pay)["status"], "payment": current}
    await rt.emit(f"bachs.payment.{status}", _summary(changed))
    return {"status": status, "payment": changed}


# ── the webhook ───────────────────────────────────────────────────────────


async def receive(
    platform: Platform,
    state: EnvironmentState,
    row: Integration,
    raw: bytes,
    headers: dict[str, str],
) -> dict[str, Any]:
    """A delivery from Bachs: refuse it unless it is genuine, handle each event id once, settle what it names."""
    from pawabase_server.flows.api_runtime import ApiRuntime

    creds = credentials(platform, state.env_name, row)
    secret = creds.get("webhook_secret")
    if not secret:
        raise refuse("The Bachs webhook is not connected.", 409, "webhook_not_connected")
    signature = headers.get("x-bachs-signature-v2") or headers.get("x-bachs-signature") or ""
    if (
        not signature
        or len(signature) > 512
        or not verify_timestamped_hmac(secret, raw, signature, headers.get("x-bachs-timestamp", ""))
    ):
        raise refuse(
            "invalid signature", 401, "invalid_signature"
        )  # unsigned, wrongly signed or stale: nothing else happens
    try:
        event = json.loads(raw)
    except ValueError:
        event = None
    # It is genuine: count it, whatever it says.
    seen = dict(row.state or {})
    await Integration.filter(id=row.id).update(
        state={
            **seen,
            "received": int(seen.get("received") or 0) + 1,
            "last_received_at": datetime.now(UTC).isoformat(),
        }
    )
    if not isinstance(event, dict) or not event.get("id") or not event.get("type"):
        return {"handled": False}
    rt = ApiRuntime(
        platform, state, auth={"authenticated": False, "kind": "integration", "user_id": None}
    )
    if (
        await rt.resource_list(bachs.EVENTS_TABLE, filters={"event_id": str(event["id"])}, limit=1)
    )["data"]:
        return {"handled": False, "duplicate": True}  # a repeat: acknowledged, nothing to do
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    outcome = "ignored"
    if event["type"] in bachs.EVENTS and data.get("checkout_id"):
        outcome = (await settle(rt, row, checkout_id=str(data["checkout_id"]), quick=True)).get(
            "status", "ignored"
        )
    elif event["type"] in bachs.BILLING_EVENTS:
        from pawabase_server.integrations import billing

        outcome = await billing.handle_event(rt, row, event)
    try:
        await rt.resource_create(
            bachs.EVENTS_TABLE,
            {
                "event_id": str(event["id"]),
                "type": str(event["type"]),
                "reference": data.get("reference"),
                "outcome": outcome,
                "payload": event,
            },
        )
    except Exception:  # noqa: BLE001 - a concurrent delivery of the same event logged it first
        pass
    return {"handled": True, "outcome": outcome}


# ── serving ───────────────────────────────────────────────────────────────


def register(app: SilloApp, state: EnvironmentState) -> list[str]:
    """Add the payment endpoints to the environment's ``/rest/v1`` app. They are not definitions: nothing in Studio can change them."""
    from pawabase_server.compiler.common import PlanGate
    from pawabase_server.compiler.errors import FORBIDDEN, UNAUTHENTICATED, UNPROCESSABLE, responses
    from pawabase_server.compiler.routes import _make_handler
    from pawabase_server.core.ratelimit import rate_limit_middleware
    from pawabase_server.flows.api_runtime import ApiRuntime
    from pawabase_server.policies import build_policy_context

    platform = state.platform
    # Open to the public at the route; who may start a payment is a setting of the project (allow_guest_payments), checked in start().
    gate = PlanGate("public", engine=state.engine, scope="routes:invoke")

    def runtime(ctx: Any) -> ApiRuntime:
        try:
            request_id = ctx.state.request_id
        except Exception:  # noqa: BLE001
            request_id = None
        return ApiRuntime(
            platform, state, auth=build_policy_context(ctx)["auth"], request_id=request_id
        )

    async def start_payment(ctx: Any, body: Any):
        row = state.integrations[bachs.KEY]
        result = await start(
            runtime(ctx),
            row,
            body if isinstance(body, dict) else {},
            idempotency_key=ctx.headers.get("idempotency-key"),
        )
        replayed = bool(result.get("replayed"))
        return json_response(
            result,
            status_code=200 if replayed else 201,
            headers={"Idempotent-Replayed": "true"} if replayed else None,
        )

    async def read_payment(ctx: Any, body: Any):
        row = state.integrations[bachs.KEY]
        return json_response(await read(runtime(ctx), row, ctx.path_params["reference"]))

    def limits(name: str, limit: int) -> Any:
        found = rate_limit_middleware(
            {"limit": limit, "window": 60},
            f"rl:{state.env_name}:bachs:{name}",
            platform.settings.redis_url,
        )
        cfg = bachs.settings(
            state.integrations[bachs.KEY].config if bachs.KEY in state.integrations else None
        )
        if name == "start" and cfg["allow_guest_payments"]:
            # A public checkout: someone not signed in gets a stricter limit of their own, decided the way start() decides who is a
            # guest (the verified sign-in, not whether an Authorization header was sent).
            found += rate_limit_middleware(
                {"limit": cfg["guest_starts_per_minute"], "window": 60},
                f"rl:{state.env_name}:bachs:start-guest",
                platform.settings.redis_url,
                applies=lambda ctx: build_policy_context(ctx)["auth"].get("user_id") is None,
            )
        return found

    async def start_subscription(ctx: Any, body: Any):
        from pawabase_server.integrations import billing

        result = await billing.start_subscription(
            runtime(ctx),
            state.integrations[bachs.KEY],
            body if isinstance(body, dict) else {},
            idempotency_key=ctx.headers.get("idempotency-key"),
        )
        replayed = bool(result.get("replayed"))
        return json_response(
            result,
            status_code=200 if replayed else 201,
            headers={"Idempotent-Replayed": "true"} if replayed else None,
        )

    async def cancel_subscription(ctx: Any, body: Any):
        from pawabase_server.integrations import billing

        return json_response(
            await billing.cancel_subscription(
                runtime(ctx),
                state.integrations[bachs.KEY],
                ctx.path_params["subscription_id"],
                reason=(body or {}).get("reason") if isinstance(body, dict) else None,
            )
        )

    async def billing_portal(ctx: Any, body: Any):
        from pawabase_server.integrations import billing

        return json_response(await billing.portal(runtime(ctx), state.integrations[bachs.KEY]))

    served = []
    for method, path, handler, name, summary, text, rate, reads_json in (
        (
            "POST",
            "/bachs/payments",
            start_payment,
            "start",
            "Start a Bachs payment",
            'Body: amount (a decimal string such as "5000.00"), currency, success_url, and optionally email, name, description, cancel_url and metadata. Send an Idempotency-Key header so a retry never starts a second payment. Returns checkout_url: send the buyer there.',
            20,
            True,
        ),
        (
            "GET",
            "/bachs/payments/{reference}",
            read_payment,
            "read",
            "Read a Bachs payment",
            "One of your own payments. A pending one is checked with Bachs first.",
            120,
            False,
        ),
        *(
            (
                (
                    "POST",
                    "/bachs/subscriptions",
                    start_subscription,
                    "subscribe",
                    "Start a Bachs subscription",
                    "Body: product_id (a recurring product), success_url, and optionally email, name, cancel_url and metadata. Send an Idempotency-Key header. Returns checkout_url: send the buyer there; the subscription appears in bachs_subscriptions once Bachs confirms it.",
                    20,
                    True,
                ),
                (
                    "POST",
                    "/bachs/subscriptions/{subscription_id}/cancel",
                    cancel_subscription,
                    "cancel",
                    "Cancel your Bachs subscription",
                    "Cancels one of your own subscriptions at the end of the period you paid for.",
                    20,
                    True,
                ),
                (
                    "POST",
                    "/bachs/portal",
                    billing_portal,
                    "portal",
                    "Open the Bachs billing portal",
                    "A short-lived link where you manage your own cards, invoices and plan.",
                    20,
                    False,
                ),
            )
            if bachs.SUBSCRIPTIONS in state.resources and bachs.PAYOUTS in state.resources
            else ()
        ),
    ):
        getattr(app, method.lower())(
            path,
            handler=_make_handler(path, handler, with_body=False, reads_json=reads_json),
            name=f"integration.bachs.{name}",
            summary=summary,
            description=text,
            tags=["bachs"],
            responses=responses(UNAUTHENTICATED, FORBIDDEN, UNPROCESSABLE if reads_json else {}),
            auth=gate,
            middleware=limits(name, rate),
        )
        served.append(f"{method} {path}")
    return served
