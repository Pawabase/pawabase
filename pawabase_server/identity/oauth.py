"""Social and enterprise sign-in, with ``sillo-oauth``.

Each environment configures providers with its own credentials::

    "providers": {
        "google":  {"client_id": "...", "client_secret": "secret://GOOGLE_SECRET"},
        "github":  {"client_id": "...", "client_secret": "secret://GITHUB_SECRET"},
        "microsoft": {"client_id": "...", "client_secret": "...", "tenant": "common"},
        "gitlab":  {"client_id": "...", "client_secret": "...",
                    "authorize_endpoint": "...", "token_endpoint": "...",
                    "userinfo_endpoint": "...", "scopes": ["read_user"]}
    }

Google, GitHub, Discord and Microsoft are ``sillo-oauth``'s shipped
providers; GitLab, LinkedIn, Slack, Facebook and Twitch are presets
(``identity/providers.py``) that only need a client id and secret. Any other name with endpoints becomes a generic
``OAuthProvider`` (OAuth 2.0, or OIDC when ``openid`` is in the scopes).
State, PKCE and profile mapping are ``sillo-oauth``'s; Accounts decides what a
verified profile means.
"""

from __future__ import annotations

from typing import Any

from sillo.exceptions import HTTPException
from sillo_oauth import (
    DiscordOAuthProvider,
    GithubOAuthProvider,
    GoogleOAuthProvider,
    MicrosoftOAuthProvider,
    OAuthProvider,
)

from pawabase_server.identity.accounts import Accounts
from pawabase_server.identity.apple import AppleOAuthProvider
from pawabase_server.identity.environment import AuthConfig
from pawabase_server.identity.providers import PRESETS

SHIPPED = {
    "google": GoogleOAuthProvider,
    "github": GithubOAuthProvider,
    "discord": DiscordOAuthProvider,
    "microsoft": MicrosoftOAuthProvider,
}
GENERIC_KEYS = ("authorize_endpoint", "token_endpoint", "userinfo_endpoint")

#: Tests substitute an ``httpx`` transport here.
TRANSPORT: Any = None


def callback_url(accounts: Accounts, config: AuthConfig, provider: str) -> str:
    base = (config.public_url or accounts.settings.public_url).rstrip("/")
    return f"{base}/auth/v1/callback/{config.env}/{provider}"


def build_provider(accounts: Accounts, config: AuthConfig, name: str) -> Any:
    settings = config.providers.get(name)
    if not settings or not settings.get("enabled", True) or not settings.get("client_id"):
        raise HTTPException(status_code=404, detail=f"the {name!r} provider is not enabled")
    options: dict[str, Any] = {
        "client_id": settings["client_id"],
        "client_secret": settings.get("client_secret", ""),
        "state_secret": accounts.state_secret(config.env),
        "redirect_uri": callback_url(accounts, config, name),
    }
    if settings.get("scopes"):
        options["scopes"] = list(settings["scopes"])
    if settings.get("authorize_params"):
        options["authorize_params"] = dict(settings["authorize_params"])
    if TRANSPORT is not None:
        options["transport"] = TRANSPORT
    if name in SHIPPED:
        if name == "microsoft" and settings.get("tenant"):
            options["tenant"] = settings["tenant"]
        for key in GENERIC_KEYS:
            if settings.get(key):
                options[key] = settings[key]
        return SHIPPED[name](**options)
    if name == "apple":
        missing = [k for k in ("team_id", "key_id", "private_key") if not settings.get(k)]
        if missing:
            raise HTTPException(
                status_code=500, detail=f"provider 'apple' needs {', '.join(missing)}"
            )
        options.pop("client_secret", None)
        return AppleOAuthProvider(
            team_id=settings["team_id"],
            key_id=settings["key_id"],
            private_key=settings["private_key"],
            **options,
        )
    if name in PRESETS:
        preset = PRESETS[name].options(settings)
        if settings.get("scopes"):
            preset["scopes"] = list(settings["scopes"])
        extra_params = {
            **preset.get("authorize_params", {}),
            **dict(settings.get("authorize_params") or {}),
        }
        if extra_params:
            preset["authorize_params"] = extra_params
        return OAuthProvider(name=name, **{**options, **preset})
    if not all(settings.get(key) for key in GENERIC_KEYS):
        raise HTTPException(
            status_code=500,
            detail=f"provider {name!r} needs authorize, token and userinfo endpoints",
        )
    return OAuthProvider(name=name, **options, **{key: settings[key] for key in GENERIC_KEYS})
