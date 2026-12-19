"""The gate's connection to kessi: resolving keys, verifying and exchanging tokens, reading named policies, all cached.

* An API key's answer is kept ``ttl`` seconds, a refusal ``NEGATIVE_TTL``. Concurrent requests with one key share one lookup. When kessi
  cannot be reached the last good answer is used for ``stale_ttl`` more seconds, so a kessi restart does not turn every client away.
* Revocations and policy changes arrive through Redis, looked at every ``POLL`` seconds, so neither waits for a cache to expire.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx
import jwt
from redis.asyncio import Redis
from vetto.engine import PolicyEngine, policy_from_definition

from gatekit.principal import Principal

logger = logging.getLogger("gatekit")

ISSUER = "pawabase:akountz"
AUDIENCE = "authenticated"
REVOKED_KEYS = "pawabase:revoked_keys"
POLICY_VERSION = "pawabase:policy_version"
NEGATIVE_TTL = 5.0
POLL = 2.0
LIMIT = 10_000
EXCHANGED = ("pbu_", "pbm_")


class KeyRejected(Exception):
    """The API key is not valid for this request. The message is safe to show."""


class TokenRejected(Exception):
    """The bearer token is not valid. ``code`` is ``token_expired``, ``invalid_token`` or ``invalid_credentials``."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class Unavailable(Exception):
    """kessi could not be reached and nothing usable is cached."""


@dataclass(slots=True)
class GateSettings:
    kessi_url: str
    service_key: str
    ttl: float = 30.0
    stale_ttl: float = 300.0
    trusted_proxies: str = "private"


class Kit:
    def __init__(self, settings: GateSettings, *, redis: Redis | None = None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.redis = redis
        self.http = httpx.AsyncClient(base_url=settings.kessi_url, timeout=10, transport=transport, headers={"apikey": settings.service_key})
        self._answers: dict[str, tuple[float, dict[str, Any]]] = {}
        self._inflight: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._keys: dict[str, Any] = {}
        self._tokens: dict[str, tuple[float, str]] = {}
        self._engines: dict[str, tuple[float, PolicyEngine]] = {}
        self._revoked: set[str] = set()
        self._version: str | None = None
        self._polled = 0.0

    async def close(self) -> None:
        await self.http.aclose()

    async def _poll(self) -> None:
        if self.redis is None or time.monotonic() - self._polled < POLL:
            return
        self._polled = time.monotonic()
        try:
            self._revoked = {v.decode() if isinstance(v, bytes) else v for v in await self.redis.smembers(REVOKED_KEYS)}
            version = await self.redis.get(POLICY_VERSION)
        except Exception as exc:  # noqa: BLE001 - Redis being away must not refuse every request
            logger.warning("could not read revocations: %s", exc)
            return
        if version != self._version:
            self._version = version
            self._engines.clear()

    # ── API keys ────────────────────────────────────────────────────────────────

    async def resolve(self, raw: str, env: str | None) -> dict[str, Any]:
        """What *raw* allows in the environment the request names. Raises :class:`KeyRejected` or :class:`Unavailable`."""
        await self._poll()
        key = hashlib.sha256(f"{env or ''}:{raw}".encode()).hexdigest()
        now = time.monotonic()
        held = self._answers.get(key)
        if held is None or held[0] <= now:
            held = (0.0, await self._shared_lookup(key, raw, env, held[1] if held else None))
        info = held[1]
        if rejected := info.get("rejected"):
            raise KeyRejected(rejected)
        if info.get("key_id") in self._revoked:
            raise KeyRejected("invalid API key")
        return info

    async def _shared_lookup(self, key: str, raw: str, env: str | None, last: dict[str, Any] | None) -> dict[str, Any]:
        pending = self._inflight.get(key)
        if pending is not None:
            return await asyncio.shield(pending)
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._inflight[key] = future
        try:
            info = await self._lookup(key, raw, env, last)
        except BaseException as exc:
            future.set_exception(exc)
            future.exception()
            raise
        else:
            future.set_result(info)
            return info
        finally:
            self._inflight.pop(key, None)

    async def _lookup(self, key: str, raw: str, env: str | None, last: dict[str, Any] | None) -> dict[str, Any]:
        now = time.monotonic()
        try:
            reply = await self.http.post("/internal/v1/keys/resolve", json={"key": raw, "env": env})
            if reply.status_code == 422:  # not shaped like a key at all
                info: dict[str, Any] = {"rejected": "invalid API key"}
            elif reply.status_code == 401:
                body = reply.json()
                if isinstance(body, dict):  # kessi refused this service's own key, not the caller's
                    raise Unavailable("kessi refused this service's key")
                info = {"rejected": str(body)}
            else:
                reply.raise_for_status()
                info = reply.json() | {"resolved_at": now}
        except (httpx.HTTPError, ValueError, Unavailable) as exc:
            if last is not None and not last.get("rejected") and now - last.get("resolved_at", 0.0) < self.settings.ttl + self.settings.stale_ttl:
                logger.warning("key lookup failed; using the last answer: %s", exc)
                return last
            raise Unavailable(str(exc)) from exc
        if len(self._answers) >= LIMIT:
            self._answers.clear()
        self._answers[key] = (now + (NEGATIVE_TTL if info.get("rejected") else self.settings.ttl), info)
        return info

    # ── tokens ──────────────────────────────────────────────────────────────────

    async def principal(self, token: str, env: str, ip: str | None = None) -> Principal:
        """The person or machine *token* stands for. A personal or machine key is exchanged for a short-lived token first."""
        if token.startswith(EXCHANGED):
            token = await self._exchange(token, env, ip)
        try:
            kid = jwt.get_unverified_header(token).get("kid")
            key = await self._public_key(str(kid or ""))
            claims = jwt.decode(token, key, algorithms=["EdDSA"], audience=AUDIENCE, issuer=ISSUER, leeway=5)
        except jwt.ExpiredSignatureError as exc:
            raise TokenRejected("token_expired", "The access token has expired; refresh it.") from exc
        except jwt.PyJWTError as exc:
            raise TokenRejected("invalid_token", "The access token isn't valid.") from exc
        if claims.get("typ") != "access" or claims.get("env") != env:
            raise TokenRejected("invalid_token", "The access token isn't valid.")
        return Principal("user", claims)

    async def _public_key(self, kid: str) -> Any:
        if kid not in self._keys:
            try:
                reply = await self.http.get("/.well-known/jwks.json")
                reply.raise_for_status()
                self._keys = {k["kid"]: jwt.PyJWK(k).key for k in reply.json()["keys"]}
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                raise Unavailable(str(exc)) from exc
        if kid not in self._keys:
            raise jwt.InvalidKeyError("unknown signing key")
        return self._keys[kid]

    async def _exchange(self, raw: str, env: str, ip: str | None) -> str:
        key = hashlib.sha256(f"{env}:{raw}".encode()).hexdigest()
        held = self._tokens.get(key)
        if held is not None and held[0] > time.monotonic():
            return held[1]
        try:
            reply = await self.http.post("/internal/v1/tokens/exchange", json={"token": raw, "env": env, "ip": ip})
            if reply.status_code == 401:
                body = reply.json()
                if isinstance(body, dict):
                    raise Unavailable("kessi refused this service's key")
                raise TokenRejected("invalid_credentials", str(body))
            reply.raise_for_status()
        except (httpx.HTTPError, ValueError) as exc:
            raise Unavailable(str(exc)) from exc
        token = reply.json()["access_token"]
        if len(self._tokens) >= LIMIT:
            self._tokens.clear()
        # Kept briefly: a revoked personal or machine key stops working within this time.
        self._tokens[key] = (time.monotonic() + self.settings.ttl, token)
        return token

    # ── policies ────────────────────────────────────────────────────────────────

    async def engine(self, env: str) -> PolicyEngine:
        """The environment's policy engine, holding its named policies. Raises :class:`Unavailable` when they were never read."""
        await self._poll()
        held = self._engines.get(env)
        now = time.monotonic()
        if held is not None and held[0] > now:
            return held[1]
        try:
            reply = await self.http.get("/access/v1/policies", params={"env": env})
            reply.raise_for_status()
            rows = reply.json()["data"]
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            if held is not None:
                logger.warning("could not refresh policies; using the last ones: %s", exc)
                return held[1]
            raise Unavailable(str(exc)) from exc
        engine = PolicyEngine({row["name"]: policy_from_definition(row["name"], row) for row in rows})
        self._engines[env] = (now + self.settings.ttl, engine)
        return engine


def decode_event(fields: dict[str, Any]) -> dict[str, Any]:
    """One entry of the stream ``pawabase:events`` as its CloudEvent."""
    raw = fields.get("event") or fields.get(b"event")
    return json.loads(raw)
