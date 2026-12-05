"""Integrations: connect an environment to a provider and install what it needs (today: Bachs payments)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from pawabase_server.infra.sendly import key_mode
from pawabase_server.integrations import bachs, service
from pawabase_server.integrations.service import IntegrationError
from pawabase_server.platform import Platform
from pawabase_server.routes.common import MANAGE, actor, audit, get_environment

CATALOG = [
    {
        "key": bachs.KEY,
        "name": bachs.NAME,
        "category": "payments",
        "summary": "Accept payments through Bachs and know for certain they were paid.",
        "docs": "https://docs.bachs.io",
        "tags": ["Hosted checkout", "Verified webhooks", "Sandbox ready"],
        "needs": ["A Bachs secret key (sandbox or live) with the payments scopes"],
        "installs": {
            "tables": list(bachs.TABLES),
            "built_in": [
                "POST /rest/v1/bachs/payments",
                "GET /rest/v1/bachs/payments/{reference}",
                f"/hooks/v1/{{env}}/{bachs.HOOK_SLUG}",
            ],
        },
    },
    {
        "key": "sendly",
        "name": "Sendly",
        "category": "messaging",
        "summary": "Send this environment's email through your own Sendly account. Text messages (SMS) are coming soon.",
        "docs": "https://developer.sendlyai.com/docs",
        "tags": ["Email", "Delivery events", "SMS soon"],
        "needs": [
            "A Sendly API key (sk_test_… or sk_live_…) and a sending domain verified in Sendly"
        ],
        "installs": {
            "tables": [],
            "built_in": ["Mail > Delivery uses Sendly", "/hooks/v1/{env}/sendly"],
        },
    },
]


async def sendly_status(platform: Platform, environment: Any) -> dict[str, Any]:
    """Sendly is the mail provider, so it is "installed" when this environment's mail goes through its own Sendly account."""
    state = await platform.state(environment.name)
    own = platform.mail.sendly_account(state)
    connected = platform.mail.provider(state) == "sendly"
    mode = key_mode(own.get("key")) if own else None
    return {
        "installed": connected,
        "connected": connected,
        "mode": None if mode == "unknown" else mode,
    }


#: How each integration reports where it stands in an environment.
STATUS = {bachs.KEY: service.status, "sendly": sendly_status}


class Connect(BaseModel):
    api_key: str = Field(
        min_length=12, max_length=300, description="A Bachs secret key (sk_sandbox_… or sk_live_…)."
    )


class Install(BaseModel):
    api_key: str = Field(
        min_length=12, max_length=300, description="A Bachs secret key (sk_sandbox_… or sk_live_…)."
    )
    public_url: str | None = Field(
        default=None,
        max_length=300,
        description="The public https address of this server, for the webhook. Defaults to the server's own setting.",
    )
    webhook_secret: str | None = Field(
        default=None,
        min_length=16,
        max_length=300,
        description="The signing secret of a webhook endpoint you made in the Bachs dashboard. Leave out to have one made for you.",
    )
    replace_legacy: bool = Field(
        default=False,
        description="Remove the first version's editable flows, routes, webhook and secrets, which Pawabase now runs itself.",
    )


class Webhook(BaseModel):
    secret: str | None = Field(
        default=None,
        min_length=16,
        max_length=300,
        description="Paste the endpoint's signing secret; leave out to create the endpoint at Bachs.",
    )
    public_url: str | None = Field(default=None, max_length=300)


class TestPayment(BaseModel):
    amount: str = Field(
        pattern=r"^[0-9]+(\.[0-9]+)?$", description='A decimal string, such as "5000.00".'
    )
    currency: str = Field(min_length=3, max_length=3)
    email: str | None = Field(default=None, max_length=200)
    success_url: str = Field(
        min_length=1,
        max_length=500,
        description="Where Bachs sends the buyer afterwards. Studio sends its own Bachs page.",
    )
    cancel_url: str | None = Field(default=None, max_length=500)
    name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=500)
    metadata: dict[str, Any] | None = Field(
        default=None, description="Anything to keep with the payment, as an object."
    )


class Refund(BaseModel):
    amount: str | None = Field(
        default=None,
        pattern=r"^[0-9]+(\.[0-9]+)?$",
        description='Part of the payment to refund, such as "10.00". Leave out to refund all of it.',
    )
    reason: str | None = Field(default=None, max_length=300)
    simulate: str | None = Field(
        default=None,
        pattern=r"^(success|failed)$",
        description="Sandbox only: have Bachs finish the refund this way, to try the whole path. A live key refuses it.",
    )


class NewProduct(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    amount: str = Field(
        pattern=r"^[0-9]+(\.[0-9]+)?$", description='A decimal string, such as "5.00".'
    )
    currency: str = Field(min_length=3, max_length=3)
    interval: str | None = Field(
        default=None, description="day, week, month or year. Leave out for a one-time product."
    )
    frequency: int = Field(default=1, ge=1, le=120)
    trial_days: int | None = Field(default=None, ge=1, le=365)


class Payout(BaseModel):
    destination: str = Field(
        min_length=1, max_length=64, description="One of your saved payout destinations."
    )
    amount: str = Field(
        pattern=r"^[0-9]+(\.[0-9]+)?$",
        description='What the destination receives, such as "50000.00".',
    )
    narration: str | None = Field(default=None, max_length=200)
    reference: str | None = Field(default=None, max_length=128)


class Settings(BaseModel):
    """The rules a project may set. Anything left out stays as it was."""

    model_config = ConfigDict(extra="forbid")

    currencies: list[str] | None = Field(
        default=None, description="Accepted currencies, such as NGN and USD. Empty: any."
    )
    min_amount: str | None = Field(
        default=None, description='The smallest amount, such as "100.00". Empty: none.'
    )
    max_amount: str | None = Field(default=None, description="The largest amount. Empty: none.")
    redirect_hosts: list[str] | None = Field(
        default=None, description="Hosts success_url and cancel_url must be on. Empty: any."
    )
    expires_in_minutes: int | None = Field(
        default=None, description="How long a checkout stays open: 1 to 1440 minutes."
    )
    require_email: bool | None = Field(
        default=None, description="Refuse a payment started without the buyer's email."
    )
    before_start_flow: str | None = Field(
        default=None,
        description="The name of your flow that is asked about each payment first. Empty: none.",
    )
    max_pending_per_user: int | None = Field(
        default=None, description="Unpaid payments one person may have open at once. 0 is no limit."
    )
    allow_guest_payments: bool | None = Field(
        default=None,
        description="Let someone who is not signed in start a payment (a public checkout). Off by default.",
    )
    allow_payouts: bool | None = Field(
        default=None,
        description="Let the owner send money out of the Bachs balance from Pawabase. Off by default.",
    )
    max_payout_amount: str | None = Field(
        default=None, description='The most one payout may be, such as "500000.00". Empty: no cap.'
    )
    guest_starts_per_minute: int | None = Field(
        default=None,
        description="With guest payments on: how many payments one address may start in a minute without signing in (1 to 60, default 5). Signed-in people may start 20.",
    )


def _problem(exc: IntegrationError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"message": exc.message, "code": exc.code})


def register(r: Router, platform: Platform) -> None:
    @r.get(
        "/integrations",
        auth=MANAGE,
        tags=["integrations"],
        summary="The integrations that can be installed",
    )
    async def catalog(ctx: HttpContext):
        """Every integration Pawabase can install, with what each needs and what installing adds."""
        return {"data": CATALOG}

    @r.get(
        "/envs/{env}/integrations",
        auth=MANAGE,
        tags=["integrations"],
        summary="Every integration, and where each stands in this environment",
    )
    async def environment_integrations(ctx: HttpContext, env: str):
        """Each integration with its summary, kind and tags, and whether it is installed and connected in this environment."""
        environment = await get_environment(env)
        rows = []
        for entry in CATALOG:
            where = await STATUS[entry["key"]](platform, environment)
            rows.append(
                {
                    **{k: entry[k] for k in ("key", "name", "category", "summary", "docs", "tags")},
                    "installed": where["installed"],
                    "connected": where["connected"],
                    "mode": where["mode"],
                }
            )
        return {"data": rows}

    @r.get(
        "/envs/{env}/integrations/bachs",
        auth=MANAGE,
        tags=["integrations"],
        summary="Where Bachs stands in this environment",
    )
    async def bachs_status(ctx: HttpContext, env: str):
        """Whether Bachs is connected (and with a sandbox or live key), whether it is installed, whether its webhook is receiving deliveries, and the project's settings."""
        environment = await get_environment(env)
        return await service.status(platform, environment)

    @r.post(
        "/envs/{env}/integrations/bachs/check",
        auth=MANAGE,
        tags=["integrations"],
        request_model=Connect,
        summary="Check a Bachs key without installing anything",
    )
    async def bachs_check(ctx: HttpContext, env: str, body: Connect):
        """Ask Bachs whether this key works and has the payments scopes. Nothing is stored or installed."""
        await get_environment(env)
        try:
            return await service.check_key(platform, body.api_key)
        except IntegrationError as exc:
            raise _problem(exc) from exc

    @r.post(
        "/envs/{env}/integrations/bachs/install",
        auth=MANAGE,
        tags=["integrations"],
        request_model=Install,
        summary="Install Bachs payments: the project's tables, Pawabase's built-in endpoints and the webhook",
    )
    async def bachs_install(ctx: HttpContext, env: str, body: Install):
        """Check the key, then add the two tables (or reuse yours, if you already have usable ones) and connect the webhook. The payment logic is Pawabase's own; no flow, route or hook is created. Refuses, changing nothing, if a table of that name exists but can't be used as it is."""
        environment = await get_environment(env)
        try:
            result = await service.install(
                platform,
                environment,
                api_key=body.api_key,
                public_url=body.public_url,
                webhook_secret=body.webhook_secret,
                replace_legacy=body.replace_legacy,
            )
        except IntegrationError as exc:
            raise _problem(exc) from exc
        await audit(
            ctx,
            "integration.installed",
            env=env,
            target=bachs.KEY,
            details={"mode": result["mode"], "webhook": result["webhook"]["status"]},
        )
        return created(
            {**result, "status": await service.status(platform, environment, body.public_url)}
        )

    @r.delete(
        "/envs/{env}/integrations/bachs",
        auth=MANAGE,
        tags=["integrations"],
        summary="Disconnect Bachs, keeping every payment",
    )
    async def bachs_uninstall(ctx: HttpContext, env: str):
        """Stop serving payments and refuse Bachs's webhook. The two tables and every payment in them are kept."""
        environment = await get_environment(env)
        try:
            await service.uninstall(environment)
        except IntegrationError as exc:
            raise _problem(exc) from exc
        await audit(ctx, "integration.removed", env=env, target=bachs.KEY)
        return no_content()

    @r.post(
        "/envs/{env}/integrations/bachs/webhook",
        auth=MANAGE,
        tags=["integrations"],
        request_model=Webhook,
        summary="Connect Bachs's webhook: create the endpoint there, or paste its signing secret",
    )
    async def bachs_webhook(ctx: HttpContext, env: str, body: Webhook):
        """Connect the webhook: create the endpoint at Bachs, or store the signing secret you made there."""
        environment = await get_environment(env)
        try:
            if body.secret:
                await service.set_signing_secret(platform, environment, body.secret)
                result: dict[str, Any] = {
                    "status": "connected",
                    "url": service.hook_url(platform, environment, body.public_url),
                }
            else:
                result = await service.register_webhook(
                    platform, environment, public_url=body.public_url
                )
        except IntegrationError as exc:
            raise _problem(exc) from exc
        await audit(
            ctx,
            "integration.webhook",
            env=env,
            target=bachs.KEY,
            details={"status": result["status"]},
        )
        return {
            **result,
            "integration": await service.status(platform, environment, body.public_url),
        }

    @r.post(
        "/envs/{env}/integrations/bachs/key",
        auth=MANAGE,
        tags=["integrations"],
        request_model=Connect,
        summary="Replace the Bachs key (for example sandbox to live)",
    )
    async def bachs_key(ctx: HttpContext, env: str, body: Connect):
        """Check the new key with Bachs and, only if it is accepted, store it. Payments already started keep working: they are settled with whichever key is current."""
        environment = await get_environment(env)
        try:
            mode = await service.replace_key(platform, environment, body.api_key)
        except IntegrationError as exc:
            raise _problem(exc) from exc
        await audit(
            ctx,
            "integration.key_replaced",
            env=env,
            target=bachs.KEY,
            details={"mode": mode["mode"]},
        )
        return {"mode": mode["mode"], "integration": await service.status(platform, environment)}

    @r.put(
        "/envs/{env}/integrations/bachs/settings",
        auth=MANAGE,
        tags=["integrations"],
        request_model=Settings,
        summary="Change the project's rules for Bachs payments",
    )
    async def bachs_settings(ctx: HttpContext, env: str, body: Settings):
        """Limits, accepted currencies, allowed redirect hosts, checkout expiry, whether an email is required, and the project's own before-start flow. Anything left out stays as it was."""
        environment = await get_environment(env)
        try:
            saved = await service.save_settings(environment, body.model_dump(exclude_unset=True))
        except IntegrationError as exc:
            raise _problem(exc) from exc
        await audit(ctx, "integration.settings", env=env, target=bachs.KEY)
        return {"settings": saved}

    @r.post(
        "/envs/{env}/integrations/bachs/update",
        auth=MANAGE,
        tags=["integrations"],
        summary="Update the Bachs integration to the latest release",
    )
    async def bachs_update(ctx: HttpContext, env: str):
        """Applies the newer release to your tables, only when you ask. The status shows what it changes first; your rows are kept."""
        environment = await get_environment(env)
        try:
            result = await service.update(platform, environment)
        except IntegrationError as exc:
            raise _problem(exc) from exc
        await audit(
            ctx,
            "integration.updated",
            env=env,
            target=bachs.KEY,
            details={"version": result["version"]},
        )
        return result

    @r.post(
        "/envs/{env}/integrations/bachs/payments/{reference}/check",
        auth=MANAGE,
        tags=["integrations"],
        summary="Ask Bachs about one payment now",
    )
    async def bachs_check_payment(ctx: HttpContext, env: str, reference: str):
        """Settle one payment by asking Bachs, the same check that runs when its webhook arrives. A payment that is not Bachs's, or is already paid, is left as it is."""
        environment = await get_environment(env)
        try:
            return await service.check_payment(platform, environment, reference)
        except IntegrationError as exc:
            raise _problem(exc) from exc

    @r.post(
        "/envs/{env}/integrations/bachs/test-payment",
        auth=MANAGE,
        tags=["integrations"],
        request_model=TestPayment,
        summary="Start a real (sandbox, if the key is a sandbox key) payment to try the whole path",
    )
    async def bachs_test(ctx: HttpContext, env: str, body: TestPayment):
        """Start a payment through the built-in path, the way your app will, and return its checkout link. Your before-start flow, if you set one, is asked too."""
        environment = await get_environment(env)
        try:
            result = await service.test_payment(platform, environment, body.model_dump())
        except IntegrationError as exc:
            raise _problem(exc) from exc
        return created(result)

    # ── billing: refunds, subscriptions and payouts ──

    @r.post(
        "/envs/{env}/integrations/bachs/billing",
        auth=MANAGE,
        tags=["integrations"],
        summary="Turn on Bachs billing: refunds, subscriptions and payouts",
    )
    async def bachs_billing(ctx: HttpContext, env: str):
        """Brings the integration to the latest release, adds the subscriptions and payouts tables, and subscribes the webhook to the billing events. Nothing is removed and no row is changed."""
        environment = await get_environment(env)
        try:
            result = await service.enable_billing(platform, environment)
        except IntegrationError as exc:
            raise _problem(exc) from exc
        await audit(ctx, "integration.billing", env=env, target=bachs.KEY)
        return created({**result, "status": await service.status(platform, environment)})

    @r.post(
        "/envs/{env}/integrations/bachs/payments/{reference}/refund",
        auth=MANAGE,
        tags=["integrations"],
        request_model=Refund,
        summary="Refund a paid payment, in full or in part",
    )
    async def bachs_refund(ctx: HttpContext, env: str, reference: str, body: Refund):
        """One refund a payment. Bachs finishes it in the background; `bachs.refund.paid` or `bachs.refund.failed` tells your flows how it went."""
        environment = await get_environment(env)
        try:
            result = await service.refund_payment(
                platform, environment, reference, body.model_dump(exclude_unset=True)
            )
        except IntegrationError as exc:
            raise _problem(exc) from exc
        await audit(
            ctx, "integration.refund", env=env, target=bachs.KEY, details={"reference": reference}
        )
        return created(result)

    @r.get(
        "/envs/{env}/integrations/bachs/products",
        auth=MANAGE,
        tags=["integrations"],
        summary="The Bachs catalogue subscriptions are sold from",
    )
    async def bachs_products(ctx: HttpContext, env: str):
        environment = await get_environment(env)
        try:
            return await service.list_products(platform, environment)
        except IntegrationError as exc:
            raise _problem(exc) from exc

    @r.post(
        "/envs/{env}/integrations/bachs/products",
        auth=MANAGE,
        tags=["integrations"],
        request_model=NewProduct,
        summary="Create a product (a recurring one, with an interval, is a subscription plan)",
    )
    async def bachs_product_create(ctx: HttpContext, env: str, body: NewProduct):
        environment = await get_environment(env)
        try:
            result = await service.create_product(platform, environment, body.model_dump())
        except IntegrationError as exc:
            raise _problem(exc) from exc
        await audit(ctx, "integration.product", env=env, target=bachs.KEY)
        return created(result)

    @r.post(
        "/envs/{env}/integrations/bachs/products/{product_id}/archive",
        auth=MANAGE,
        tags=["integrations"],
        summary="Archive a product so it can no longer be sold",
    )
    async def bachs_product_archive(ctx: HttpContext, env: str, product_id: str):
        environment = await get_environment(env)
        try:
            return await service.archive_product(platform, environment, product_id)
        except IntegrationError as exc:
            raise _problem(exc) from exc

    @r.get(
        "/envs/{env}/integrations/bachs/balances",
        auth=MANAGE,
        tags=["integrations"],
        summary="What is in the Bachs balance, by currency",
    )
    async def bachs_balances(ctx: HttpContext, env: str):
        environment = await get_environment(env)
        try:
            return await service.get_balances(platform, environment)
        except IntegrationError as exc:
            raise _problem(exc) from exc

    @r.get(
        "/envs/{env}/integrations/bachs/payout-destinations",
        auth=MANAGE,
        tags=["integrations"],
        summary="The saved places money can be paid out to",
    )
    async def bachs_destinations(ctx: HttpContext, env: str):
        environment = await get_environment(env)
        try:
            return await service.list_destinations(platform, environment)
        except IntegrationError as exc:
            raise _problem(exc) from exc

    @r.get(
        "/envs/{env}/integrations/bachs/payouts",
        auth=MANAGE,
        tags=["integrations"],
        summary="Payouts sent from Pawabase",
    )
    async def bachs_payouts(ctx: HttpContext, env: str):
        environment = await get_environment(env)
        try:
            return await service.payouts(platform, environment)
        except IntegrationError as exc:
            raise _problem(exc) from exc

    @r.post(
        "/envs/{env}/integrations/bachs/payouts",
        auth=MANAGE,
        tags=["integrations"],
        request_model=Payout,
        summary="Send money out of the Bachs balance to a saved destination",
    )
    async def bachs_payout(ctx: HttpContext, env: str, body: Payout):
        """Money leaves your balance. Refused unless `allow_payouts` is on, and held to `max_payout_amount` when it is set."""
        environment = await get_environment(env)
        try:
            result = await service.send_payout(
                platform, environment, body.model_dump(exclude_unset=True), actor(ctx)
            )
        except IntegrationError as exc:
            raise _problem(exc) from exc
        await audit(
            ctx,
            "integration.payout",
            env=env,
            target=bachs.KEY,
            details={"amount": body.amount, "destination": body.destination},
        )
        return created(result)
