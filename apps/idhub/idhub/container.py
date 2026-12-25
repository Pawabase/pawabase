"""Everything identity modules share, built once per app and handed to them explicitly.

Nothing here is a module-level global: tests build their own :class:`Idhub` with a fake mail transport and in-memory events.
"""

from __future__ import annotations

from typing import Any

import httpx
from redis.asyncio import Redis
from sillo import HttpContext

from idhub.control.settings import plan
from idhub.control.settings.config import AuthConfig, ConfigCache
from idhub.control.settings.models import InstanceSettings
from idhub.identity.emails.mailer import Mailer
from idhub.platform.crypto.box import Keys
from idhub.platform.crypto.passwords import Hasher
from idhub.platform.events import Events
from idhub.platform.control import Control
from idhub.platform.ratelimit import Limiter, limited
from idhub.platform.secrets import Secrets
from idhub.security.signing.service import ISSUER, Signer
from idhub.settings import Settings

STATE_KEY = "idhub"


class Idhub:
    def __init__(
        self,
        settings: Settings,
        *,
        redis: Redis | None = None,
        mail_transport: httpx.AsyncBaseTransport | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.redis = redis if redis is not None else (Redis.from_url(settings.redis_url, decode_responses=True) if settings.redis_url else None)
        self.keys = Keys(settings.secret)
        self.signer = Signer(self.keys.signing_box, ISSUER)
        self.events = Events(self.redis)
        self.mail = Mailer(settings, self.keys.box, http=mail_transport)
        self.hasher = Hasher(settings.hash_workers, settings.hash_wait_seconds, settings.hash_rounds)
        InstanceSettings.starts_with = {} if settings.signup_enabled else {"signup_enabled": False}
        self.configs = ConfigCache(settings.public_url, settings.config_ttl, plan.held)
        self.limiter = Limiter(self.redis)
        #: control keeps instance secrets.
        self.secrets = Secrets(self.keys.box, settings.control_url, settings.control_key, transport=http_transport)
        self.control = Control(settings.control_url, settings.control_key, transport=http_transport)
        #: Outbound calls to identity providers, breach checks and other services. Tests swap the transport.
        self.http_transport = http_transport

    def http(self, **kwargs: Any) -> httpx.AsyncClient:
        kwargs.setdefault("transport", self.http_transport)
        kwargs.setdefault("timeout", 10)
        return httpx.AsyncClient(**kwargs)

    async def config(self) -> AuthConfig:
        return await self.configs.load()

    def max_users(self, config: AuthConfig) -> int:
        return config.allowance("max_users") or self.settings.max_users

    async def emit(self, name: str, payload: dict[str, Any], *, actor: str | None = None) -> None:
        await self.events.emit(name, payload, actor=actor)

    async def close(self) -> None:
        self.hasher.close()
        if self.redis is not None:
            await self.redis.aclose()


def idhub_of(ctx: HttpContext) -> Idhub:
    return ctx.base_app.state[STATE_KEY]


def route_limit(namespace: str, limit: int, window: int):
    """Route middleware: at most *limit* requests per *window* seconds from one address, counted under *namespace*."""
    return limited(lambda ctx: idhub_of(ctx).limiter, namespace, limit, window)
