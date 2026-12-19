"""Sign in with six digits from an email, instead of opening a link.

A code is a :class:`~kessi.identity.links.models.OneTimeToken` row that stores only a keyed digest of the digits. One address has one live
code: asking again retires the last. A wrong guess is counted against the row, and five spend it, so the digits cannot be brute forced.
"""

from __future__ import annotations

import hmac
import secrets
from datetime import UTC, datetime, timedelta

from sillo.exceptions import HTTPException

from kessi.container import Kessi
from kessi.control.environments.config import AuthConfig
from kessi.identity.accounts.models import User
from kessi.identity.accounts.service import (
    create_account,
    find_by_email,
    mark_email_verified,
    normalise_email,
)
from kessi.identity.emails import service as auth_emails
from kessi.identity.links.models import OneTimeToken
from kessi.platform.ids import new_ulid

PURPOSE = "email_code"
LIFETIME_SECONDS = 600
MAX_ATTEMPTS = 5
DIGITS = 6


def _digest(k: Kessi, env: str, row_id: str, code: str) -> str:
    return k.keys.mac(env, "email-code", f"{row_id}:{code}")


async def issue(
    k: Kessi,
    config: AuthConfig,
    email: str,
    *,
    user: User | None,
    create_user: bool = False,
) -> str:
    """A fresh code for *email*, with any earlier one retired. Returns the digits to send."""
    await OneTimeToken.filter(env=config.env, purpose=PURPOSE, email=email, used_at=None).update(
        used_at=datetime.now(UTC)
    )
    code = f"{secrets.randbelow(10**DIGITS):0{DIGITS}d}"
    row_id = new_ulid()
    await OneTimeToken.create(
        id=row_id,
        env=config.env,
        purpose=PURPOSE,
        user=user,
        email=email,
        data={
            "digest": _digest(k, config.env, row_id, code),
            "attempts": 0,
            "create_user": create_user,
        },
        expires_at=datetime.now(UTC) + timedelta(seconds=LIFETIME_SECONDS),
    )
    return code


async def verify(k: Kessi, config: AuthConfig, email: str, code: str) -> OneTimeToken:
    """Check *code* against the live code for *email* and spend it. Every failure is the same 400."""
    invalid = HTTPException(status_code=400, detail="the code is invalid or has expired")
    row = (
        await OneTimeToken.filter(env=config.env, purpose=PURPOSE, email=email, used_at=None)
        .prefetch_related("user")
        .order_by("-id")
        .first()
    )
    if row is None or row.expires_at <= datetime.now(UTC):
        raise invalid
    attempts = int((row.data or {}).get("attempts", 0))
    if attempts >= MAX_ATTEMPTS:
        await OneTimeToken.filter(id=row.id).update(used_at=datetime.now(UTC))
        raise invalid
    expected = (row.data or {}).get("digest", "")
    if not hmac.compare_digest(
        expected, _digest(k, config.env, row.id, "".join(str(code).split()))
    ):
        await OneTimeToken.filter(id=row.id).update(
            data={**(row.data or {}), "attempts": attempts + 1}
        )
        raise invalid
    if not await OneTimeToken.filter(id=row.id, used_at=None).update(used_at=datetime.now(UTC)):
        raise invalid  # a concurrent request spent it first
    return row


async def send(
    k: Kessi, config: AuthConfig, email: str, *, create_user: bool = True
) -> None:
    """Email a code to *email* if it has an account (or may get one). Says nothing either way, so it cannot be used to find out who is registered."""
    if not config.email_code_enabled:
        raise HTTPException(status_code=403, detail="email codes are disabled")
    email = normalise_email(email)
    user = await find_by_email(config.env, email)
    wants_account = user is None and create_user and config.signup_enabled
    if (user is not None and not user.is_disabled) or wants_account:
        code = await issue(k, config, email, user=user, create_user=wants_account)
        await auth_emails.send(
            k, config, "email_code", email, code=code, minutes=LIFETIME_SECONDS // 60
        )


async def redeem(k: Kessi, config: AuthConfig, email: str, code: str) -> User:
    """The person *code* proves, with their account made if it is their first time. The address counts as confirmed."""
    if not config.email_code_enabled:
        raise HTTPException(status_code=403, detail="email codes are disabled")
    email = normalise_email(email)
    row = await verify(k, config, email, code)
    user = row.user or await find_by_email(config.env, email)
    if user is None:
        if not (row.data or {}).get("create_user") or not config.signup_enabled:
            raise HTTPException(status_code=400, detail="the code is invalid or has expired")
        user = await create_account(k, config, email=email, password=None)
        await k.emit(
            config.env,
            "user.created",
            {"user_id": str(user.id), "email": email, "method": "email_code"},
            actor=str(user.id),
        )
    if user.is_disabled:
        raise HTTPException(status_code=403, detail="this account is disabled")
    if user.email_verified_at is None:
        await mark_email_verified(user)  # the code proved the person reads this address
    return user
