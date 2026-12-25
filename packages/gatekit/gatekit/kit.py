"""The gate's view of identity: resolving keys, verifying and exchanging tokens, reading named policies, all cached. Policies, signing keys and
stored keys are read from the project's database (``meta``) when the service gives its URL; idhub is asked only to make a token for a personal or
machine key, and as the fallback.

* An API key's answer is kept ``ttl`` seconds, a refusal ``NEGATIVE_TTL``. Concurrent requests with one key share one lookup. When idhub
  cannot be reached the last good answer is used for ``stale_ttl`` more seconds, so a idhub restart does not turn every client away.
* The signature of a project's own key, and of a person's token, is checked once and the claims kept for ``CHECKED_TTL`` seconds, never past their
  expiry. Whether the key was revoked is asked every time.
* Revocations and policy changes arrive through Redis, looked at every ``POLL`` seconds, so neither waits for a cache to expire.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from redis.asyncio import Redis
from sillo.auth.apikey import hash_api_key
from gatekit.policy.engine import PolicyEngine, policy_from_definition

from gatekit.direct import directory_for, as_json
from gatekit.principal import Principal

logger = logging.getLogger("gatekit")

ISSUER = "pawabase:akountz"
AUDIENCE = "authenticated"
REVOKED_KEYS = "pawabase:revoked_keys"
POLICY_VERSION = "pawabase:policy_version"
NEGATIVE_TTL = 5.0
POLL = 2.0
LIMIT = 10_000
CHECKED_TTL = 60.0
LEEWAY = 5
EXCHANGED = ("pbu_", "pbm_")


class KeyRejected(Exception):
    """The API key is not valid for this request. The message is safe to show."""


class TokenRejected(Exception):
    """The bearer token is not valid. ``code`` is ``token_expired``, ``invalid_token`` or ``invalid_credentials``."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class Unavailable(Exception):
    """idhub could not be reached and nothing usable is cached."""


@dataclass(slots=True)
class GateSettings:
    idhub_url: str
    service_key: str
    #: The service's own database. When set, policies, signing keys and API keys are read from it (``meta``), and idhub is asked only for what
    #: has to be made (a token for a personal or machine key), or when the database cannot answer.
    database_url: str = ""
    project_ref: str = field(default_factory=lambda: os.environ.get("PROJECT_REF", ""))
    ttl: float = 30.0
    stale_ttl: float = 300.0
    trusted_proxies: str = "private"
    #: ``kid:public key`` entries (comma-separated) of the Ed25519 pairs that sign this project's API keys. Cloud holds the private halves; a key
    #: signed by one of them is checked here with no lookup. Taken from ``EDGE_PUBLIC_KEYS`` unless given.
    public_keys: str = field(default_factory=lambda: os.environ.get("EDGE_PUBLIC_KEYS", ""))


def _signers(entries: str) -> dict[str, Ed25519PublicKey]:
    found: dict[str, Ed25519PublicKey] = {}
    for entry in (e.strip() for e in entries.split(",")):
        if not entry:
            continue
        kid, _, raw = entry.rpartition(":")
        found[kid] = Ed25519PublicKey.from_public_bytes(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    return found


class Kit:
    def __init__(self, settings: GateSettings, *, redis: Redis | None = None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.redis = redis
        self.http = httpx.AsyncClient(base_url=settings.idhub_url, timeout=10, transport=transport, headers={"apikey": settings.service_key})
        self._answers: dict[str, tuple[float, dict[str, Any]]] = {}
        self._inflight: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._keys: dict[str, Any] = {}
        self._checked: dict[str, tuple[float, dict[str, Any]]] = {}
        self._tokens: dict[str, tuple[float, str]] = {}
        self._engine: tuple[float, PolicyEngine] | None = None
        self._revoked: set[str] = set()
        self._version: str | None = None
        self._polled = 0.0
        self._signers = _signers(settings.public_keys)
        self.directory = directory_for(settings.database_url) if settings.database_url else None

    async def close(self) -> None:
        await self.http.aclose()
        if self.directory is not None:
            await self.directory.close()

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
            self._engine = None

    # ── API keys ────────────────────────────────────────────────────────────────

    async def resolve(self, raw: str) -> dict[str, Any]:
        """What *raw* allows. Raises :class:`KeyRejected` or :class:`Unavailable`."""
        await self._poll()
        if self._signers and raw.count(".") == 2:
            info = self._signed(raw)
            if info.get("key_id") in self._revoked:
                raise KeyRejected("invalid API key")
            return info
        key = hashlib.sha256(raw.encode()).hexdigest()
        now = time.monotonic()
        held = self._answers.get(key)
        if held is None or held[0] <= now:
            held = (0.0, await self._shared_lookup(key, raw, held[1] if held else None))
        info = held[1]
        if rejected := info.get("rejected"):
            raise KeyRejected(rejected)
        if info.get("key_id") in self._revoked:
            raise KeyRejected("invalid API key")
        return info

    def _signed(self, raw: str) -> dict[str, Any]:
        """What a key signed by the project's own key pair allows. Nothing is looked up: the signature, dates and role are the whole answer."""
        if (held := self._remembered(raw)) is not None:
            return held
        try:
            signer = self._signers[str(jwt.get_unverified_header(raw).get("kid") or "")]
            claims = jwt.decode(raw, signer, algorithms=["EdDSA"], options={"verify_aud": False, "verify_iss": False, "require": ["exp"]}, leeway=LEEWAY)
        except (KeyError, jwt.PyJWTError) as exc:
            raise KeyRejected("invalid API key") from exc
        role = claims.get("role")
        if role not in ("anon", "authenticated", "service_role"):
            raise KeyRejected("invalid API key")
        return self._remember(raw, claims["exp"], {
            "project_ref": "", "role": "service" if role == "service_role" else "anon", "scopes": list(claims.get("scopes") or []),
            "allowed_ips": [], "allowed_routes": [], "key_id": str(claims.get("jti") or ""), "cors_origins": [], "ip_allowlist": [],
            "maintenance": {}, "expires_at": None,
        })

    def _remembered(self, raw: str) -> dict[str, Any] | None:
        """What a signed text was found to say, when that was a moment ago and it has not expired since."""
        held = self._checked.get(hashlib.sha256(raw.encode()).hexdigest())
        return held[1] if held is not None and held[0] > time.time() else None

    def _remember(self, raw: str, expires: Any, found: dict[str, Any]) -> dict[str, Any]:
        if len(self._checked) >= LIMIT:
            self._checked.clear()
        self._checked[hashlib.sha256(raw.encode()).hexdigest()] = (min(time.time() + CHECKED_TTL, float(expires) + LEEWAY), found)
        return found

    async def _shared_lookup(self, key: str, raw: str, last: dict[str, Any] | None) -> dict[str, Any]:
        pending = self._inflight.get(key)
        if pending is not None:
            return await asyncio.shield(pending)
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._inflight[key] = future
        try:
            info = await self._lookup(key, raw, last)
        except BaseException as exc:
            future.set_exception(exc)
            future.exception()
            raise
        else:
            future.set_result(info)
            return info
        finally:
            self._inflight.pop(key, None)

    async def _lookup(self, key: str, raw: str, last: dict[str, Any] | None) -> dict[str, Any]:
        now = time.monotonic()
        if self.directory is not None:
            try:
                info = await self._stored(raw) | {"resolved_at": now}
            except Exception as exc:  # noqa: BLE001 - the database could not answer: idhub can
                logger.warning("could not read the key from the database; asking idhub: %s", exc)
            else:
                if len(self._answers) >= LIMIT:
                    self._answers.clear()
                self._answers[key] = (now + (NEGATIVE_TTL if info.get("rejected") else self.settings.ttl), info)
                return info
        try:
            reply = await self.http.post("/internal/v1/keys/resolve", json={"key": raw})
            if reply.status_code == 422:  # not shaped like a key at all
                info: dict[str, Any] = {"rejected": "invalid API key"}
            elif reply.status_code == 401:
                body = reply.json()
                if isinstance(body, dict):  # idhub refused this service's own key, not the caller's
                    raise Unavailable("idhub refused this service's key")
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

    async def _stored(self, raw: str) -> dict[str, Any]:
        """What a stored key allows, answered from the database the way idhub answers it."""
        found = await self.directory.api_key(hash_api_key(raw))
        row = found["key"] if found else None
        if row is None or row["revoked_at"] is not None or (row["expires_at"] is not None and row["expires_at"] <= datetime.now(UTC)):
            return {"rejected": "invalid API key"}
        rules = found["rules"]
        return {
            "project_ref": self.settings.project_ref, "role": "service" if row["role"] == "secret" else "anon", "scopes": as_json(row["scopes"]) or [],
            "allowed_ips": as_json(row["allowed_ips"]) or [], "allowed_routes": as_json(row["allowed_routes"]) or [], "key_id": str(row["id"]),
            "cors_origins": rules.get("cors_origins") or [], "ip_allowlist": rules.get("ip_allowlist") or [], "maintenance": rules.get("maintenance") or {},
            "expires_at": row["expires_at"].isoformat() if row["expires_at"] else None,
        }

    # ── tokens ──────────────────────────────────────────────────────────────────

    async def principal(self, token: str, ip: str | None = None) -> Principal:
        """The person or machine *token* stands for. A personal or machine key is exchanged for a short-lived token first."""
        if token.startswith(EXCHANGED):
            token = await self._exchange(token, ip)
        if (held := self._remembered("token " + token)) is not None:
            return Principal("user", dict(held))
        try:
            kid = jwt.get_unverified_header(token).get("kid")
            key = await self._public_key(str(kid or ""))
            claims = jwt.decode(token, key, algorithms=["EdDSA"], audience=AUDIENCE, issuer=ISSUER, leeway=LEEWAY)
        except jwt.ExpiredSignatureError as exc:
            raise TokenRejected("token_expired", "The access token has expired; refresh it.") from exc
        except jwt.PyJWTError as exc:
            raise TokenRejected("invalid_token", "The access token isn't valid.") from exc
        if claims.get("typ") != "access":
            raise TokenRejected("invalid_token", "The access token isn't valid.")
        if "exp" in claims:
            self._remember("token " + token, claims["exp"], claims)
        return Principal("user", dict(claims))

    async def _public_key(self, kid: str) -> Any:
        if kid not in self._keys and self.directory is not None:
            try:
                if (jwk := await self.directory.public_key(kid)) is not None:
                    self._keys[kid] = jwt.PyJWK(jwk).key
            except Exception as exc:  # noqa: BLE001 - the database could not answer: idhub can
                logger.warning("could not read the signing key from the database; asking idhub: %s", exc)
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

    async def _exchange(self, raw: str, ip: str | None) -> str:
        key = hashlib.sha256(raw.encode()).hexdigest()
        held = self._tokens.get(key)
        if held is not None and held[0] > time.monotonic():
            return held[1]
        try:
            reply = await self.http.post("/internal/v1/tokens/exchange", json={"token": raw, "ip": ip})
            if reply.status_code == 401:
                body = reply.json()
                if isinstance(body, dict):
                    raise Unavailable("idhub refused this service's key")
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

    async def engine(self) -> PolicyEngine:
        """The policy engine, holding the named policies. Raises :class:`Unavailable` when they were never read."""
        await self._poll()
        held = self._engine
        now = time.monotonic()
        if held is not None and held[0] > now:
            return held[1]
        try:
            rows = None
            if self.directory is not None:
                try:
                    rows = await self.directory.policies()
                except Exception as exc:  # noqa: BLE001 - the database could not answer: idhub can
                    logger.warning("could not read the policies from the database; asking idhub: %s", exc)
            if rows is None:
                reply = await self.http.get("/access/v1/policies")
                reply.raise_for_status()
                rows = reply.json()["data"]
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            if held is not None:
                logger.warning("could not refresh policies; using the last ones: %s", exc)
                return held[1]
            raise Unavailable(str(exc)) from exc
        engine = PolicyEngine({row["name"]: policy_from_definition(row["name"], row) for row in rows})
        self._engine = (now + self.settings.ttl, engine)
        return engine


def decode_event(fields: dict[str, Any]) -> dict[str, Any]:
    """One entry of the stream ``pawabase:events`` as its CloudEvent."""
    raw = fields.get("event") or fields.get(b"event")
    return json.loads(raw)
