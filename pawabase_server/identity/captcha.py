"""Bot protection for sign-up and sign-in.

An environment chooses a **provider** (Pawabase's own proof of work, or Cloudflare Turnstile, hCaptcha, Google reCAPTCHA) and a **mode**:

``always``
    Every protected request must carry a solved check.
``adaptive``
    Nobody is asked until their requests look like an attack. A risk score is worked out per request from what this address and this
    account have been doing (failures, how many different accounts one address tries, how many accounts it creates, obvious
    automation); past ``challenge_score`` a check is required, past ``block_score`` the address is refused for a while.

What makes it safe to switch on:

- **A check never costs a real person more than once.** A solved check earns a short *clearance* (signed, tied to the browser, with a
  limited number of uses) that the next requests present instead.
- **A provider outage does not lock everyone out.** After repeated failures to reach the provider the circuit opens, and the
  environment's ``fail_mode`` decides: let people through (``open``), refuse (``closed``), or fall back to the built-in proof of work
  (``fallback``), which needs no third party.
- **Tokens cannot be replayed**, are bound to the action they were solved for, and (when ``hostnames`` is set) to your sites.
- **Servers are never asked.** A secret key, or an address in ``trusted_ips``, skips it.

The route guard is :class:`CaptchaGuard`, a middleware put on each protected route. It reads the token (``x-captcha-token`` header or a
``captcha_token`` field in the JSON body), decides, and afterwards learns from how the request ended, so the handlers stay unaware.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import secrets
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
from sillo import json as json_response
from sillo.exceptions import HTTPException
from sillo.helpers.signing import BadSignature, SignatureExpired
from sillo.middleware.base import BaseMiddleware

from pawabase_server.core import redis as shared_redis
from pawabase_server.core.context import SCOPE_KEY, PlatformContext
from pawabase_server.core.namespace import scoped
from pawabase_server.core.telemetry import note
from pawabase_server.core.tokens import derive_env_secret
from pawabase_server.identity.clientinfo import client_info
from pawabase_server.identity.environment import AuthConfig, load_config
from pawabase_server.identity.sessions import log_event

logger = logging.getLogger("pawabase.captcha")

#: What can be protected. ``signin`` is the password grant only: refreshing a session, finishing a second factor and machines are never asked.
ACTIONS = ("signup", "signin", "magic_link", "email_code", "recover", "verify_resend", "anonymous")
PROVIDERS = ("pawabase", "turnstile", "hcaptcha", "recaptcha")
MODES = ("off", "adaptive", "always")
ACTION_MODES = ("inherit", "off", "adaptive", "always")
FAIL_MODES = ("open", "closed", "fallback")

VERIFY_URLS = {
    "turnstile": "https://challenges.cloudflare.com/turnstile/v0/siteverify",
    "hcaptcha": "https://api.hcaptcha.com/siteverify",
    "recaptcha": "https://www.google.com/recaptcha/api/siteverify",
}
#: Provider error codes that mean the environment's keys are wrong, not that the visitor failed.
MISCONFIGURED = {
    "invalid-input-secret",
    "missing-input-secret",
    "sitekey-secret-mismatch",
    "invalid-keys",
    "secret-key-invalid",
}

TOKEN_HEADER = "x-captcha-token"
CLEARANCE_HEADER = "x-captcha-clearance"
#: A solved check is good for this long, whatever the provider says.
MAX_TOKEN_AGE = 300
#: Reaching the provider: one quick retry, then give up. A sign-in must not hang on someone else's outage.
VERIFY_TIMEOUT = 4.0
#: Failures to reach the provider, within ``OUTAGE_WINDOW`` seconds, that open the circuit for ``OUTAGE_COOLDOWN`` seconds.
OUTAGE_THRESHOLD = 3
OUTAGE_WINDOW = 60
OUTAGE_COOLDOWN = 60
#: How many requests one clearance covers.
CLEARANCE_USES = 25
POW_PREFIX = "pow1"
#: What the widget hands a form after a check is solved: a signed, single-use pass the form's own backend verifies.
PASS_PREFIX = "pbc1"
#: Seconds a pass is good for once issued. A form is usually submitted within seconds of the check; this leaves room for typing.
PASS_TTL = 300
#: A form's own action: lowercase letters, digits, ``_`` and ``-``, up to 32 (the most Turnstile accepts).
FORM_ACTION = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
#: Under which name a form's checks are counted beside the auth actions.
FORMS = "forms"
POW_TTL = 300
POW_MIN_BITS = 10
POW_MAX_BITS = 26
#: Extra difficulty the riskiest request gets on top of the environment's base.
POW_RISK_BITS = 6

#: Tests substitute an ``httpx`` transport for the providers here.
CAPTCHA_TRANSPORT: Any = None

#: User agents that say outright they are a script. Not proof of an attack, only one signal among several.
AUTOMATION = re.compile(
    r"curl/|wget/|python-requests|python-httpx|aiohttp|go-http-client|okhttp|java/|libwww|scrapy|headlesschrome|phantomjs|httpclient|node-fetch|axios/",
    re.I,
)

DEFAULTS: dict[str, Any] = {
    "mode": "off",
    "provider": "pawabase",
    "site_key": "",
    "secret_key": "",
    #: reCAPTCHA only: ``v2`` (a checkbox) or ``v3`` (a score, no interaction).
    "recaptcha_version": "v3",
    #: The lowest score accepted from a provider that scores (reCAPTCHA v3, hCaptcha Enterprise). 0 to 1.
    "min_score": 0.5,
    "actions": {},
    #: The sites a solved check may come from. Empty accepts any.
    "hostnames": [],
    "fail_mode": "fallback",
    "trusted_ips": [],
    #: Minutes a solved check keeps a browser clear. 0 asks every time.
    "clearance_minutes": 30,
    #: Proof of work: leading zero bits required at no risk. Each bit doubles the work.
    "difficulty": 16,
    #: Adaptive mode: the risk score (0 to 100) at which a check is required, and at which the address is refused.
    "challenge_score": 35,
    "block_score": 90,
    "block_minutes": 15,
    #: Minutes over which behaviour is counted.
    "window_minutes": 10,
}
_INT_RANGES = {
    "clearance_minutes": (0, 1440),
    "difficulty": (POW_MIN_BITS, 22),
    "challenge_score": (1, 100),
    "block_score": (1, 101),  # 101 never blocks
    "block_minutes": (1, 1440),
    "window_minutes": (1, 120),
}
_HOSTNAME = re.compile(
    r"^(\*\.)?[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$"
)
_SECRET_REF = re.compile(r"^secret://[A-Z][A-Z0-9_]*$")


# ── configuration ────────────────────────────────────────────────────────────


def clean(raw: Any, *, strict: bool = False) -> dict[str, Any]:
    """The captcha settings that may be stored. ``strict`` raises ``ValueError`` listing every problem; otherwise bad values are dropped."""
    source = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {}
    problems: list[str] = []

    def choice(key: str, allowed: tuple[str, ...]) -> None:
        if key in source:
            if source[key] in allowed:
                out[key] = source[key]
            else:
                problems.append(f"captcha.{key} must be one of {', '.join(allowed)}")

    choice("mode", MODES)
    choice("provider", PROVIDERS)
    choice("fail_mode", FAIL_MODES)
    choice("recaptcha_version", ("v2", "v3"))
    for key, (low, high) in _INT_RANGES.items():
        if key in source:
            value = source[key]
            if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high:
                out[key] = value
            else:
                problems.append(f"captcha.{key} must be a whole number from {low} to {high}")
    if "min_score" in source:
        value = source["min_score"]
        if isinstance(value, int | float) and not isinstance(value, bool) and 0 <= value <= 1:
            out["min_score"] = float(value)
        else:
            problems.append("captcha.min_score must be a number from 0 to 1")
    for key in ("site_key", "secret_key"):
        if key in source:
            value = source[key]
            if isinstance(value, str) and len(value) <= 512:
                out[key] = value.strip()
            else:
                problems.append(f"captcha.{key} must be text")
    if "actions" in source:
        actions = source["actions"]
        if isinstance(actions, dict):
            kept = {}
            for name, mode in actions.items():
                if name not in ACTIONS:
                    problems.append(
                        f"captcha.actions.{name} is not an action ({', '.join(ACTIONS)})"
                    )
                elif mode not in ACTION_MODES:
                    problems.append(
                        f"captcha.actions.{name} must be one of {', '.join(ACTION_MODES)}"
                    )
                elif mode != "inherit":
                    kept[name] = mode
            out["actions"] = kept
        else:
            problems.append("captcha.actions must be an object")
    if "hostnames" in source:
        names = source["hostnames"]
        if isinstance(names, list) and all(isinstance(n, str) for n in names) and len(names) <= 50:
            kept_names = []
            for name in (n.strip().lower() for n in names):
                if not name:
                    continue
                if _HOSTNAME.fullmatch(name):
                    kept_names.append(name)
                else:
                    problems.append(
                        f"captcha.hostnames: {name!r} is not a hostname (example.com, or *.example.com)"
                    )
            out["hostnames"] = kept_names
        else:
            problems.append("captcha.hostnames must be a list of up to 50 hostnames")
    if "trusted_ips" in source:
        nets = source["trusted_ips"]
        if isinstance(nets, list) and all(isinstance(n, str) for n in nets) and len(nets) <= 100:
            kept_nets = []
            for net in (n.strip() for n in nets):
                if not net:
                    continue
                try:
                    kept_nets.append(str(ipaddress.ip_network(net, strict=False)))
                except ValueError:
                    problems.append(
                        f"captcha.trusted_ips: {net!r} is not an address or a range (203.0.113.7, 10.0.0.0/8)"
                    )
            out["trusted_ips"] = kept_nets
        else:
            problems.append("captcha.trusted_ips must be a list of up to 100 addresses or ranges")
    for key in source:
        if key not in DEFAULTS:
            problems.append(f"captcha.{key} is not a setting")

    merged = {**DEFAULTS, **out}
    if merged["mode"] != "off" and merged["provider"] != "pawabase":
        if not merged["site_key"]:
            problems.append(f"captcha.site_key is needed for {merged['provider']}")
        if not merged["secret_key"]:
            problems.append(f"captcha.secret_key is needed for {merged['provider']}")
    if merged["block_score"] <= merged["challenge_score"]:
        problems.append("captcha.block_score must be higher than captcha.challenge_score")
    if strict and problems:
        raise ValueError("; ".join(problems))
    return out


def resolved(raw: Any) -> dict[str, Any]:
    """The settings with defaults filled in."""
    return {**DEFAULTS, **clean(raw)}


def is_secret_reference(value: Any) -> bool:
    return isinstance(value, str) and bool(_SECRET_REF.fullmatch(value))


def action_mode(conf: dict[str, Any], action: str) -> str:
    """How one action is protected: its own setting, else the environment's mode. Off when the environment's mode is off."""
    if conf["mode"] == "off":
        return "off"
    return conf["actions"].get(action) or conf["mode"]


def is_action(name: Any) -> bool:
    """An auth action, or the name of one of the application's own forms."""
    return isinstance(name, str) and (name in ACTIONS or bool(FORM_ACTION.fullmatch(name)))


def is_form(action: str) -> bool:
    return action not in ACTIONS


def form_mode(conf: dict[str, Any]) -> str:
    """How a form's widget checks. Forms are always checked (a form that asked for a widget wants one); ``adaptive`` keeps the work
    near zero until the visitor looks risky."""
    return "adaptive" if conf["mode"] == "adaptive" else "always"


def provider_action(provider: str, action: str) -> str:
    """The action as a provider accepts it: reCAPTCHA allows only letters, digits, ``/`` and ``_``."""
    return re.sub(r"[^A-Za-z0-9/_]", "_", action) if provider == "recaptcha" else action


def public_view(conf: dict[str, Any]) -> dict[str, Any]:
    """What a sign-in page needs to know. Never the secret."""
    enabled = conf["mode"] != "off"
    return {
        "enabled": enabled,
        "provider": conf["provider"] if enabled else None,
        "site_key": conf["site_key"] if enabled and conf["provider"] != "pawabase" else None,
        "mode": conf["mode"],
        **(
            {"recaptcha_version": conf["recaptcha_version"]}
            if enabled and conf["provider"] == "recaptcha"
            else {}
        ),
        "actions": {action: action_mode(conf, action) for action in ACTIONS},
    }


# ── counters ─────────────────────────────────────────────────────────────────


class Store:
    """Short-lived counters shared by every server process: Redis when the runtime has one, this process's memory otherwise.

    Nothing here may break a sign-in: a Redis error falls back to memory for that call.
    """

    def __init__(self, redis_url: str = "", client: Any = None) -> None:
        self._redis = client or (
            shared_redis.client(redis_url, decode_responses=True) if redis_url else None
        )
        self._memory: dict[str, tuple[float, Any]] = {}

    @staticmethod
    def _key(name: str) -> str:
        return scoped(f"akz:captcha:{name}")

    def _live(self, key: str) -> Any:
        hit = self._memory.get(key)
        if hit is None:
            return None
        if hit[0] < time.time():
            self._memory.pop(key, None)
            return None
        return hit[1]

    def _sweep(self) -> None:
        if len(self._memory) > 20_000:
            now = time.time()
            for key in [k for k, (until, _) in self._memory.items() if until < now]:
                self._memory.pop(key, None)

    async def incr(self, name: str, ttl: int, by: int = 1) -> int:
        """Add to a counter that forgets itself ``ttl`` seconds after it was first touched."""
        key = self._key(name)
        if self._redis is not None:
            try:
                pipe = self._redis.pipeline()
                pipe.incrby(key, by)
                pipe.expire(key, ttl, nx=True)
                return int((await pipe.execute())[0])
            except Exception:
                logger.debug(
                    "captcha counters: redis unavailable, counting in memory", exc_info=True
                )
        current = self._live(key)
        until = self._memory[key][0] if current is not None else time.time() + ttl
        self._memory[key] = (until, int(current or 0) + by)
        self._sweep()
        return self._memory[key][1]

    async def get(self, name: str) -> int:
        key = self._key(name)
        if self._redis is not None:
            try:
                return int(await self._redis.get(key) or 0)
            except Exception:
                logger.debug("captcha counters: redis unavailable", exc_info=True)
        return int(self._live(key) or 0)

    async def many(self, names: list[str]) -> list[int]:
        if not names:
            return []
        if self._redis is not None:
            try:
                return [int(v or 0) for v in await self._redis.mget([self._key(n) for n in names])]
            except Exception:
                logger.debug("captcha counters: redis unavailable", exc_info=True)
        return [int(self._live(self._key(n)) or 0) for n in names]

    async def distinct(self, name: str, member: str, ttl: int) -> int:
        """Note ``member`` and return about how many different ones have been seen."""
        key = self._key(name)
        if self._redis is not None:
            try:
                pipe = self._redis.pipeline()
                pipe.pfadd(key, member)
                pipe.expire(key, ttl, nx=True)
                pipe.pfcount(key)
                return int((await pipe.execute())[2])
            except Exception:
                logger.debug("captcha counters: redis unavailable", exc_info=True)
        seen = self._live(key)
        until = self._memory[key][0] if seen is not None else time.time() + ttl
        seen = set(seen or ())
        if len(seen) < 1000:
            seen.add(member)
        self._memory[key] = (until, seen)
        return len(seen)

    async def count_distinct(self, name: str) -> int:
        key = self._key(name)
        if self._redis is not None:
            try:
                return int(await self._redis.pfcount(key))
            except Exception:
                logger.debug("captcha counters: redis unavailable", exc_info=True)
        return len(self._live(key) or ())

    async def once(self, name: str, ttl: int) -> bool:
        """True the first time a name is seen within ``ttl`` seconds: how a token is spent, and how a log line is limited."""
        key = self._key(name)
        if self._redis is not None:
            try:
                return bool(await self._redis.set(key, "1", nx=True, ex=ttl))
            except Exception:
                logger.debug("captcha counters: redis unavailable", exc_info=True)
        if self._live(key) is not None:
            return False
        self._memory[key] = (time.time() + ttl, 1)
        self._sweep()
        return True

    async def put(self, name: str, value: str, ttl: int) -> None:
        key = self._key(name)
        if self._redis is not None:
            try:
                await self._redis.set(key, value, ex=ttl)
                return
            except Exception:
                logger.debug("captcha counters: redis unavailable", exc_info=True)
        self._memory[key] = (time.time() + ttl, value)

    async def read(self, name: str) -> str | None:
        key = self._key(name)
        if self._redis is not None:
            try:
                return await self._redis.get(key)
            except Exception:
                logger.debug("captcha counters: redis unavailable", exc_info=True)
        value = self._live(key)
        return None if value is None else str(value)

    async def ttl(self, name: str) -> int:
        key = self._key(name)
        if self._redis is not None:
            try:
                return max(int(await self._redis.ttl(key)), 0)
            except Exception:
                logger.debug("captcha counters: redis unavailable", exc_info=True)
        hit = self._memory.get(key)
        return max(int(hit[0] - time.time()), 0) if hit else 0

    async def drop(self, *names: str) -> None:
        keys = [self._key(n) for n in names]
        if self._redis is not None:
            try:
                await self._redis.delete(*keys)
            except Exception:
                logger.debug("captcha counters: redis unavailable", exc_info=True)
        for key in keys:
            self._memory.pop(key, None)

    # A small sorted list, for the addresses that are blocked right now.

    async def rank(self, name: str, member: str, score: float, ttl: int) -> None:
        key = self._key(name)
        if self._redis is not None:
            try:
                pipe = self._redis.pipeline()
                pipe.zadd(key, {member: score})
                pipe.zremrangebyscore(key, "-inf", time.time())
                pipe.expire(key, ttl)
                await pipe.execute()
                return
            except Exception:
                logger.debug("captcha counters: redis unavailable", exc_info=True)
        ranked = dict(self._live(key) or {})
        ranked[member] = score
        self._memory[key] = (
            time.time() + ttl,
            {m: s for m, s in ranked.items() if s > time.time()},
        )

    async def ranked(self, name: str, limit: int = 100) -> list[tuple[str, float]]:
        key = self._key(name)
        now = time.time()
        if self._redis is not None:
            try:
                rows = await self._redis.zrangebyscore(
                    key, now, "+inf", start=0, num=limit, withscores=True
                )
                return [(m, float(s)) for m, s in rows]
            except Exception:
                logger.debug("captcha counters: redis unavailable", exc_info=True)
        ranked = self._live(key) or {}
        return sorted(((m, s) for m, s in ranked.items() if s > now), key=lambda row: row[1])[
            :limit
        ]

    async def unrank(self, name: str, member: str) -> None:
        key = self._key(name)
        if self._redis is not None:
            try:
                await self._redis.zrem(key, member)
            except Exception:
                logger.debug("captcha counters: redis unavailable", exc_info=True)
        ranked = dict(self._live(key) or {})
        if member in ranked:
            ranked.pop(member)
            self._memory[key] = (self._memory[key][0], ranked)


def store_of(accounts: Any) -> Store:
    """The one store an identity service keeps."""
    existing = getattr(accounts, "_captcha_store", None)
    if existing is None:
        existing = Store(getattr(accounts.settings, "redis_url", "") or "")
        accounts._captcha_store = existing
    return existing


# ── who is asking ────────────────────────────────────────────────────────────


def address_key(ip: str | None) -> str:
    """What an address is counted under: itself for IPv4, its /64 for IPv6 (one subscriber owns a whole /64)."""
    if not ip:
        return "unknown"
    try:
        parsed = ipaddress.ip_address(ip)
    except ValueError:
        return "unknown"
    if parsed.version == 6:
        return str(ipaddress.ip_network(f"{parsed}/64", strict=False).network_address) + "/64"
    return str(parsed)


def is_trusted(conf: dict[str, Any], ip: str | None) -> bool:
    if not ip or not conf["trusted_ips"]:
        return False
    try:
        parsed = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for net in conf["trusted_ips"]:
        network = ipaddress.ip_network(net, strict=False)
        if parsed.version == network.version and parsed in network:
            return True
    return False


def fingerprint(value: str) -> str:
    """A short, one-way name for an account identifier or a browser, so counters hold no email addresses."""
    return hashlib.sha256(value.strip().lower().encode()).hexdigest()[:20]


# ── risk ─────────────────────────────────────────────────────────────────────


@dataclass
class Risk:
    """How suspicious a request is, 0 (ordinary) to 100, and why."""

    score: int = 0
    reasons: list[str] = field(default_factory=list)

    def add(self, points: float, reason: str) -> None:
        if points >= 1:
            self.score = min(100, self.score + int(points))
            self.reasons.append(reason)


def _scaled(count: int, free: int, per: float, cap: float) -> float:
    """Points for a count: nothing up to ``free``, then ``per`` each, never more than ``cap``."""
    return min(max(count - free, 0) * per, cap)


async def assess(
    store: Store,
    conf: dict[str, Any],
    env: str,
    action: str,
    ip: str | None,
    identifier: str | None,
    agent: str | None,
) -> Risk:
    """Score a request from what its address and its account have been doing in the window.

    Signals, and the most each can add:

    ====================================================  ====
    failed attempts from this address                       45
    different accounts this address has tried               40
    failed attempts on this account, from anywhere          35
    accounts this address has created                       40
    failed checks from this address                         30
    checks this address was asked for and left unsolved     30
    emails this address has asked to be sent                30
    forms submitted from this address (forms only)          40
    a user agent that says it is a script, or none at all   15
    ====================================================  ====
    """
    address = address_key(ip)
    names = [
        f"{env}:fail:ip:{address}",
        f"{env}:made:ip:{address}",
        f"{env}:bad:ip:{address}",
        f"{env}:mail:ip:{address}",
        f"{env}:ask:ip:{address}",
        f"{env}:form:ip:{address}",
    ]
    if identifier:
        names.append(f"{env}:fail:id:{fingerprint(identifier)}")
    counts = await store.many(names)
    failures, made, bad_checks, mails, unsolved, forms = counts[:6]
    account_failures = counts[6] if identifier else 0
    tried = await store.count_distinct(f"{env}:ids:ip:{address}")

    risk = Risk()
    risk.add(_scaled(failures, 2, 9, 45), f"{failures} failed attempts from this address")
    risk.add(_scaled(tried, 3, 8, 40), f"{tried} different accounts tried from this address")
    risk.add(
        _scaled(account_failures, 4, 5, 35), f"{account_failures} failed attempts on this account"
    )
    if action in ("signup", "anonymous"):
        risk.add(_scaled(made, 2, 14, 40), f"{made} accounts created from this address")
    risk.add(_scaled(bad_checks, 1, 10, 30), f"{bad_checks} failed checks from this address")
    # A person solves the check they are shown. Something that keeps asking and never answers is not reading the reply.
    risk.add(_scaled(unsolved, 3, 4, 30), f"{unsolved} checks left unsolved by this address")
    if action in ("magic_link", "email_code", "recover", "verify_resend"):
        risk.add(_scaled(mails, 3, 8, 30), f"{mails} emails requested from this address")
    if is_form(action):
        risk.add(_scaled(forms, 8, 4, 40), f"{forms} forms submitted from this address")
    if not agent:
        risk.add(15, "no user agent")
    elif AUTOMATION.search(agent):
        risk.add(12, "a scripted client")
    return risk


async def learn(
    store: Store,
    conf: dict[str, Any],
    env: str,
    action: str,
    ip: str | None,
    identifier: str | None,
    *,
    status: int,
) -> None:
    """Remember how a request ended, for the next one's score."""
    window = conf["window_minutes"] * 60
    address = address_key(ip)
    if identifier and action in ("signin", "magic_link", "email_code", "recover"):
        await store.distinct(f"{env}:ids:ip:{address}", fingerprint(identifier), window)
    if action in ("magic_link", "email_code", "recover", "verify_resend") and status < 400:
        await store.incr(f"{env}:mail:ip:{address}", window)
    if action in ("signup", "anonymous") and status < 300:
        await store.incr(
            f"{env}:made:ip:{address}", window * 6
        )  # sign-up abuse is slower: remember it longer
    # A refused sign-in or sign-up counts against the address, and against the account it aimed at. A 429 is the limiter, not a guess.
    if status in (400, 401, 403, 409, 422) and action in ("signin", "signup"):
        await store.incr(f"{env}:fail:ip:{address}", window)
        if identifier and action == "signin":
            await store.incr(f"{env}:fail:id:{fingerprint(identifier)}", window)


# ── proof of work ────────────────────────────────────────────────────────────


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _pow_key(accounts: Any, env: str) -> bytes:
    return derive_env_secret(accounts.settings.internal_secret, f"{env}:captcha-pow").encode()


def difficulty_for(conf: dict[str, Any], risk: Risk | None) -> int:
    """The work asked for: the environment's base, plus more the riskier the request."""
    bits = conf["difficulty"]
    if risk is not None and risk.score > conf["challenge_score"]:
        span = max(100 - conf["challenge_score"], 1)
        bits += round((risk.score - conf["challenge_score"]) / span * POW_RISK_BITS)
    return max(POW_MIN_BITS, min(bits, POW_MAX_BITS))


def bits_for(conf: dict[str, Any], action: str, risk: Risk | None) -> int:
    """The work a puzzle asks for. A form in adaptive mode asks next to nothing (about a millisecond) until the visitor looks risky."""
    if (
        is_form(action)
        and form_mode(conf) == "adaptive"
        and (risk is None or risk.score < conf["challenge_score"])
    ):
        return POW_MIN_BITS
    return difficulty_for(conf, risk)


def issue_challenge(accounts: Any, env: str, action: str, bits: int) -> dict[str, Any]:
    """A proof-of-work puzzle, signed so it needs no storage: find ``nonce`` so that SHA-256 of ``"<salt>:<nonce>"`` starts with ``bits`` zero bits."""
    salt = secrets.token_urlsafe(16)
    expires = int(time.time()) + POW_TTL
    body = _b64(
        json.dumps(
            {"v": 1, "s": salt, "b": bits, "e": expires, "a": action, "n": env},
            separators=(",", ":"),
        ).encode()
    )
    signature = hmac.new(_pow_key(accounts, env), body.encode(), hashlib.sha256).hexdigest()[:40]
    return {
        "algorithm": "sha256",
        "challenge": f"{body}.{signature}",
        "salt": salt,
        "bits": bits,
        "expires_at": expires,
    }


def leading_zero_bits(digest: bytes) -> int:
    bits = 0
    for byte in digest:
        if byte == 0:
            bits += 8
            continue
        return bits + (8 - byte.bit_length())
    return bits


def solve(challenge: dict[str, Any], limit: int = 1 << 28) -> str:
    """Solve a puzzle and return the token a client would send. For tests and for servers acting as a client."""
    salt, bits = challenge["salt"], challenge["bits"]
    for nonce in range(limit):
        if leading_zero_bits(hashlib.sha256(f"{salt}:{nonce}".encode()).digest()) >= bits:
            return f"{POW_PREFIX}.{challenge['challenge']}.{nonce}"
    raise RuntimeError("no solution within the limit")


@dataclass
class Verdict:
    """What checking a token found."""

    ok: bool
    reason: str = ""
    #: The provider could not be reached (or answered with an error of its own): not the visitor's fault.
    outage: bool = False
    #: The environment's keys are wrong.
    misconfigured: bool = False
    score: float | None = None
    hostname: str | None = None
    provider: str = ""


async def verify_pow(
    accounts: Any, store: Store, env: str, action: str, token: str, *, min_bits: int
) -> Verdict:
    parts = token.split(".")
    if len(parts) != 4 or parts[0] != POW_PREFIX:
        return Verdict(False, "malformed", provider="pawabase")
    _, body, signature, nonce = parts
    expected = hmac.new(_pow_key(accounts, env), body.encode(), hashlib.sha256).hexdigest()[:40]
    if not hmac.compare_digest(signature, expected):
        return Verdict(False, "not issued here", provider="pawabase")
    try:
        payload = json.loads(_unb64(body))
        salt, bits, expires, for_action = (
            str(payload["s"]),
            int(payload["b"]),
            int(payload["e"]),
            str(payload["a"]),
        )
    except (ValueError, KeyError, TypeError):
        return Verdict(False, "malformed", provider="pawabase")
    if expires < time.time():
        return Verdict(False, "expired", provider="pawabase")
    if for_action != action:
        return Verdict(False, "solved for another action", provider="pawabase")
    if bits < min_bits:
        return Verdict(False, "too easy for this request", provider="pawabase")
    if not nonce.isdigit() or len(nonce) > 20:
        return Verdict(False, "malformed", provider="pawabase")
    if leading_zero_bits(hashlib.sha256(f"{salt}:{nonce}".encode()).digest()) < bits:
        return Verdict(False, "wrong answer", provider="pawabase")
    if not await store.once(f"{env}:spent:{salt}", POW_TTL + 30):
        return Verdict(False, "already used", provider="pawabase")
    return Verdict(True, provider="pawabase")


# ── hosted providers ─────────────────────────────────────────────────────────


def _hostname_allowed(conf: dict[str, Any], hostname: str | None) -> bool:
    allowed = conf["hostnames"]
    if not allowed:
        return True
    if not hostname:
        return False
    host = hostname.lower()
    return any(
        host == rule or (rule.startswith("*.") and host.endswith(rule[1:])) for rule in allowed
    )


def _age(stamp: Any) -> float | None:
    """Seconds since a provider's ``challenge_ts`` (ISO 8601), or None when it gave none we can read."""
    if not isinstance(stamp, str) or not stamp:
        return None
    try:
        parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return (datetime.now(UTC) - parsed).total_seconds()
    except ValueError:
        return None


async def verify_hosted(conf: dict[str, Any], token: str, ip: str | None, action: str) -> Verdict:
    """Ask the provider whether a token is good, then apply the checks the provider leaves to us: site, action, age and score."""
    provider = conf["provider"]
    if len(token) > 4096:
        return Verdict(False, "malformed", provider=provider)
    form = {"secret": conf["secret_key"], "response": token}
    if ip:
        form["remoteip"] = ip
    if provider == "hcaptcha" and conf["site_key"]:
        form["sitekey"] = conf["site_key"]
    reply: dict[str, Any] | None = None
    for attempt in (1, 2):
        try:
            async with httpx.AsyncClient(
                timeout=VERIFY_TIMEOUT, transport=CAPTCHA_TRANSPORT
            ) as client:
                response = await client.post(VERIFY_URLS[provider], data=form)
            if response.status_code >= 500:
                raise httpx.HTTPStatusError(
                    "provider error", request=response.request, response=response
                )
            reply = response.json()
            break
        except (httpx.HTTPError, ValueError):
            if attempt == 2:
                return Verdict(False, "provider unreachable", outage=True, provider=provider)
    if not isinstance(reply, dict):
        return Verdict(False, "provider unreachable", outage=True, provider=provider)
    codes = {str(c) for c in (reply.get("error-codes") or [])}
    hostname = reply.get("hostname")
    score = reply.get("score") if isinstance(reply.get("score"), int | float) else None
    if not reply.get("success"):
        if codes & MISCONFIGURED:
            return Verdict(
                False, "the captcha keys are not valid", misconfigured=True, provider=provider
            )
        if codes & {"internal-error", "bad-request"} and not codes & {
            "invalid-input-response",
            "timeout-or-duplicate",
        }:
            return Verdict(False, "provider unreachable", outage=True, provider=provider)
        reason = (
            "already used or expired"
            if codes & {"timeout-or-duplicate", "expired-input-response", "already-seen-response"}
            else "not solved"
        )
        return Verdict(False, reason, hostname=hostname, provider=provider)
    if not _hostname_allowed(conf, hostname):
        return Verdict(False, "solved on another site", hostname=hostname, provider=provider)
    solved_for = reply.get("action")
    if (
        isinstance(solved_for, str)
        and solved_for
        and solved_for != provider_action(provider, action)
    ):
        return Verdict(False, "solved for another action", hostname=hostname, provider=provider)
    age = _age(reply.get("challenge_ts"))
    if age is not None and age > MAX_TOKEN_AGE:
        return Verdict(False, "already used or expired", hostname=hostname, provider=provider)
    scored = provider == "recaptcha" and conf["recaptcha_version"] == "v3"
    if (scored or provider == "hcaptcha") and score is not None:
        # reCAPTCHA scores 1.0 for a person; hCaptcha Enterprise scores 0.0 for one.
        human = float(score) if provider == "recaptcha" else 1 - float(score)
        if human < conf["min_score"]:
            return Verdict(
                False,
                "scored as automated",
                score=float(score),
                hostname=hostname,
                provider=provider,
            )
    return Verdict(
        True,
        score=float(score) if score is not None else None,
        hostname=hostname,
        provider=provider,
    )


async def provider_down(store: Store, env: str) -> bool:
    """Whether the circuit is open: the provider failed repeatedly a moment ago."""
    return await store.read(f"{env}:down") is not None


async def _note_outage(store: Store, env: str) -> None:
    if await store.incr(f"{env}:outages", OUTAGE_WINDOW) >= OUTAGE_THRESHOLD:
        await store.put(f"{env}:down", "1", OUTAGE_COOLDOWN)
        logger.warning(
            "captcha: the provider for %s is unreachable; its fail mode applies for %ss",
            env,
            OUTAGE_COOLDOWN,
        )


# ── clearance ────────────────────────────────────────────────────────────────


def issue_clearance(accounts: Any, env: str, agent: str | None) -> str:
    """A pass for a browser that solved a check, good for ``clearance_minutes`` and a limited number of requests."""
    return accounts.serializer(env, "captcha-clearance").dumps(
        {"u": fingerprint(agent or ""), "i": secrets.token_urlsafe(9)}
    )


async def clearance_valid(
    accounts: Any,
    store: Store,
    conf: dict[str, Any],
    env: str,
    token: str | None,
    agent: str | None,
) -> bool:
    if not token or conf["clearance_minutes"] <= 0 or len(token) > 512:
        return False
    try:
        payload = accounts.serializer(env, "captcha-clearance").loads(
            token, max_age=conf["clearance_minutes"] * 60
        )
    except (BadSignature, SignatureExpired):
        return False
    if not isinstance(payload, dict) or payload.get("u") != fingerprint(agent or ""):
        return False
    uses = await store.incr(f"{env}:clear:{payload.get('i')}", conf["clearance_minutes"] * 60)
    return uses <= CLEARANCE_USES


# ── statistics ───────────────────────────────────────────────────────────────

OUTCOMES = ("challenged", "passed", "failed", "blocked", "cleared", "unverified")
STATS_TTL = 8 * 24 * 3600


def _hour(at: float | None = None) -> int:
    return int((at or time.time()) // 3600)


async def count(store: Store, env: str, action: str, outcome: str) -> None:
    """Count an outcome for the hour: in the totals, under the auth action or under ``forms``, and under the form's own name."""
    hour = _hour()
    await store.incr(f"{env}:stat:{hour}:{outcome}", STATS_TTL)
    await store.incr(
        f"{env}:stat:{hour}:{outcome}:{FORMS if is_form(action) else action}", STATS_TTL
    )
    if is_form(action):
        await store.incr(f"{env}:stat:{hour}:{outcome}:form:{action}", STATS_TTL)
        await store.rank(f"{env}:form-names", action, time.time() + STATS_TTL, STATS_TTL)
    note(f"captcha_{outcome}", True)


async def statistics(store: Store, env: str, hours: int = 24) -> dict[str, Any]:
    """Hourly counts of what the checks did, oldest first, with totals and the split by action."""
    hours = max(1, min(hours, 168))
    now = _hour()
    stamps = [now - offset for offset in range(hours - 1, -1, -1)]
    names = [f"{env}:stat:{stamp}:{outcome}" for stamp in stamps for outcome in OUTCOMES]
    values = await store.many(names)
    series = []
    totals = dict.fromkeys(OUTCOMES, 0)
    for index, stamp in enumerate(stamps):
        row: dict[str, Any] = {"at": stamp * 3600}
        for offset, outcome in enumerate(OUTCOMES):
            row[outcome] = values[index * len(OUTCOMES) + offset]
            totals[outcome] += row[outcome]
        series.append(row)
    buckets = (*ACTIONS, FORMS)
    names_ = [name for name, _ in await store.ranked(f"{env}:form-names", limit=50)]
    keys = [*buckets, *(f"form:{name}" for name in names_)]
    values_ = await store.many(
        [
            f"{env}:stat:{stamp}:{outcome}:{key}"
            for key in keys
            for outcome in OUTCOMES
            for stamp in stamps
        ]
    )
    split: dict[str, dict[str, int]] = {}
    cursor = 0
    for key in keys:
        split[key] = {}
        for outcome in OUTCOMES:
            split[key][outcome] = sum(values_[cursor : cursor + hours])
            cursor += hours
    by_action = {key: split[key] for key in buckets}
    forms = {name: split[f"form:{name}"] for name in sorted(names_)}
    return {
        "hours": hours,
        "totals": totals,
        "series": series,
        "by_action": by_action,
        "forms": forms,
    }


async def blocked_addresses(store: Store, env: str) -> list[dict[str, Any]]:
    return [
        {"address": address, "until": int(until)}
        for address, until in await store.ranked(f"{env}:blocks")
    ]


async def unblock(store: Store, env: str, address: str) -> None:
    """Lift a block and forget what the address did, so it starts clean."""
    await store.unrank(f"{env}:blocks", address)
    await store.drop(
        f"{env}:block:{address}",
        f"{env}:fail:ip:{address}",
        f"{env}:bad:ip:{address}",
        f"{env}:made:ip:{address}",
        f"{env}:mail:ip:{address}",
        f"{env}:ids:ip:{address}",
        f"{env}:ask:ip:{address}",
    )


# ── the decision ─────────────────────────────────────────────────────────────


@dataclass
class Decision:
    """What the guard decided for one request."""

    #: ``allow``, ``challenge`` (a check is needed, or the one sent was wrong), ``block`` or ``unavailable``.
    outcome: str
    reason: str = ""
    risk: Risk = field(default_factory=Risk)
    #: What the client needs to solve a check: the provider, its site key or a puzzle.
    challenge: dict[str, Any] | None = None
    #: Set when a check was just solved: the clearance to hand back.
    clearance: str | None = None
    retry_after: int = 0
    #: A check was presented and failed (as opposed to none being sent).
    failed: bool = False


def challenge_for(
    accounts: Any,
    conf: dict[str, Any],
    env: str,
    action: str,
    risk: Risk | None,
    *,
    fallback: bool = False,
) -> dict[str, Any]:
    """What to tell a client that must solve a check."""
    if conf["provider"] == "pawabase" or fallback:
        return {
            "provider": "pawabase",
            "action": action,
            **issue_challenge(accounts, env, action, bits_for(conf, action, risk)),
        }
    out = {
        "provider": conf["provider"],
        "site_key": conf["site_key"],
        "action": action,
        "provider_action": provider_action(conf["provider"], action),
    }
    if conf["provider"] == "recaptcha":
        out["recaptcha_version"] = conf["recaptcha_version"]
    return out


async def decide(
    accounts: Any,
    config: AuthConfig,
    *,
    action: str,
    ip: str | None,
    agent: str | None,
    identifier: str | None = None,
    token: str | None = None,
    clearance: str | None = None,
    service: bool = False,
) -> Decision:
    """Whether a request may go on, must solve a check first, or is refused."""
    conf = resolved(config.captcha)
    mode = action_mode(conf, action)
    if mode == "off" or service or is_trusted(conf, ip):
        return Decision("allow", "not protected")
    env = config.env
    store = store_of(accounts)
    address = address_key(ip)

    remaining = await store.ttl(f"{env}:block:{address}")
    if remaining > 0:
        await count(store, env, action, "blocked")
        return Decision("block", "this address is blocked", retry_after=remaining)

    risk = await assess(store, conf, env, action, ip, identifier, agent)
    if risk.score >= conf["block_score"]:
        seconds = conf["block_minutes"] * 60
        await store.put(f"{env}:block:{address}", "1", seconds)
        await store.rank(f"{env}:blocks", address, time.time() + seconds, seconds)
        await count(store, env, action, "blocked")
        return Decision("block", "; ".join(risk.reasons), risk=risk, retry_after=seconds)

    if mode == "adaptive" and risk.score < conf["challenge_score"]:
        return Decision("allow", "low risk", risk=risk)

    down = conf["provider"] != "pawabase" and await provider_down(store, env)
    fallback = down and conf["fail_mode"] == "fallback"
    if down and conf["fail_mode"] == "open":
        await count(store, env, action, "unverified")
        return Decision("allow", "the provider is unreachable", risk=risk)

    if not token and await clearance_valid(accounts, store, conf, env, clearance, agent):
        await count(store, env, action, "cleared")
        return Decision("allow", "cleared", risk=risk)

    if not token:
        if down and conf["fail_mode"] == "closed":
            return Decision(
                "unavailable", "the provider is unreachable", risk=risk, retry_after=OUTAGE_COOLDOWN
            )
        await store.incr(f"{env}:ask:ip:{address}", conf["window_minutes"] * 60)
        await count(store, env, action, "challenged")
        return Decision(
            "challenge",
            "a check is needed",
            risk=risk,
            challenge=challenge_for(accounts, conf, env, action, risk, fallback=fallback),
        )

    is_pow = token.startswith(f"{POW_PREFIX}.")
    if token.startswith(f"{PASS_PREFIX}."):
        # The widget already checked this browser and handed it a pass for this action.
        found = await verify_pass(accounts, store, env, token, action=action)
        verdict = Verdict(found.ok, found.reason, provider=found.provider)
    elif is_pow and (conf["provider"] == "pawabase" or conf["fail_mode"] == "fallback"):
        # A proof of work is accepted in place of the provider only while that provider is failing.
        if conf["provider"] != "pawabase" and not down:
            verdict = Verdict(
                False, "not accepted while the provider is reachable", provider="pawabase"
            )
        else:
            verdict = await verify_pow(
                accounts,
                store,
                env,
                action,
                token,
                min_bits=min(conf["difficulty"], difficulty_for(conf, risk)),
            )
    elif down and conf["fail_mode"] == "closed":
        return Decision(
            "unavailable", "the provider is unreachable", risk=risk, retry_after=OUTAGE_COOLDOWN
        )
    else:
        spent = fingerprint(token)
        if not await store.once(f"{env}:spent:{spent}", MAX_TOKEN_AGE + 30):
            verdict = Verdict(False, "already used or expired", provider=conf["provider"])
        else:
            verdict = await verify_hosted(conf, token, ip, action)
            if verdict.outage or verdict.misconfigured:
                await store.drop(f"{env}:spent:{spent}")  # never checked: let it be sent again

    if verdict.ok:
        await store.drop(f"{env}:ask:ip:{address}")
        await count(store, env, action, "passed")
        pass_ = issue_clearance(accounts, env, agent) if conf["clearance_minutes"] > 0 else None
        return Decision("allow", "passed", risk=risk, clearance=pass_)

    if verdict.outage or verdict.misconfigured:
        if verdict.outage:
            await _note_outage(store, env)
        else:
            logger.error("captcha: %s rejected the keys configured for %s", conf["provider"], env)
            await store.put(f"{env}:misconfigured", "1", 3600)
        if conf["fail_mode"] == "open":
            await count(store, env, action, "unverified")
            return Decision("allow", verdict.reason, risk=risk)
        if conf["fail_mode"] == "closed":
            return Decision("unavailable", verdict.reason, risk=risk, retry_after=OUTAGE_COOLDOWN)
        await count(store, env, action, "challenged")
        return Decision(
            "challenge",
            verdict.reason,
            risk=risk,
            challenge=challenge_for(accounts, conf, env, action, risk, fallback=True),
        )

    await store.incr(f"{env}:bad:ip:{address}", conf["window_minutes"] * 60)
    await count(store, env, action, "failed")
    return Decision(
        "challenge",
        verdict.reason,
        risk=risk,
        failed=True,
        challenge=challenge_for(accounts, conf, env, action, risk, fallback=fallback),
    )


def refusal(decision: Decision) -> Any:
    """The response for a request that may not go on."""
    if decision.outcome == "block":
        return json_response(
            {
                "error": "too_many_attempts",
                "message": "Too many attempts from this address. Try again later.",
                "retry_after": decision.retry_after,
            },
            status_code=429,
            headers={"Retry-After": str(max(decision.retry_after, 1))},
        )
    if decision.outcome == "unavailable":
        return json_response(
            {
                "error": "captcha_unavailable",
                "message": "The security check is not available right now. Try again in a minute.",
                "retry_after": decision.retry_after,
            },
            status_code=503,
            headers={"Retry-After": str(max(decision.retry_after, 1))},
        )
    failed = decision.failed
    return json_response(
        {
            "error": "captcha_failed" if failed else "captcha_required",
            "message": "The security check did not pass. Try it again."
            if failed
            else "Complete the security check to continue.",
            "details": {
                "captcha": decision.challenge,
                **({"reason": decision.reason} if failed else {}),
            },
        },
        status_code=403,
    )


# ── passes: the widget on any form ───────────────────────────────────────────
#
# The widget (``/auth/v1/captcha/widget.js``, or the SDK and UI components) asks for a challenge, solves it in the browser (the built-in
# puzzle, or the hosted provider's widget), and redeems the answer here for a *pass*. The form sends the pass to its own backend, which
# asks ``siteverify`` (with a secret key) whether it is good. Redeeming is where the visitor's real address is seen, so blocking, risk and
# the hosted provider's verification all happen then; the pass carries what was learned.


@dataclass
class PassCheck:
    """What verifying a pass found."""

    ok: bool
    reason: str = ""
    action: str = ""
    hostname: str | None = None
    issued_at: int = 0
    risk: int = 0
    provider: str = ""
    #: Issued while the provider could not be reached and the environment chose to let people through.
    unverified: bool = False
    address: str = ""


def issue_pass(
    accounts: Any,
    env: str,
    action: str,
    *,
    ip: str | None,
    hostname: str | None,
    risk: int,
    provider: str,
    unverified: bool = False,
) -> tuple[str, int]:
    """A signed, single-use pass for one action. Holds no address: only a one-way name for it, to compare later."""
    issued = int(time.time())
    body = {
        "a": action,
        "h": hostname,
        "t": issued,
        "r": risk,
        "p": provider,
        "u": unverified,
        "ip": fingerprint(address_key(ip)),
        "i": secrets.token_urlsafe(12),
    }
    return (
        f"{PASS_PREFIX}.{accounts.serializer(env, 'captcha-pass').dumps(body)}",
        issued + PASS_TTL,
    )


async def verify_pass(
    accounts: Any, store: Store, env: str, token: str, *, action: str | None = None
) -> PassCheck:
    """Check a pass and spend it. A pass for another action is refused and left unspent."""
    if not isinstance(token, str) or not token.startswith(f"{PASS_PREFIX}.") or len(token) > 2048:
        return PassCheck(False, "malformed")
    try:
        body = accounts.serializer(env, "captcha-pass").loads(
            token[len(PASS_PREFIX) + 1 :], max_age=PASS_TTL
        )
    except SignatureExpired:
        return PassCheck(False, "expired")
    except BadSignature:
        return PassCheck(False, "not issued here")
    if not isinstance(body, dict) or not isinstance(body.get("i"), str):
        return PassCheck(False, "malformed")
    found = PassCheck(
        True,
        action=str(body.get("a") or ""),
        hostname=body.get("h"),
        issued_at=int(body.get("t") or 0),
        risk=int(body.get("r") or 0),
        provider=str(body.get("p") or ""),
        unverified=bool(body.get("u")),
        address=str(body.get("ip") or ""),
    )
    if action is not None and found.action != action:
        return PassCheck(False, "solved for another action", action=found.action)
    if not await store.once(f"{env}:pass:{body['i']}", PASS_TTL + 60):
        return PassCheck(False, "already used", action=found.action)
    return found


def origin_host(ctx: Any) -> str | None:
    """The site a browser request came from: the Origin header, else the Referer's host."""
    for header in ("origin", "referer"):
        value = ctx.headers.get(header)
        if value and value != "null":
            host = urlsplit(value).hostname
            if host:
                return host.lower()
    return None


async def prepare(
    accounts: Any,
    config: AuthConfig,
    *,
    action: str,
    ip: str | None,
    agent: str | None,
    email: str | None = None,
) -> dict[str, Any]:
    """What a page should solve before an action: whether a check is needed now, and the check."""
    conf = resolved(config.captcha)
    store = store_of(accounts)
    env = config.env
    if not is_form(action):
        mode = action_mode(conf, action)
        if mode == "off":
            return {"required": False, "mode": "off", "captcha": None}
        risk = await assess(store, conf, env, action, ip, email, agent)
        required = mode == "always" or risk.score >= conf["challenge_score"]
        fallback = (
            conf["provider"] != "pawabase"
            and conf["fail_mode"] == "fallback"
            and await provider_down(store, env)
        )
        return {
            "required": required,
            "mode": mode,
            "captcha": challenge_for(accounts, conf, env, action, risk, fallback=fallback),
        }
    # A form always ends with a pass; what varies is the work it takes to earn one.
    if is_trusted(conf, ip):
        return {
            "required": False,
            "mode": "trusted",
            "captcha": {"provider": "none", "action": action},
        }
    risk = await assess(store, conf, env, action, ip, None, agent)
    down = conf["provider"] != "pawabase" and await provider_down(store, env)
    if down and conf["fail_mode"] == "open":
        return {
            "required": False,
            "mode": "unverified",
            "captcha": {"provider": "none", "action": action},
        }
    if down and conf["fail_mode"] == "closed":
        return {"required": True, "mode": form_mode(conf), "captcha": None, "unavailable": True}
    await store.incr(f"{env}:ask:ip:{address_key(ip)}", conf["window_minutes"] * 60)
    return {
        "required": True,
        "mode": form_mode(conf),
        "captcha": challenge_for(
            accounts, conf, env, action, risk, fallback=down and conf["fail_mode"] == "fallback"
        ),
    }


async def _block(
    store: Store, conf: dict[str, Any], env: str, action: str, ip: str | None, risk: Risk
) -> Decision:
    seconds = conf["block_minutes"] * 60
    address = address_key(ip)
    await store.put(f"{env}:block:{address}", "1", seconds)
    await store.rank(f"{env}:blocks", address, time.time() + seconds, seconds)
    await count(store, env, action, "blocked")
    return Decision("block", "; ".join(risk.reasons), risk=risk, retry_after=seconds)


async def redeem(
    accounts: Any,
    config: AuthConfig,
    *,
    action: str,
    token: str | None,
    ip: str | None,
    agent: str | None,
    hostname: str | None,
) -> tuple[Decision, dict[str, Any] | None]:
    """Check what the browser solved and, when it is good, issue a pass for the action. Returns the decision and the pass."""
    conf = resolved(config.captcha)
    env = config.env
    store = store_of(accounts)
    address = address_key(ip)

    remaining = await store.ttl(f"{env}:block:{address}")
    if remaining > 0:
        await count(store, env, action, "blocked")
        return Decision("block", "this address is blocked", retry_after=remaining), None
    risk = await assess(store, conf, env, action, ip, None, agent)
    if risk.score >= conf["block_score"]:
        return await _block(store, conf, env, action, ip, risk), None

    def grant(provider: str, *, unverified: bool = False) -> dict[str, Any]:
        token_, expires = issue_pass(
            accounts,
            env,
            action,
            ip=ip,
            hostname=hostname,
            risk=risk.score,
            provider=provider,
            unverified=unverified,
        )
        return {"pass": token_, "action": action, "expires_at": expires}

    async def granted(
        provider: str, *, unverified: bool = False
    ) -> tuple[Decision, dict[str, Any]]:
        await count(store, env, action, "unverified" if unverified else "passed")
        await store.drop(f"{env}:ask:ip:{address}")
        if is_form(action):
            await store.incr(f"{env}:form:ip:{address}", conf["window_minutes"] * 60)
        return Decision("allow", "passed", risk=risk), grant(provider, unverified=unverified)

    async def failed(reason: str, *, fallback: bool = False) -> tuple[Decision, None]:
        await store.incr(f"{env}:bad:ip:{address}", conf["window_minutes"] * 60)
        await count(store, env, action, "failed")
        return (
            Decision(
                "challenge",
                reason,
                risk=risk,
                failed=True,
                challenge=challenge_for(accounts, conf, env, action, risk, fallback=fallback),
            ),
            None,
        )

    if hostname and not _hostname_allowed(conf, hostname):
        return await failed("not one of your sites")
    if is_trusted(conf, ip):
        return await granted("trusted")

    down = conf["provider"] != "pawabase" and await provider_down(store, env)
    if not token:
        if down and conf["fail_mode"] == "open":
            return await granted("none", unverified=True)
        if down and conf["fail_mode"] == "closed":
            return Decision(
                "unavailable", "the provider is unreachable", risk=risk, retry_after=OUTAGE_COOLDOWN
            ), None
        await count(store, env, action, "challenged")
        return (
            Decision(
                "challenge",
                "a check is needed",
                risk=risk,
                challenge=challenge_for(
                    accounts,
                    conf,
                    env,
                    action,
                    risk,
                    fallback=down and conf["fail_mode"] == "fallback",
                ),
            ),
            None,
        )

    if token.startswith(f"{POW_PREFIX}."):
        if conf["provider"] != "pawabase" and not (down and conf["fail_mode"] == "fallback"):
            return await failed("not accepted while the provider is reachable")
        verdict = await verify_pow(
            accounts,
            store,
            env,
            action,
            token,
            min_bits=min(conf["difficulty"], bits_for(conf, action, risk)),
        )
        return (
            await granted("pawabase") if verdict.ok else await failed(verdict.reason, fallback=down)
        )

    if conf["provider"] == "pawabase":
        return await failed("malformed")
    if down and conf["fail_mode"] == "closed":
        return Decision(
            "unavailable", "the provider is unreachable", risk=risk, retry_after=OUTAGE_COOLDOWN
        ), None
    spent = fingerprint(token)
    if not await store.once(f"{env}:spent:{spent}", MAX_TOKEN_AGE + 30):
        return await failed("already used or expired")
    verdict = await verify_hosted(conf, token, ip, action)
    if verdict.ok:
        return await granted(conf["provider"])
    if verdict.outage or verdict.misconfigured:
        await store.drop(f"{env}:spent:{spent}")
        if verdict.outage:
            await _note_outage(store, env)
        else:
            logger.error("captcha: %s rejected the keys configured for %s", conf["provider"], env)
            await store.put(f"{env}:misconfigured", "1", 3600)
        if conf["fail_mode"] == "open":
            return await granted("none", unverified=True)
        if conf["fail_mode"] == "closed":
            return Decision(
                "unavailable", verdict.reason, risk=risk, retry_after=OUTAGE_COOLDOWN
            ), None
        await count(store, env, action, "challenged")
        return (
            Decision(
                "challenge",
                verdict.reason,
                risk=risk,
                challenge=challenge_for(accounts, conf, env, action, risk, fallback=True),
            ),
            None,
        )
    return await failed(verdict.reason)


#: How a failed pass reads to a backend, in the error codes Turnstile and reCAPTCHA use, so their client libraries understand it.
PASS_ERRORS = {
    "malformed": "invalid-input-response",
    "not issued here": "invalid-input-response",
    "expired": "timeout-or-duplicate",
    "already used": "timeout-or-duplicate",
    "solved for another action": "action-mismatch",
}


async def siteverify(
    accounts: Any,
    config: AuthConfig,
    *,
    token: str | None,
    remoteip: str | None = None,
    action: str | None = None,
) -> dict[str, Any]:
    """Whether a pass a form received is good: the answer a form's backend acts on. Shaped like Turnstile's and reCAPTCHA's siteverify.

    ``score`` is 0 (certainly automated) to 1 (certainly a person), from the risk seen when the pass was issued, lowered when the pass is
    presented from another address than the one that earned it.
    """
    if not token:
        return {"success": False, "error-codes": ["missing-input-response"]}
    found = await verify_pass(
        accounts, store_of(accounts), config.env, token.strip(), action=action or None
    )
    if not found.ok:
        return {
            "success": False,
            "error-codes": [PASS_ERRORS.get(found.reason, "invalid-input-response")],
            "reason": found.reason,
            **({"action": found.action} if found.action else {}),
        }
    same_address = None if not remoteip else fingerprint(address_key(remoteip)) == found.address
    score = max(0.0, 1 - found.risk / 100) - (0.25 if same_address is False else 0)
    return {
        "success": True,
        "challenge_ts": datetime.fromtimestamp(found.issued_at, UTC)
        .isoformat()
        .replace("+00:00", "Z"),
        "hostname": found.hostname,
        "action": found.action,
        "provider": found.provider,
        "score": round(max(score, 0.0), 2),
        "unverified": found.unverified,
        "same_address": same_address,
        "error-codes": [],
    }


# ── the route guard ──────────────────────────────────────────────────────────


def _context(ctx: Any) -> PlatformContext | None:
    context = ctx.scope.get(SCOPE_KEY)
    return context if isinstance(context, PlatformContext) else None


class CaptchaGuard(BaseMiddleware):
    """Protects one route. ``action`` names what the route does; for ``/token`` it is worked out from the grant, since only the
    password grant is a sign-in a person makes."""

    def __init__(self, accounts: Any, action: str) -> None:
        super().__init__()
        self.accounts = accounts
        self.action = action

    async def dispatch(self, ctx, call_next):
        context = _context(ctx)
        if context is None:
            return await call_next()  # the route itself refuses a request with no environment
        config = await load_config(self.accounts, context.env)
        if resolved(config.captcha)["mode"] == "off":
            return await call_next()

        body: dict[str, Any] = {}
        try:
            raw = await ctx.body
            parsed = json.loads(raw) if raw else {}
            body = parsed if isinstance(parsed, dict) else {}
        except (ValueError, UnicodeDecodeError):
            body = {}

        action = self.action
        if action == "signin":
            grant = ctx.query_params.get("grant_type") or body.get("grant_type") or "password"
            if grant != "password":
                return await call_next()
        identifier = body.get("email") or body.get("identifier") or body.get("username")
        identifier = identifier if isinstance(identifier, str) and identifier.strip() else None
        token = ctx.headers.get(TOKEN_HEADER) or body.get("captcha_token")
        token = token if isinstance(token, str) and token.strip() else None
        ip, agent = client_info(ctx)

        decision = await decide(
            self.accounts,
            config,
            action=action,
            ip=ip,
            agent=agent,
            identifier=identifier,
            token=token.strip() if token else None,
            clearance=ctx.headers.get(CLEARANCE_HEADER),
            service=context.is_service,
        )
        if decision.outcome != "allow":
            await self._record(config, action, decision, identifier, ctx)
            return refusal(decision)
        if decision.reason == "not protected":
            return await call_next()

        conf = resolved(config.captcha)
        store = store_of(self.accounts)
        try:
            response = await call_next()
        except HTTPException as exc:
            await learn(store, conf, config.env, action, ip, identifier, status=exc.status_code)
            raise
        status = getattr(response, "status_code", 200) or 200
        await learn(store, conf, config.env, action, ip, identifier, status=status)
        if decision.clearance and response is not None and hasattr(response, "headers"):
            try:
                response.headers[CLEARANCE_HEADER] = decision.clearance
                response.headers["Access-Control-Expose-Headers"] = CLEARANCE_HEADER
            except Exception:
                logger.debug("captcha: could not attach the clearance", exc_info=True)
        return response

    async def _record(
        self, config: AuthConfig, action: str, decision: Decision, identifier: str | None, ctx: Any
    ) -> None:
        await record_refusal(self.accounts, config, action, decision, identifier, ctx)


async def record_refusal(
    accounts: Any,
    config: AuthConfig,
    action: str,
    decision: Decision,
    identifier: str | None,
    ctx: Any,
) -> None:
    """Put a refusal in the sign-in history (what Bot protection's Activity lists), at most once a minute per address and action so
    an attack cannot fill the table. Every place that refuses a request calls it: the guard on auth routes, and the widget's redeem
    for forms. Without it a block is counted in the statistics but never shown as a refusal."""
    ip, _ = client_info(ctx)
    store = store_of(accounts)
    kind = (
        "blocked"
        if decision.outcome == "block"
        else "failed"
        if decision.failed
        else decision.outcome
    )
    if kind == "challenge" or not await store.once(
        f"{config.env}:logged:{kind}:{action}:{address_key(ip)}", 60
    ):
        return
    reason = decision.reason or kind
    await log_event(
        config.env,
        "captcha",
        email=identifier,
        method=action,
        success=False,
        reason=f"{kind}: {reason}"[:255],
        ctx=ctx,
    )


def guard(accounts: Any, action: str) -> list[Any]:
    """The middleware list for a protected route."""
    if action not in ACTIONS:
        raise ValueError(f"{action!r} is not a captcha action")
    return [CaptchaGuard(accounts, action)]


# ── checking an environment's keys ───────────────────────────────────────────


async def test_keys(conf: dict[str, Any]) -> dict[str, Any]:
    """Whether the provider accepts the secret key. It is asked about a token that cannot be valid: a provider that complains about the
    token (and not about the secret) has accepted the key."""
    provider = conf["provider"]
    if provider == "pawabase":
        return {
            "ok": True,
            "provider": provider,
            "message": "Built in: there are no keys to check.",
        }
    if not conf["secret_key"] or not conf["site_key"]:
        return {
            "ok": False,
            "provider": provider,
            "message": "Add the site key and the secret key first.",
        }
    form = {"secret": conf["secret_key"], "response": "pawabase-key-check"}
    if provider == "hcaptcha":
        form["sitekey"] = conf["site_key"]
    try:
        async with httpx.AsyncClient(timeout=VERIFY_TIMEOUT, transport=CAPTCHA_TRANSPORT) as client:
            response = await client.post(VERIFY_URLS[provider], data=form)
        reply = response.json()
    except (httpx.HTTPError, ValueError):
        return {
            "ok": False,
            "provider": provider,
            "message": "The provider could not be reached. Try again.",
        }
    codes = {str(c) for c in (reply.get("error-codes") or [])}
    if codes & MISCONFIGURED:
        return {
            "ok": False,
            "provider": provider,
            "message": "The provider does not accept this secret key.",
            "codes": sorted(codes),
        }
    return {
        "ok": True,
        "provider": provider,
        "message": "The provider accepts the secret key.",
        "codes": sorted(codes),
    }
