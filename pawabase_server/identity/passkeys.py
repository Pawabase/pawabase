"""Passkeys (WebAuthn): sign in with a fingerprint, a face or a device PIN, with no password.

The browser holds the private key; Pawabase keeps the public key and a counter. Each ceremony starts with a challenge that is stored on a
single-use :class:`~pawabase_server.db.models.OneTimeToken` and handed back as a signed ticket, so a response can only be used once and
only for the challenge it answers. User verification is always required, which is why a passkey sign-in counts as two factors (aal2).
"""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from sillo.exceptions import HTTPException

try:
    from webauthn import (
        generate_authentication_options,
        generate_registration_options,
        options_to_json,
        verify_authentication_response,
        verify_registration_response,
    )
    from webauthn.helpers.exceptions import (
        InvalidAuthenticationResponse,
        InvalidJSONStructure,
        InvalidRegistrationResponse,
    )
    from webauthn.helpers.structs import (
        AuthenticatorSelectionCriteria,
        PublicKeyCredentialDescriptor,
        ResidentKeyRequirement,
        UserVerificationRequirement,
    )

    AVAILABLE = True
except (
    ImportError
):  # an image built before passkeys: the rest of sign-in keeps working without them
    AVAILABLE = False

from pawabase_server.db.models import AuthUser, Passkey
from pawabase_server.identity import links
from pawabase_server.identity.accounts import Accounts
from pawabase_server.identity.environment import AuthConfig
from pawabase_server.identity.sessions import log_event

REFUSED = "the passkey could not be verified"


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64u(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def require() -> None:
    """Refuse a passkey request on a server built without the WebAuthn package, rather than failing at start-up."""
    if not AVAILABLE:
        raise HTTPException(
            status_code=501,
            detail="passkeys are not available: this server was built without the webauthn package",
        )


def _origin(url: str) -> str | None:
    parts = urlsplit(url or "")
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else None


def _on_domain(origin: str, rp_id: str) -> bool:
    """Whether a page at *origin* may use passkeys bound to *rp_id* (the domain itself, or a subdomain of it)."""
    host = urlsplit(origin).hostname or ""
    return host == rp_id or host.endswith(f".{rp_id}")


def relying_party(config: AuthConfig) -> tuple[str, list[str]]:
    """The domain passkeys are bound to, and the origins a ceremony may run on.

    A passkey is bound to one domain, so it follows the app the person is using (``site_url``), unless the environment names one.
    """

    def host(url: str) -> str:
        return urlsplit(url or "").hostname or ""

    rp_id = (config.passkey_rp_id or host(config.site_url) or host(config.public_url)).lower()
    if not rp_id:
        raise HTTPException(
            status_code=409,
            detail="set a site URL (or a passkey domain) before using passkeys: a passkey belongs to one domain",
        )
    candidates = [config.site_url, config.public_url, *config.redirect_urls]
    origins = sorted(
        {origin for url in candidates if (origin := _origin(url)) and _on_domain(origin, rp_id)}
    )
    if not origins:
        origins = [o for o in (_origin(config.site_url), _origin(config.public_url)) if o]
    return rp_id, origins


def _descriptor(row: Passkey) -> PublicKeyCredentialDescriptor:
    return PublicKeyCredentialDescriptor(id=unb64u(row.credential_id))


def registration_options(
    config: AuthConfig, user: AuthUser, existing: list[Passkey]
) -> tuple[dict[str, Any], str]:
    """What the browser needs to make a passkey for *user*, and the challenge to remember."""
    require()
    rp_id, _ = relying_party(config)
    options = generate_registration_options(
        rp_id=rp_id,
        rp_name=config.project_name or "Pawabase",
        user_id=str(user.id).encode(),
        user_name=user.email,
        user_display_name=user.name or user.email,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        exclude_credentials=[_descriptor(row) for row in existing],
    )
    return json.loads(options_to_json(options)), b64u(options.challenge)


def verify_registration(config: AuthConfig, credential: dict[str, Any], challenge: str):
    require()
    rp_id, origins = relying_party(config)
    try:
        return verify_registration_response(
            credential=credential,
            expected_challenge=unb64u(challenge),
            expected_rp_id=rp_id,
            expected_origin=origins,
            require_user_verification=True,
        )
    except (
        InvalidRegistrationResponse,
        InvalidJSONStructure,
        ValueError,
        KeyError,
        TypeError,
    ) as exc:
        raise HTTPException(status_code=400, detail=REFUSED) from exc


def authentication_options(
    config: AuthConfig, allow: list[Passkey] | None = None
) -> tuple[dict[str, Any], str]:
    """What the browser needs to sign in. With no *allow* list the device offers whichever passkey it holds for this domain."""
    require()
    rp_id, _ = relying_party(config)
    options = generate_authentication_options(
        rp_id=rp_id,
        allow_credentials=[_descriptor(row) for row in allow] if allow else None,
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    return json.loads(options_to_json(options)), b64u(options.challenge)


def verify_authentication(
    config: AuthConfig, credential: dict[str, Any], challenge: str, row: Passkey
):
    require()
    rp_id, origins = relying_party(config)
    try:
        return verify_authentication_response(
            credential=credential,
            expected_challenge=unb64u(challenge),
            expected_rp_id=rp_id,
            expected_origin=origins,
            credential_public_key=unb64u(row.public_key),
            credential_current_sign_count=int(row.sign_count or 0),
            require_user_verification=True,
        )
    except (
        InvalidAuthenticationResponse,
        InvalidJSONStructure,
        ValueError,
        KeyError,
        TypeError,
    ) as exc:
        raise HTTPException(status_code=400, detail=REFUSED) from exc


def view(row: Passkey) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name,
        "device_type": row.device_type,
        "backed_up": row.backed_up,
        "transports": row.transports or [],
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
    }


def hosted_ok(config: AuthConfig) -> bool:
    """Whether the hosted sign-in page (on the public URL) may offer passkeys: its domain has to be one the passkeys are bound to."""
    if not AVAILABLE or not config.passkeys_enabled:
        return False
    try:
        rp_id, _ = relying_party(config)
    except HTTPException:
        return False
    own = _origin(config.public_url)
    return bool(own) and _on_domain(own, rp_id)


async def spend_ticket(accounts: Accounts, config: AuthConfig, ticket: str, kind: str):
    """Use up a ceremony's ticket. It is bound to what it was issued for and works once."""
    row = await links.consume(accounts, config, "passkey", ticket)
    if (row.data or {}).get("kind") != kind:
        raise HTTPException(status_code=400, detail="the link is invalid or has expired")
    return row


async def sign_in(
    accounts: Accounts, config: AuthConfig, ticket: str, credential: dict[str, Any], ctx: Any
) -> AuthUser:
    """The person a passkey answer proves. The device checked them (fingerprint, face or PIN) and holds the key."""
    if not config.passkeys_enabled:
        raise HTTPException(status_code=403, detail="passkeys are disabled")
    row = await spend_ticket(accounts, config, ticket, "login")
    passkey = (
        await Passkey.filter(env=config.env, credential_id=str(credential.get("id") or ""))
        .prefetch_related("user")
        .first()
    )
    if passkey is None:
        await log_event(config.env, "sign_in", success=False, reason="unknown passkey", ctx=ctx)
        raise HTTPException(status_code=400, detail=REFUSED)
    user = passkey.user
    verified = verify_authentication(config, credential, row.data["challenge"], passkey)
    if user.is_disabled:
        await log_event(config.env, "sign_in", user=user, success=False, reason="disabled", ctx=ctx)
        raise HTTPException(status_code=403, detail="this account is disabled")
    passkey.sign_count = verified.new_sign_count
    passkey.last_used_at = datetime.now(UTC)
    await passkey.save(update_fields=["sign_count", "last_used_at"])
    return user
