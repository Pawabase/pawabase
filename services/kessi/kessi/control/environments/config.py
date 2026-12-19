"""An environment's authentication settings, with defaults applied, as every identity module reads them."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any

from sillo.exceptions import HTTPException

from kessi.control.directory import rules
from kessi.control.environments.models import Environment


@dataclass
class AuthConfig:
    env: str
    project_name: str = ""
    signup_enabled: bool = True
    require_email_verification: bool = False
    password_policy: str = "basic"
    password_min_length: int = 8
    access_ttl: int = 900
    refresh_ttl: int = 30 * 24 * 3600
    magic_link_enabled: bool = True
    email_code_enabled: bool = False
    anonymous_enabled: bool = False
    passkeys_enabled: bool = False
    passkey_rp_id: str = ""
    mfa_enabled: bool = True
    site_url: str = ""
    redirect_urls: list[str] = field(default_factory=list)
    providers: dict[str, dict[str, Any]] = field(default_factory=dict)
    default_roles: list[str] = field(default_factory=list)
    emails: dict[str, dict[str, str]] = field(default_factory=dict)
    public_url: str = ""
    lockout_threshold: int | None = None
    lockout_minutes: int | None = None
    allowed_email_domains: list[str] = field(default_factory=list)
    blocked_email_domains: list[str] = field(default_factory=list)
    max_sessions: int = 0
    branding: dict[str, Any] = field(default_factory=dict)
    signup_form: dict[str, Any] = field(default_factory=dict)
    legal: dict[str, Any] = field(default_factory=dict)
    directory: dict[str, Any] = field(default_factory=dict)
    captcha: dict[str, Any] = field(default_factory=dict)
    password_rules: dict[str, bool] = field(default_factory=dict)
    token_profiles: list[dict[str, Any]] = field(default_factory=list)
    #: Plan allowances the platform sets on the instance: ``max_users``, ``max_monthly_users``, ``max_auth_sessions_per_user``…
    project_limits: dict[str, Any] = field(default_factory=dict)

    #: The settings an environment owner may write (the rest are derived).
    WRITABLE = frozenset(
        {
            "signup_enabled", "require_email_verification", "password_policy", "password_min_length", "access_ttl", "refresh_ttl",
            "magic_link_enabled", "email_code_enabled", "anonymous_enabled", "passkeys_enabled", "passkey_rp_id", "mfa_enabled",
            "site_url", "redirect_urls", "providers", "default_roles", "emails", "lockout_threshold", "lockout_minutes",
            "allowed_email_domains", "blocked_email_domains", "max_sessions", "branding", "signup_form", "legal", "directory",
            "captcha", "password_rules", "token_profiles", "project_limits",
        }
    )  # fmt: skip

    @classmethod
    def build(cls, environment: Environment, public_url: str) -> AuthConfig:
        auth = environment.auth or {}
        values = {k: auth[k] for k in cls.WRITABLE if k in auth and auth[k] is not None}
        return cls(env=environment.name, project_name=environment.project_name, public_url=public_url, **values)

    @classmethod
    def from_api(cls, env: str, payload: dict[str, Any]) -> AuthConfig:
        """From a settings payload ``{"auth": {...}, "project_name", "public_url"}``: what nesto hands over in an import."""
        auth = payload.get("auth") or {}
        values = {k: auth[k] for k in cls.WRITABLE if k in auth and auth[k] is not None}
        return cls(env=env, project_name=payload.get("project_name", ""), public_url=payload.get("public_url", ""), **values)

    def policy(self, section: str) -> dict[str, Any]:
        return rules.section(self.directory, section)

    def lockout(self, default_threshold: int, default_minutes: int) -> tuple[int, int]:
        return self.lockout_threshold or default_threshold, self.lockout_minutes or default_minutes

    def email_refused(self, email: str) -> str | None:
        domain = email.rsplit("@", 1)[-1].strip().lower()
        blocked = {d.strip().lower().lstrip("@") for d in self.blocked_email_domains if d.strip()}
        allowed = {d.strip().lower().lstrip("@") for d in self.allowed_email_domains if d.strip()}
        if domain in blocked:
            return "sign-ups from that email domain are not allowed"
        if allowed and domain not in allowed:
            return "sign-ups are limited to specific email domains"
        return None

    def redirect_allowed(self, url: str | None) -> bool:
        """Whether *url* may receive tokens: the site URL or an allowlisted prefix."""
        if not url:
            return True
        allowed = [u for u in [self.site_url, *self.redirect_urls] if u]
        return any(url == base or url.startswith(base.rstrip("/") + "/") or url.startswith(base + "?") for base in allowed)

    def enabled_providers(self) -> list[str]:
        return enabled_provider_names(self.providers)

    def allowance(self, name: str) -> int:
        """A plan allowance; 0 or absent means no limit."""
        try:
            return max(0, int(self.project_limits.get(name) or 0))
        except (TypeError, ValueError):
            return 0


#: Provider types that are company identity providers: organizations' enterprise connections now (:mod:`kessi.federation.sso`).
ENTERPRISE_TYPES = ("oidc", "saml")


def enabled_provider_names(providers: dict[str, dict[str, Any]]) -> list[str]:
    def usable(name: str, conf: dict[str, Any]) -> bool:
        if conf.get("type") in ENTERPRISE_TYPES:
            return False
        if name == "apple":
            return all(conf.get(key) for key in ("client_id", "team_id", "key_id", "private_key"))
        return bool(conf.get("client_id"))

    return sorted(
        name for name, conf in (providers or {}).items() if isinstance(conf, dict) and conf.get("enabled", True) and usable(name, conf)
    )


class ConfigCache:
    """Each environment's :class:`AuthConfig`, kept briefly in the process. A write through kessi clears it at once."""

    def __init__(self, public_url: str, ttl: float) -> None:
        self.public_url = public_url
        self.ttl = ttl
        self._held: dict[str, tuple[float, dict[str, Any]]] = {}

    async def load(self, env: str) -> AuthConfig:
        hit = self._held.get(env)
        if hit is not None and hit[0] > time.monotonic():
            return AuthConfig(**hit[1])
        environment = await Environment.get_or_none(name=env)
        if environment is None:
            raise HTTPException(status_code=404, detail=f"environment {env!r} does not exist")
        config = AuthConfig.build(environment, self.public_url)
        self._held[env] = (time.monotonic() + self.ttl, asdict(config))
        return config

    def forget(self, env: str | None = None) -> None:
        if env is None:
            self._held.clear()
        else:
            self._held.pop(env, None)
