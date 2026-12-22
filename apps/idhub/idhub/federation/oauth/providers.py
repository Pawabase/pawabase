"""Social providers beyond the four ``sillo-oauth`` ships: the endpoints, scopes and profile shape of each, so an environment only pastes
the client id and secret the service gave it.

Each preset builds the options of a generic :class:`sillo_oauth.OAuthProvider`. Anything the environment sets itself (its own scopes or
endpoints) wins over the preset, so a preset is a default, not a restriction. A service that does not release an email address cannot
create an account here (an account needs one), which is why X is not offered.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any


def _oidc(raw: dict[str, Any]) -> Mapping[str, Any]:
    """The standard OpenID Connect claims."""
    return {
        "subject": raw.get("sub"),
        "email": raw.get("email"),
        "email_verified": bool(raw.get("email_verified", False)),
        "name": raw.get("name"),
        "username": raw.get("preferred_username") or raw.get("nickname"),
        "avatar_url": raw.get("picture"),
    }


def _facebook(raw: dict[str, Any]) -> Mapping[str, Any]:
    picture = raw.get("picture")
    return {
        "subject": raw.get("id"),
        "email": raw.get("email"),
        # Facebook does not say whether an address was confirmed, so it never vouches for one.
        "email_verified": False,
        "name": raw.get("name"),
        "avatar_url": (picture or {}).get("data", {}).get("url")
        if isinstance(picture, dict)
        else None,
    }


@dataclass(frozen=True)
class Preset:
    label: str
    authorize_endpoint: str
    token_endpoint: str
    userinfo_endpoint: str
    scopes: tuple[str, ...]
    mapper: Callable[[dict[str, Any]], Mapping[str, Any]] = _oidc
    use_pkce: bool = True
    authorize_params: Mapping[str, str] = field(default_factory=dict)
    #: Settings the service needs beyond the client id and secret (shown in Studio).
    extra: tuple[str, ...] = ()
    #: Where the service lives when its endpoints are relative to a host (GitLab can be self-hosted).
    default_base: str = ""

    def options(self, settings: Mapping[str, Any]) -> dict[str, Any]:
        """The generic provider's options for this service, with the environment's own settings laid over the preset."""
        base = str(settings.get("base_url") or self.default_base).rstrip("/")
        options: dict[str, Any] = {
            "authorize_endpoint": self.authorize_endpoint.format(base=base),
            "token_endpoint": self.token_endpoint.format(base=base),
            "userinfo_endpoint": self.userinfo_endpoint.format(base=base),
            "scopes": list(self.scopes),
            "use_pkce": self.use_pkce,
            "profile_mapper": self.mapper,
        }
        if self.authorize_params:
            options["authorize_params"] = dict(self.authorize_params)
        for key in ("authorize_endpoint", "token_endpoint", "userinfo_endpoint"):
            if settings.get(key):
                options[key] = settings[key]
        return options


PRESETS: dict[str, Preset] = {
    "gitlab": Preset(
        label="GitLab",
        authorize_endpoint="{base}/oauth/authorize",
        token_endpoint="{base}/oauth/token",
        userinfo_endpoint="{base}/oauth/userinfo",
        scopes=("openid", "profile", "email"),
        extra=("base_url",),
        default_base="https://gitlab.com",
    ),
    "linkedin": Preset(
        label="LinkedIn",
        authorize_endpoint="https://www.linkedin.com/oauth/v2/authorization",
        token_endpoint="https://www.linkedin.com/oauth/v2/accessToken",
        userinfo_endpoint="https://api.linkedin.com/v2/userinfo",
        scopes=("openid", "profile", "email"),
        use_pkce=False,
    ),
    "slack": Preset(
        label="Slack",
        authorize_endpoint="https://slack.com/openid/connect/authorize",
        token_endpoint="https://slack.com/api/openid.connect.token",
        userinfo_endpoint="https://slack.com/api/openid.connect.userInfo",
        scopes=("openid", "email", "profile"),
        use_pkce=False,
    ),
    "facebook": Preset(
        label="Facebook",
        authorize_endpoint="https://www.facebook.com/v21.0/dialog/oauth",
        token_endpoint="https://graph.facebook.com/v21.0/oauth/access_token",
        userinfo_endpoint="https://graph.facebook.com/v21.0/me?fields=id,name,email,picture.type(large)",
        scopes=("email", "public_profile"),
        mapper=_facebook,
        use_pkce=False,
    ),
    "twitch": Preset(
        label="Twitch",
        authorize_endpoint="https://id.twitch.tv/oauth2/authorize",
        token_endpoint="https://id.twitch.tv/oauth2/token",
        userinfo_endpoint="https://id.twitch.tv/oauth2/userinfo",
        scopes=("openid", "user:read:email"),
        use_pkce=False,
        # Twitch releases the profile claims only when they are asked for by name.
        authorize_params={
            "claims": json.dumps(
                {
                    "userinfo": {
                        "email": None,
                        "email_verified": None,
                        "preferred_username": None,
                        "picture": None,
                    }
                }
            )
        },
    ),
}
