"""Connecting an environment to Bachs, installing what it needs, and reporting where that stands.

Installing adds the project's two tables (an ordinary install, through the Platform API, refusing rather than overwrite
anything) and a private record of the integration: its sealed key and signing secret, and the project's settings. The logic is Pawabase's
own code, so nothing else is created for the owner to edit. See :mod:`.bachs`.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from nesto.container import Nesto
from nesto.delivery.integrations import bachs, billing, payments
from nesto.delivery.integrations.models import Integration
from nesto.delivery.integrations.outbound import (
    OutboundRefused,
    check_target,
    request_with_retries,
)
from nesto.delivery.integrations.runtime import (
    FlowError,
    Runtime,
    ServiceError,
    allow_hosts,
    call,
    definitions,
    load_state,
    resources,
)
from nesto.delivery.secrets.models import Secret
from nesto.delivery.state import forget

if TYPE_CHECKING:
    Platform = Nesto

#: An environment, by name.
Environment = str


def problem_text(exc: ServiceError) -> str:
    body = exc.body
    detail = body.get("detail", body.get("message", body)) if isinstance(body, dict) else body
    if isinstance(detail, list) and detail and isinstance(detail[0], dict):
        return "; ".join(
            f"{'.'.join(str(p) for p in d.get('loc', [])[1:])}: {d.get('msg')}".lstrip(": ")
            for d in detail[:3]
        )
    if isinstance(detail, dict):
        problems = detail.get("problems") or [e.get("message") for e in detail.get("errors") or []]
        return " ".join(
            [str(detail.get("message") or ""), "; ".join(str(p) for p in problems[:3])]
        ).strip() or json.dumps(detail)
    return str(detail)


class IntegrationError(Exception):
    """Something the person can fix, with the HTTP status to answer with."""

    def __init__(self, message: str, status: int = 422, *, code: str = "integration_error") -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def hook_url(platform: Platform, environment: Environment, public_url: str | None = None) -> str:
    base = (public_url or platform.settings.public_url or "").rstrip("/")
    return f"{base}/hooks/v1/{environment}/{bachs.HOOK_SLUG}"


def _allow_hosts(platform: Platform) -> list[str]:
    return allow_hosts(platform)


async def _bachs(
    platform: Platform,
    base: str,
    key: str,
    method: str,
    path: str,
    *,
    json: Any = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One call to Bachs with the key, answering ``{"status", "body"}``; an unreachable Bachs is an error to report, not a crash."""
    try:
        return await request_with_retries(
            platform.http,
            method,
            f"{base}{path}",
            headers={"Authorization": f"Bearer {key}"},
            json_body=json,
            params=params,
            timeout=20.0,
            retries=1,
            allow_hosts=_allow_hosts(platform),
        )
    except OutboundRefused as exc:
        raise IntegrationError(
            f"Bachs cannot be reached from here: {exc}", 502, code="bachs_unreachable"
        ) from exc
    except Exception as exc:  # noqa: BLE001 - a network failure of any kind reads the same to the person
        raise IntegrationError(
            f"Bachs cannot be reached: {exc}", 502, code="bachs_unreachable"
        ) from exc


def _reason(reply: dict[str, Any]) -> str:
    body = reply.get("body")
    if isinstance(body, dict):
        return str(body.get("detail") or body.get("message") or body.get("error") or "")
    return ""


async def check_key(platform: Platform, api_key: str) -> dict[str, str]:
    """Is this a Bachs secret key that works, and can it do what the integration needs? Answers its mode and address."""
    base = bachs.base_url(api_key)
    if base is None:
        raise IntegrationError(
            "That is not a Bachs secret key. It starts with sk_sandbox_ or sk_live_.",
            code="not_a_bachs_key",
        )
    reply = await _bachs(platform, base, api_key, "GET", "/v1/payments", params={"limit": 1})
    status = int(reply.get("status") or 0)
    if status == 401:
        raise IntegrationError(
            "Bachs does not accept this key. Check you copied all of it, and that it is for the right environment.",
            401,
            code="invalid_key",
        )
    if status == 403:
        raise IntegrationError(
            "This key can't read or create payments. Give it the payments scopes (View payments, Create & charge).",
            403,
            code="missing_scope",
        )
    if status >= 400 or status == 0:
        raise IntegrationError(
            f"Bachs answered {status}: {_reason(reply) or 'try again in a moment'}",
            502,
            code="bachs_error",
        )
    return {"mode": "sandbox" if base == bachs.SANDBOX else "live", "base_url": base}


async def record(environment: Environment) -> Integration | None:
    """Pawabase's record of the integration here, read fresh."""
    return await Integration.get_or_none(env=environment, key=bachs.KEY)


async def _add_tables(
    platform: Platform, environment: Environment, tables: list[dict[str, Any]]
) -> dict[str, Any]:
    """Make the integration's tables through the Platform API. Relations are linked once all exist."""
    base = f"/platform/v1/envs/{environment}/resources"
    try:
        for table in tables:
            body = {**table, "relations": [], "provision_table": True}
            await call(platform, "tablo", "POST", base, environment, json=body)
        for table in tables:
            if table.get("relations"):
                await call(platform, "tablo", "PUT", f"{base}/{table['name']}", environment, json=dict(table))
    except ServiceError as exc:
        raise IntegrationError(
            f"Installing stopped: {problem_text(exc)}", 500, code="install_failed"
        ) from exc
    return {"installed": {"tables": len(tables)}}


async def installed(platform: Platform, environment: Environment) -> dict[str, bool]:
    """Which of the integration's parts exist in the environment."""
    have = await resources(platform, environment)
    return {
        "tables": all(n in have for n in bachs.TABLES),
        "connection": await record(environment) is not None,
    }


def _wanted() -> dict[str, dict[str, str]]:
    return {t["name"]: {f["name"]: f["type"] for f in t["fields"]} for t in bachs.tables()}


async def inspect_tables(platform: Platform, environment: Environment) -> list[dict[str, Any]]:
    """For each table the integration needs: absent, usable as it is (so it is reused, with its data), or unusable and why.

    A table the project already has is usable when it has every column the integration writes, with the right types, and does not let
    clients create, change or delete rows (a client must never be able to write a payment's status).
    """
    out = []
    have_tables = await resources(platform, environment)
    for name, wanted in _wanted().items():
        row = have_tables.get(name)
        if row is None:
            out.append({"name": name, "state": "missing", "problems": []})
            continue
        have = {f.get("name"): f.get("type") for f in (row.fields_ or []) if isinstance(f, dict)}
        problems = []
        if lacking := [f for f in wanted if f not in have and f not in bachs.OPTIONAL_COLUMNS]:
            problems.append(f"it has no column {', '.join(lacking)}")
        if wrong := [f for f, t in wanted.items() if f in have and have[f] != t]:
            problems.append(f"{', '.join(wrong)} has the wrong type")
        enabled = [
            op
            for op in ("create", "update", "delete")
            if (row.operations or {}).get(op, {}).get("enabled")
        ]
        if name == bachs.EVENTS_TABLE:
            enabled = [
                op
                for op in ("list", "get", "create", "update", "delete")
                if (row.operations or {}).get(op, {}).get("enabled")
            ]
        if enabled:
            problems.append(
                f"its API lets clients {', '.join(enabled)} rows, which they must not be able to"
            )
        upgrade = [f for f in wanted if f in bachs.OPTIONAL_COLUMNS and f not in have]
        out.append(
            {
                "name": name,
                "state": "unusable" if problems else "usable",
                "problems": problems,
                "upgrade": upgrade,
            }
        )
    return out


#: What the first version of this integration put in a project, as editable flows, routes, a webhook and secrets.
LEGACY_FLOWS = ("bachs_start_payment", "bachs_get_payment", "bachs_settle", "bachs_receive")
LEGACY_ROUTES = (("POST", "/bachs/payments"), ("GET", "/bachs/payments/{reference}"))
LEGACY_SECRETS = ("BACHS_API_KEY", "BACHS_BASE_URL")


async def _legacy_rows(platform: Platform, environment: Environment) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """hustl's flows, routes and inbound hooks that the first version made."""
    flows = [f for f in await definitions(platform, "hustl", environment, "flows") if f.get("name") in LEGACY_FLOWS]
    routes = [
        r
        for r in await definitions(platform, "hustl", environment, "routes")
        if (r.get("method"), r.get("path")) in LEGACY_ROUTES and r.get("handler") in LEGACY_FLOWS
    ]
    hooks = [
        h
        for h in await definitions(platform, "hustl", environment, "inbound-hooks")
        if h.get("slug") == bachs.HOOK_SLUG and h.get("target") == "bachs_receive"
    ]
    return flows, routes, hooks


async def legacy(platform: Platform, environment: Environment) -> dict[str, list[str]]:
    """Leftovers of the first version, which Pawabase now runs itself. Only things that are exactly what it made are listed."""
    flows, routes, hooks = await _legacy_rows(platform, environment)
    secrets = [
        n
        for n in LEGACY_SECRETS
        if await Secret.filter(env=environment, name=n).exists()
    ]
    return {
        "flows": [f["name"] for f in flows],
        "routes": [f"{r['method']} {r['path']}" for r in routes],
        "hooks": [bachs.HOOK_SLUG] if hooks else [],
        "secrets": secrets,
    }


async def remove_legacy(platform: Platform, environment: Environment) -> dict[str, list[str]]:
    """Remove the first version's leftovers (see :func:`legacy`)."""
    found = await legacy(platform, environment)
    flows, routes, hooks = await _legacy_rows(platform, environment)
    base = f"/platform/v1/envs/{environment}"
    for kind, rows in (("routes", routes), ("inbound-hooks", hooks), ("flows", flows)):
        for item in rows:
            await call(platform, "hustl", "DELETE", f"{base}/{kind}/{item.get('id') or item.get('name')}", environment)
    if found["secrets"]:
        await Secret.filter(env=environment, name__in=found["secrets"]).delete()
        forget(platform, environment)
    return found


async def conflicts(platform: Platform, environment: Environment) -> list[str]:
    """What stops an install: the integration already here, or a table that exists but can't be used as it is."""
    taken = []
    if await record(environment) is not None:
        taken.append("the Bachs integration is already installed here")
    for table in await inspect_tables(platform, environment):
        if table["state"] == "unusable":
            taken.append(
                f"table {table['name']} already exists (Data → Tables) and can't be used as it is: {'; '.join(table['problems'])}"
            )
    return taken


def _key_hint(key: str) -> str | None:
    """Enough to recognise which key is in use; never the key."""
    if not key:
        return None
    prefix = (
        "sk_sandbox_"
        if key.startswith("sk_sandbox_")
        else "sk_live_"
        if key.startswith("sk_live_")
        else key[:3]
    )
    return f"{prefix}…{key[-4:]}"


async def status(
    platform: Platform, environment: Environment, public_url: str | None = None
) -> dict[str, Any]:
    """Where Bachs stands in this environment: connected, installed, and whether deliveries arrive."""
    row = await record(environment)
    creds = payments.credentials(platform, environment, row)
    key = creds.get("api_key", "")
    base = bachs.base_url(key) if key else None
    parts = await installed(platform, environment)
    have = await resources(platform, environment)
    parts_billing = all(n in have for n in bachs.BILLING_TABLES)
    counters = dict(row.state or {}) if row else {}
    return {
        "integration": bachs.KEY,
        "name": bachs.NAME,
        "connected": bool(base),
        "mode": None if base is None else ("sandbox" if base == bachs.SANDBOX else "live"),
        "key_hint": _key_hint(key),
        "installed": all(parts.values()),
        "parts": parts,
        "webhook": {
            "url": hook_url(platform, environment, public_url),
            "enabled": bool(creds.get("webhook_secret")),
            "received": int(counters.get("received") or 0),
            "last_received_at": counters.get("last_received_at"),
            "events": [*bachs.EVENTS, *(bachs.BILLING_EVENTS if parts_billing else ())],
        },
        "routes": {
            "start": "POST /rest/v1/bachs/payments",
            "read": "GET /rest/v1/bachs/payments/{reference}",
        },
        "tables": list(bachs.TABLES),
        "table_state": await inspect_tables(platform, environment),
        "release": release_notes(row),
        "legacy": await legacy(platform, environment),
        "event_names": [
            *bachs.PAYMENT_EVENTS,
            *(bachs.BILLING_EVENT_NAMES if parts_billing else ()),
        ],
        "billing": {
            "enabled": parts_billing,
            "tables": list(bachs.BILLING_TABLES),
            "routes": [f"{m} {path}" for m, path in payments.BILLING_ROUTES]
            if parts_billing
            else [],
        },
        "settings": bachs.settings(row.config if row else None),
    }


async def _save_credentials(
    platform: Platform, environment: Environment, row: Integration, **changes: str
) -> None:
    creds = {**payments.credentials(platform, environment, row), **changes}
    await Integration.filter(id=row.id).update(
        credentials=payments.seal(platform, environment, creds)
    )


async def install(
    platform: Platform,
    environment: Environment,
    *,
    api_key: str,
    public_url: str | None = None,
    webhook_secret: str | None = None,
    replace_legacy: bool = False,
) -> dict[str, Any]:
    """Check the key, add the project's tables and Pawabase's private record, then set up the webhook (at Bachs when it can be reached)."""
    mode = await check_key(platform, api_key)
    found = await legacy(platform, environment)
    if any(found.values()):
        if not replace_legacy:
            raise IntegrationError(
                "This project still has the first version of the Bachs integration (editable flows, routes and a webhook), which Pawabase now runs itself. "
                "Remove them to continue: "
                + "; ".join(f"{kind}: {', '.join(items)}" for kind, items in found.items() if items)
                + ".",
                409,
                code="legacy_found",
            )
        await remove_legacy(platform, environment)
    taken = await conflicts(platform, environment)
    if taken:
        raise IntegrationError(
            "Bachs can't be installed here: " + "; ".join(taken) + ".", 409, code="names_in_use"
        )
    states = {t["name"]: t["state"] for t in await inspect_tables(platform, environment)}
    missing = [t for t in bachs.tables() if states[t["name"]] == "missing"]
    reused = [name for name, state in states.items() if state == "usable"]
    report: dict[str, Any] = {}
    if missing:
        report = await _add_tables(platform, environment, missing)
    if reused:
        # The project's own table is kept, with its data. A table from before the internal columns existed gets them added; if its
        # database table is gone (dropped by hand), it is made again.
        await add_internal_columns(platform, environment)
    creds = {
        "api_key": api_key,
        "base_url": mode["base_url"],
        **({"webhook_secret": webhook_secret} if webhook_secret else {}),
    }
    await Integration.create(
        env=environment,
        key=bachs.KEY,
        config={},
        credentials=payments.seal(platform, environment, creds),
        state={"version": bachs.VERSION},
    )

    hook = {"status": "connected", "url": hook_url(platform, environment, public_url)}
    if not webhook_secret:
        hook = await register_webhook(platform, environment, public_url=public_url)
    return {
        "installed": report.get("installed", {}),
        "created_tables": [t["name"] for t in missing],
        "reused_tables": reused,
        "removed_legacy": found if any(found.values()) else {},
        "mode": mode["mode"],
        "webhook": hook,
    }


async def register_webhook(
    platform: Platform, environment: Environment, *, public_url: str | None = None
) -> dict[str, Any]:
    """Create the endpoint at Bachs (so the signing secret never has to be pasted) and keep its signing secret.

    Needs this installation to be reachable from the internet over https, and a key allowed to manage webhooks. When either is not so,
    the answer is ``manual`` with the address to give Bachs; paste the signing secret back with :func:`set_signing_secret`.
    """
    url = hook_url(platform, environment, public_url)
    row = await record(environment)
    key = payments.credentials(platform, environment, row).get("api_key", "")
    base = bachs.base_url(key) if key else None
    out: dict[str, Any] = {"status": "manual", "url": url}
    if row is None or base is None:
        out["reason"] = "Connect a Bachs key first."
        return out
    if urlsplit(url).scheme != "https":
        out["reason"] = (
            "Bachs only delivers to https addresses, and this one is not. Use a public https address, or add the endpoint by hand."
        )
        return out
    try:
        check_target(url, allow_hosts=_allow_hosts(platform))
    except OutboundRefused:
        out["reason"] = (
            "This address is not reachable from the internet, so Bachs can't deliver to it. Add the endpoint by hand once it is."
        )
        return out
    reply = await _bachs(
        platform,
        base,
        key,
        "POST",
        "/v1/webhooks/endpoints",
        json={
            "name": f"Pawabase ({environment})",
            "url": url,
            "event_types": list(bachs.EVENTS),
        },
    )
    code = int(reply.get("status") or 0)
    body = reply.get("body") if isinstance(reply.get("body"), dict) else {}
    secret = body.get("signing_secret")
    if code in (200, 201) and secret:
        await _save_credentials(platform, environment, row, webhook_secret=secret)
        out.update(status="connected", endpoint_id=body.get("endpoint_id"))
        return out
    if code == 403:
        out["reason"] = (
            "This key can't manage webhooks. Add the endpoint in the Bachs dashboard and paste its signing secret here."
        )
    else:
        out["reason"] = f"Bachs answered {code}: {_reason(reply) or 'add the endpoint by hand'}"
    return out


async def set_signing_secret(platform: Platform, environment: Environment, secret: str) -> None:
    """Keep the endpoint's signing secret: from now on deliveries are checked against it."""
    secret = (secret or "").strip()
    if len(secret) < 16:
        raise IntegrationError(
            "That does not look like a signing secret (it is longer than this).",
            code="invalid_secret",
        )
    row = await record(environment)
    if row is None:
        raise IntegrationError("Install the Bachs integration first.", 409, code="not_installed")
    await _save_credentials(platform, environment, row, webhook_secret=secret)


async def replace_key(platform: Platform, environment: Environment, api_key: str) -> dict[str, str]:
    """Swap the Bachs key (sandbox to live, or a rotated one) after Bachs has accepted it. Nothing changes if it is refused."""
    row = await record(environment)
    if row is None:
        raise IntegrationError("Install the Bachs integration first.", 409, code="not_installed")
    mode = await check_key(platform, api_key)
    await _save_credentials(platform, environment, row, api_key=api_key, base_url=mode["base_url"])
    return mode


async def save_settings(platform: Platform, environment: Environment, body: dict[str, Any]) -> dict[str, Any]:
    """Change the settings the project is allowed to change; the rest stay as they were."""
    row = await record(environment)
    if row is None:
        raise IntegrationError("Install the Bachs integration first.", 409, code="not_installed")
    flows = {item["name"] for item in await definitions(platform, "hustl", environment, "flows")}
    try:
        changes = bachs.clean_settings(body, flows)
    except ValueError as exc:
        raise IntegrationError(str(exc), 422, code="invalid_settings") from exc
    merged = {**(row.config or {}), **changes}
    low, high = merged.get("min_amount"), merged.get("max_amount")
    if low is not None and high is not None and float(low) > float(high):
        raise IntegrationError("min_amount is more than max_amount", 422, code="invalid_settings")
    await Integration.filter(id=row.id).update(config=merged)
    return bachs.settings(merged)


async def uninstall(environment: Environment) -> None:
    """Disconnect: payments stop being served and the webhook is refused. The project's tables and every payment in them are kept."""
    row = await record(environment)
    if row is None:
        raise IntegrationError("Bachs is not installed here.", 404, code="not_installed")
    await Integration.filter(id=row.id).delete()


def _runtime(platform: Platform, state: Any, user: str):
    return Runtime(
        platform, state, auth={"authenticated": True, "user_id": user, "kind": "studio"}
    )


async def add_internal_columns(platform: Platform, environment: Environment) -> bool:
    """Give a table made before Pawabase's internal columns existed the ones it lacks. Answers whether anything was added."""
    wanted = {t["name"]: {f["name"]: f for f in t["fields"]} for t in bachs.tables()}
    added = False
    have = await resources(platform, environment)
    for table in await inspect_tables(platform, environment):
        if table["state"] == "usable" and table["upgrade"]:
            resource = have[table["name"]]
            body = {
                "name": table["name"],
                "fields": [
                    *(resource.fields_ or []),
                    *[wanted[table["name"]][f] for f in table["upgrade"]],
                ],
                "operations": resource.operations,
            }
            try:
                await call(
                    platform,
                    "tablo",
                    "PUT",
                    f"/platform/v1/envs/{environment}/resources/{table['name']}",
                    environment,
                    json=body,
                )
            except ServiceError as exc:
                raise IntegrationError(
                    f"Your table {table['name']} could not be prepared: {problem_text(exc)}",
                    500,
                    code="table_failed",
                ) from exc
            added = True
    return added


def release_notes(row: Integration | None) -> dict[str, Any]:
    """Whether a newer release than the one this project installed exists, and what it changes. Nothing is applied until the owner updates."""
    have = int((row.state or {}).get("version") or 1) if row else bachs.VERSION
    return {
        "version": have,
        "latest": bachs.VERSION,
        "available": have < bachs.VERSION,
        "notes": [{"version": v, "text": t} for v, t in sorted(bachs.RELEASES.items()) if v > have],
    }


async def update(platform: Platform, environment: Environment) -> dict[str, Any]:
    """Move this project to the latest release, when its owner asks. Adds what the release needs to the project's tables and keeps every
    row; nothing else about the tables is touched."""
    row = await record(environment)
    if row is None:
        raise IntegrationError("Install the Bachs integration first.", 409, code="not_installed")
    if not release_notes(row)["available"]:
        return {"updated": False, **release_notes(row)}
    problems = [t for t in await inspect_tables(platform, environment) if t["state"] != "usable"]
    if problems:
        raise IntegrationError(
            f"{problems[0]['name']} can't be updated: {'; '.join(problems[0]['problems']) or 'it is missing'}",
            409,
            code="table_unusable",
        )
    await add_internal_columns(platform, environment)
    row.state = {**(row.state or {}), "version": bachs.VERSION}
    await row.save()
    return {"updated": True, **release_notes(row)}


async def _live_row(platform: Platform, environment: Environment) -> tuple[Any, Integration]:
    state = await load_state(platform, environment)
    row = state.integrations.get(bachs.KEY)
    if row is None:
        raise IntegrationError("Install the Bachs integration first.", 409, code="not_installed")
    return state, row


async def check_payment(
    platform: Platform, environment: Environment, reference: str
) -> dict[str, Any]:
    """Settle one payment by asking Bachs: the same check that runs when its webhook arrives."""
    state, row = await _live_row(platform, environment)
    try:
        result = await payments.settle(
            _runtime(platform, state, "studio"), row, reference=reference
        )
    except FlowError as exc:
        raise IntegrationError(exc.message, exc.status, code=exc.code) from exc
    except Exception as exc:  # noqa: BLE001 - whatever went wrong is told to the person, not thrown at them
        logging.getLogger(__name__).exception("checking Bachs payment %s failed", reference)
        raise IntegrationError(
            f"Pawabase could not finish checking this payment ({type(exc).__name__}: {exc}). Nothing was changed.",
            500,
            code="check_failed",
        ) from exc
    return {
        "status": result["status"],
        "payment": payments.public(_runtime(platform, state, "studio"), result.get("payment")),
    }


async def test_payment(
    platform: Platform, environment: Environment, body: dict[str, Any]
) -> dict[str, Any]:
    """Start a payment through the real path, the way the project's app will."""
    state, row = await _live_row(platform, environment)
    try:
        return await payments.start(
            _runtime(platform, state, "studio-test"), row, body, studio=True
        )
    except FlowError as exc:
        raise IntegrationError(exc.message, exc.status, code=exc.code) from exc


# ── billing: refunds, subscriptions and payouts ────────────────────────────


async def _billing_run(platform: Platform, environment: Environment, action: Any) -> Any:
    """Run one billing action as Studio, answering what the project's own routes would, and telling the person what went wrong."""
    state, row = await _live_row(platform, environment)
    try:
        return await action(_runtime(platform, state, "studio"), row)
    except FlowError as exc:
        raise IntegrationError(exc.message, exc.status, code=exc.code) from exc


async def _sync_webhook_events(platform: Platform, environment: Environment) -> dict[str, Any]:
    """Subscribe the Bachs webhook endpoint to the billing events too. Says what it did; never fails the caller, because the owner can add
    the events by hand in the Bachs dashboard when Pawabase cannot reach it."""
    row = await record(environment)
    key = payments.credentials(platform, environment, row).get("api_key", "")
    base = bachs.base_url(key) if key else None
    wanted = [*bachs.EVENTS, *bachs.BILLING_EVENTS]
    out: dict[str, Any] = {"status": "manual", "events": wanted}
    if base is None:
        out["reason"] = "Connect a Bachs key first."
        return out
    listed = await _bachs(platform, base, key, "GET", "/v1/webhooks/endpoints")
    body = listed.get("body")
    items = (
        body.get("items") or body.get("endpoints") or body.get("data")
        if isinstance(body, dict)
        else body
    )
    suffix = f"/hooks/v1/{environment}/{bachs.HOOK_SLUG}"
    found = next(
        (
            e
            for e in items or []
            if isinstance(e, dict) and str(e.get("url") or "").endswith(suffix)
        ),
        None,
    )
    if found is None or not found.get("endpoint_id"):
        out["reason"] = (
            "Pawabase's webhook endpoint was not found at Bachs. Add these events to it in the Bachs dashboard: "
            + ", ".join(bachs.BILLING_EVENTS)
        )
        return out
    reply = await _bachs(
        platform,
        base,
        key,
        "PATCH",
        f"/v1/webhooks/endpoints/{found['endpoint_id']}",
        json={"event_types": wanted},
    )
    code = int(reply.get("status") or 0)
    if code in (200, 201):
        return {"status": "connected", "events": wanted, "endpoint_id": found["endpoint_id"]}
    out["reason"] = f"Bachs answered {code}: {_reason(reply) or 'add the events by hand'}"
    return out


async def enable_billing(platform: Platform, environment: Environment) -> dict[str, Any]:
    """Turn on refunds, subscriptions and payouts: bring the integration to the latest release, add billing's two tables, and subscribe the
    webhook to the billing events. Nothing is removed and no row is touched."""
    row = await record(environment)
    if row is None:
        raise IntegrationError("Install the Bachs integration first.", 409, code="not_installed")
    updated = (
        await update(platform, environment)
        if release_notes(row)["available"]
        else {"updated": False}
    )
    have = await resources(platform, environment)
    existing = [name for name in bachs.BILLING_TABLES if name in have]
    missing = [t for t in bachs.billing_tables() if t["name"] not in existing]
    if existing and missing:
        raise IntegrationError(
            f"Billing can't be turned on: {', '.join(existing)} already exists here without the rest.",
            409,
            code="names_in_use",
        )
    report: dict[str, Any] = {}
    if missing:
        report = await _add_tables(platform, environment, missing)
    hook = await _sync_webhook_events(platform, environment)
    return {
        "enabled": True,
        "created_tables": [t["name"] for t in missing],
        "updated": bool(updated.get("updated")),
        "webhook": hook,
        **report,
    }


async def refund_payment(
    platform: Platform, environment: Environment, reference: str, body: dict[str, Any]
) -> dict[str, Any]:
    return await _billing_run(
        platform,
        environment,
        lambda rt, row: billing.refund(
            rt,
            row,
            reference,
            amount=body.get("amount"),
            reason=body.get("reason"),
            simulate=body.get("simulate"),
        ),
    )


async def list_products(platform: Platform, environment: Environment) -> dict[str, Any]:
    return {"data": await _billing_run(platform, environment, billing.products)}


async def create_product(
    platform: Platform, environment: Environment, body: dict[str, Any]
) -> dict[str, Any]:
    return await _billing_run(
        platform, environment, lambda rt, row: billing.create_product(rt, row, body)
    )


async def archive_product(
    platform: Platform, environment: Environment, product_id: str
) -> dict[str, Any]:
    return await _billing_run(
        platform, environment, lambda rt, row: billing.archive_product(rt, row, product_id)
    )


async def get_balances(platform: Platform, environment: Environment) -> dict[str, Any]:
    return await _billing_run(platform, environment, billing.balances)


async def list_destinations(platform: Platform, environment: Environment) -> dict[str, Any]:
    return {"data": await _billing_run(platform, environment, billing.destinations)}


async def send_payout(
    platform: Platform, environment: Environment, body: dict[str, Any], by: str | None
) -> dict[str, Any]:
    return await _billing_run(
        platform, environment, lambda rt, row: billing.create_payout(rt, row, body, by=by)
    )


async def payouts(platform: Platform, environment: Environment) -> dict[str, Any]:
    return {
        "data": await _billing_run(platform, environment, lambda rt, row: billing.list_payouts(rt))
    }
