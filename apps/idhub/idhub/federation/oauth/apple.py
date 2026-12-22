"""Sign in with Apple.

Apple differs from the other providers in three ways: its client secret is a short-lived JWT the server signs with a private key from the
Apple developer account; there is no userinfo endpoint, because the person is described by the ID token the token endpoint returns; and
with name and email scopes it answers by POSTing a form to the callback (``response_mode=form_post``).

The ID token comes straight from Apple's token endpoint over TLS, so (as OpenID Connect allows) its issuer, audience and expiry are
checked, not its signature. The name is only sent the first time a person signs in, in the form's ``user`` field.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

import jwt
from sillo_oauth import OAuthProvider, OAuthTokens, ProfileFetchFailed

ISSUER = "https://appleid.apple.com"
#: How long the client secret JWT is valid. Apple allows up to six months; it is made fresh for each exchange, so a short one is plenty.
SECRET_LIFETIME = 300


class AppleOAuthProvider(OAuthProvider):
    name = "apple"
    authorize_endpoint = f"{ISSUER}/auth/authorize"
    token_endpoint = f"{ISSUER}/auth/token"
    userinfo_endpoint = None
    default_scopes = ("name", "email")
    use_pkce = False

    def __init__(self, *, team_id: str, key_id: str, private_key: str, **options: Any) -> None:
        options.setdefault("authorize_params", {})
        options["authorize_params"] = {"response_mode": "form_post", **options["authorize_params"]}
        super().__init__(**options)
        self.team_id = team_id
        self.key_id = key_id
        self.private_key = private_key

    def client_secret_jwt(self, *, now: float | None = None) -> str:
        """The client secret: a JWT Apple's key signs, naming the team (issuer) and the Services ID (subject)."""
        issued = int(now if now is not None else time.time())
        return jwt.encode(
            {
                "iss": self.team_id,
                "iat": issued,
                "exp": issued + SECRET_LIFETIME,
                "aud": ISSUER,
                "sub": self.client_id,
            },
            self.private_key,
            algorithm="ES256",
            headers={"kid": self.key_id},
        )

    def token_request_data(
        self, *, code: str, redirect_uri: str, verifier: str | None
    ) -> dict[str, str]:
        data = super().token_request_data(code=code, redirect_uri=redirect_uri, verifier=verifier)
        data["client_secret"] = self.client_secret_jwt()
        return data

    def refresh_request_data(self, *, refresh_token: str) -> dict[str, str]:
        data = super().refresh_request_data(refresh_token=refresh_token)
        data["client_secret"] = self.client_secret_jwt()
        return data

    async def fetch_profile(self, client: Any, tokens: OAuthTokens):
        if not tokens.id_token:
            raise ProfileFetchFailed(
                "Apple returned no identity token", provider=self.name, detail="missing id_token"
            )
        try:
            claims = jwt.decode(
                tokens.id_token,
                options={"verify_signature": False},
                audience=self.client_id,
                issuer=ISSUER,
            )
        except jwt.PyJWTError as exc:
            raise ProfileFetchFailed(
                "Apple's identity token was not acceptable", provider=self.name, detail=str(exc)
            ) from exc
        return self.build_profile(claims, tokens)

    def map_profile(self, raw: dict[str, Any]) -> Mapping[str, Any]:
        # Apple writes the flag as the string "true" in some tokens and as a boolean in others.
        verified = raw.get("email_verified")
        return {
            "subject": raw.get("sub"),
            "email": raw.get("email"),
            "email_verified": verified is True or str(verified).lower() == "true",
            "name": None,
        }
