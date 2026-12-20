"""Turning an access token into the caller a connection acts as."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from gatekit import Kit, TokenRejected, policy_auth
from gatekit.kit import EXCHANGED

__all__ = ["Identity", "TokenInvalid", "anonymous", "identify"]

#: What an unacceptable token raises.
TokenInvalid = TokenRejected


@dataclass(frozen=True)
class Identity:
    """The caller behind a connection. ``expires_at`` is epoch seconds, or ``None`` when the caller has no token."""

    auth: dict[str, Any]
    user_id: str | None
    expires_at: float | None = None


def anonymous() -> Identity:
    return Identity(policy_auth(None), None, None)


async def identify(kit: Kit, token: str | None, ip: str | None = None) -> Identity:
    """The :class:`Identity` a token proves, or anonymous when there is no token. Raises :class:`TokenInvalid`.

    A socket takes access tokens only, as it always did: a personal or machine key is exchanged for one first.
    """
    if not token:
        return anonymous()
    if token.startswith(EXCHANGED):
        raise TokenInvalid("invalid_token", "The access token isn't valid.")
    principal = await kit.principal(token, ip)
    exp = principal.claims.get("exp")
    return Identity(principal.as_policy_context(), principal.identity, float(exp) if isinstance(exp, (int, float)) else None)
