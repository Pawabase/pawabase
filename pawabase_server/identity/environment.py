"""An environment's authentication settings, as accounts use them.

The platform owns an environment's configuration: this reads its ``auth`` section (cached briefly with Sillo's cache) and applies defaults.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pawabase_server.identity import directory

if TYPE_CHECKING:
    from pawabase_server.identity.accounts import Accounts


@dataclass
class AuthConfig:
    """Authentication settings for one environment, with defaults applied."""

    env: str
    project_name: str = ""
    signup_enabled: bool = True
    require_email_verification: bool = False
    password_policy: str = "basic"
    password_min_length: int = 8
    access_ttl: int = 900
    refresh_ttl: int = 30 * 24 * 3600
    magic_link_enabled: bool = True
    #: Sign in with six digits emailed to the person (see ``identity/codes.py``).
    email_code_enabled: bool = False
    #: A temporary account with no details, upgraded later (see ``routes/identity/guest.py``).
    anonymous_enabled: bool = False
    #: Sign in with a fingerprint, face or device PIN (see ``identity/passkeys.py``).
    passkeys_enabled: bool = False
    #: The domain passkeys belong to. Empty uses the host of ``site_url`` (the app where the person is), else of the public URL.
    passkey_rp_id: str = ""
    mfa_enabled: bool = True
    site_url: str = ""
    redirect_urls: list[str] = field(default_factory=list)
    providers: dict[str, dict[str, Any]] = field(default_factory=dict)
    default_roles: list[str] = field(default_factory=list)
    emails: dict[str, dict[str, str]] = field(default_factory=dict)
    public_url: str = ""
    #: Failed sign-ins before a temporary lock; unset uses the installation's default.
    lockout_threshold: int | None = None
    lockout_minutes: int | None = None
    #: Who may sign up. An empty allow list means everyone; a blocked domain is always refused.
    allowed_email_domains: list[str] = field(default_factory=list)
    blocked_email_domains: list[str] = field(default_factory=list)
    #: Most active sessions per user; 0 is unlimited. The oldest session ends when a new one starts over the limit.
    max_sessions: int = 0
    #: The brand emails wear: primary and background colour (see ``identity/branding.py``).
    branding: dict[str, Any] = field(default_factory=dict)
    #: What sign-up asks and which identifiers sign in (see ``identity/signup_form.py``).
    signup_form: dict[str, Any] = field(default_factory=dict)
    #: Legal documents shown and accepted at sign-up (see ``identity/legal.py``).
    legal: dict[str, Any] = field(default_factory=dict)
    #: The directory's policy sections: passwords, recovery, devices, api_keys, claims (see ``identity/directory.py``).
    directory: dict[str, Any] = field(default_factory=dict)
    #: Bot protection for sign-up and sign-in: provider, mode, keys and thresholds (see ``identity/captcha.py``).
    captcha: dict[str, Any] = field(default_factory=dict)
    #: Character classes a password must contain: ``upper``, ``lower``, ``digit``, ``symbol``.
    password_rules: dict[str, bool] = field(default_factory=dict)
    token_profiles: list[dict[str, Any]] = field(default_factory=list)
    #: The project the environment belongs to and its plan limits (users, sessions, second factors: see ``projects/quotas.py``).
    project_id: str | None = None
    project_limits: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_api(cls, env: str, payload: dict[str, Any]) -> AuthConfig:
        auth = payload.get("auth") or {}
        known = set(cls.__dataclass_fields__) - {
            "env",
            "project_name",
            "public_url",
            "project_id",
            "project_limits",
        }
        values = {key: auth[key] for key in known if key in auth and auth[key] is not None}
        project = payload.get("project") or {}
        return cls(
            env=env,
            project_name=payload.get("project_name", ""),
            public_url=payload.get("public_url", ""),
            project_id=project.get("id"),
            project_limits=dict(project.get("limits") or {}),
            **values,
        )

    def policy(self, section: str) -> dict[str, Any]:
        """One directory section with its defaults filled in."""
        return directory.section(self.directory, section)

    def lockout(self, default_threshold: int, default_minutes: int) -> tuple[int, int]:
        """The failed-attempt threshold and lock length, with the installation's defaults filled in."""
        return (
            self.lockout_threshold or default_threshold,
            self.lockout_minutes or default_minutes,
        )

    def email_refused(self, email: str) -> str | None:
        """Why *email* may not sign up, or None when it may."""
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
        return any(
            url == base or url.startswith(base.rstrip("/") + "/") or url.startswith(base + "?")
            for base in allowed
        )

    def enabled_providers(self) -> list[str]:
        return enabled_provider_names(self.providers)


#: Provider types that were company identity providers; they are enterprise sign-in connections now (:mod:`.sso`).
ENTERPRISE_TYPES = ("oidc", "saml")


def enabled_provider_names(providers: dict[str, dict[str, Any]]) -> list[str]:
    """The social sign-in providers that are switched on and configured enough to use (a client id; for Apple, its team, key id and
    key). Company identity providers are not here: they are organizations' enterprise sign-in connections."""

    def usable(name: str, conf: dict[str, Any]) -> bool:
        if conf.get("type") in ENTERPRISE_TYPES:
            return False
        if (
            name == "apple"
        ):  # Apple signs its own client secret from a key, so it needs more than an id
            return all(conf.get(key) for key in ("client_id", "team_id", "key_id", "private_key"))
        return bool(conf.get("client_id"))

    return sorted(
        name
        for name, conf in (providers or {}).items()
        if isinstance(conf, dict) and conf.get("enabled", True) and usable(name, conf)
    )


async def load_config(accounts: Accounts, env: str) -> AuthConfig:
    key = f"authcfg:{env}"
    cached = await accounts.cache_get(key)
    if cached is not None:
        return AuthConfig(**cached)
    payload = await accounts.auth_settings(env)  # an unknown environment is a 404
    config = AuthConfig.from_api(env, payload)
    await accounts.cache.set(key, config.__dict__, ttl=accounts.settings.config_ttl)
    return config
