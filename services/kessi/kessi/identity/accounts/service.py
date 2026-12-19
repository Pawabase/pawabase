"""Finding, creating and presenting one person's account, and the password rules every way of setting a password goes through."""

from __future__ import annotations

import hashlib
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sillo.exceptions import HTTPException
from sillo.hashing import validate_password

from kessi.access.orgs.models import Membership
from kessi.access.rbac import service as rbac
from kessi.container import Kessi
from kessi.control.environments.config import AuthConfig
from kessi.identity.accounts import quotas, signup_form
from kessi.identity.accounts.models import Identity, PasswordHistory, User
from kessi.platform.crypto.passwords import unusable, usable
from kessi.platform.ids import is_ulid, iso, utcnow

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
#: A guest has no address of its own; it holds one in this reserved, undeliverable domain until it is upgraded.
GUEST_DOMAIN = "guest.invalid"
BREACH_URL = "https://api.pwnedpasswords.com/range/"
#: Tests substitute an ``httpx`` transport for the breached-password service here (else the container's transport is used).
BREACH_TRANSPORT: Any = None


def policy_refusal(problems: list[str]) -> HTTPException:
    return HTTPException(status_code=422, detail={"message": "the password does not meet the policy", "problems": problems})


def normalise_email(email: str) -> str:
    email = (email or "").strip().lower()
    if not EMAIL.match(email) or len(email) > 255:
        raise HTTPException(status_code=422, detail="a valid email address is required")
    return email


def check_password_policy(config: AuthConfig, password: str, *, email: str = "", username: str = "", name: str = "") -> None:
    """Sillo's validator for the strict policy, a length rule otherwise, then the directory's own rules."""
    rules = config.password_rules or {}
    policy = config.policy("passwords")
    value = password or ""
    if config.password_policy == "strict":
        problems = list(validate_password(value, min_length=config.password_min_length))
    else:
        problems = [f"Password must be at least {config.password_min_length} characters."] if len(value) < config.password_min_length else []
    for rule, found, text in (
        ("upper", re.search(r"[A-Z]", value), "an uppercase letter"),
        ("lower", re.search(r"[a-z]", value), "a lowercase letter"),
        ("digit", re.search(r"\d", value), "a number"),
        ("symbol", re.search(r"[^A-Za-z0-9]", value), "a symbol"),
    ):
        if rules.get(rule) and not found:
            problems.append(f"Password must contain {text}.")
    if policy["min_unique"] and len(set(value)) < policy["min_unique"]:
        problems.append(f"Password must use at least {policy['min_unique']} different characters.")
    if len(value) > policy["max_length"]:
        problems.append(f"Password must be at most {policy['max_length']} characters.")
    if policy["forbid_personal"]:
        lowered = value.lower()
        for part in (email.split("@", 1)[0], username, *name.split()):
            if len(part) >= 3 and part.lower() in lowered:
                problems.append("Password must not contain your name, username or email.")
                break
    if problems:
        raise policy_refusal(problems)


async def is_breached(k: Kessi, password: str) -> bool:
    """Whether the password is in known breaches (only five characters of a SHA-1 leave the instance). Unreachable means no."""
    digest = hashlib.sha1(password.encode(), usedforsecurity=False).hexdigest().upper()  # noqa: S324 - the range API's format
    try:
        async with k.http(timeout=3, **({"transport": BREACH_TRANSPORT} if BREACH_TRANSPORT is not None else {})) as client:
            reply = await client.get(BREACH_URL + digest[:5], headers={"add-padding": "true"})
        reply.raise_for_status()
    except httpx.HTTPError:
        return False
    for line in reply.text.splitlines():
        suffix, _, count = line.partition(":")
        if suffix.strip() == digest[5:] and count.strip() not in ("", "0"):
            return True
    return False


async def set_password(k: Kessi, config: AuthConfig, user: User, password: str) -> None:
    """Give *user* a new password under the directory's rules and remember the old one. The caller saves the user."""
    check_password_policy(config, password, email=user.email, username=user.username, name=user.name or "")
    policy = config.policy("passwords")
    keep = policy["history"]
    if keep:
        recent = [user.password] if usable(user.password) else []
        recent += [row.password_hash for row in await PasswordHistory.filter(user=user).order_by("-id").limit(keep)]
        if await k.hasher.check_any(password, recent[: keep + 1]):
            raise policy_refusal([f"You cannot reuse your last {keep} passwords."])
    if policy["breach_check"] and await is_breached(k, password):
        raise policy_refusal(["That password has appeared in a data breach. Choose another."])
    if keep and usable(user.password):
        await PasswordHistory.create(user=user, env=config.env, password_hash=user.password)
        stale = await PasswordHistory.filter(user=user).order_by("-id").offset(keep)
        if stale:
            await PasswordHistory.filter(id__in=[row.id for row in stale]).delete()
    user.password = await k.hasher.make(password)
    user.password_changed_at = utcnow()


def password_expired(config: AuthConfig, user: User) -> bool:
    days = config.policy("passwords")["max_age_days"]
    changed = user.password_changed_at or user.created_at
    return bool(days and changed and changed + timedelta(days=days) < utcnow())


async def find_by_email(env: str, email: str) -> User | None:
    return await User.filter(env=env, email=email.lower(), deleted_at=None).first()


async def find_by_identifier(config: AuthConfig, value: str) -> User | None:
    """The person a sign-in names: an email, or a username or phone number when the environment allows those."""
    value = (value or "").strip()
    if "@" in value:
        return await find_by_email(config.env, normalise_email(value))
    allowed = signup_form.sign_in_with(config.signup_form)
    if "phone" in allowed and signup_form.PHONE.match(value):
        found = await User.filter(env=config.env, phone=signup_form.normalise_phone(value), deleted_at=None).first()
        if found is not None:
            return found
    if "username" in allowed:
        return await User.filter(env=config.env, username=value.lower(), deleted_at=None).first()
    return None


async def get_user(env: str, user_id: Any) -> User | None:
    if not is_ulid(user_id):
        return None
    return await User.filter(id=str(user_id).upper(), env=env, deleted_at=None).first()


async def unique_username(env: str, wanted: str | None, email: str) -> str:
    base = re.sub(r"[^a-z0-9_.-]", "", (wanted or email.split("@", 1)[0]).lower())[:40] or "user"
    candidate = base
    while await User.filter(env=env, username=candidate).exists():
        candidate = f"{base}{secrets.randbelow(10_000)}"
    return candidate


def is_guest(user: User) -> bool:
    return str(user.email).endswith(f"@{GUEST_DOMAIN}")


async def create_account(
    k: Kessi,
    config: AuthConfig,
    *,
    email: str,
    password: str | None,
    username: str | None = None,
    phone: str | None = None,
    name: str = "",
    user_metadata: dict[str, Any] | None = None,
    app_metadata: dict[str, Any] | None = None,
    verified: bool = False,
    enforce_restrictions: bool = True,
    grant_default_roles: bool = True,
) -> User:
    email = normalise_email(email)
    if enforce_restrictions and (refusal := config.email_refused(email)):
        raise HTTPException(status_code=403, detail=refusal)
    if await find_by_email(config.env, email):
        raise HTTPException(status_code=409, detail="an account with this email already exists")
    if username and await User.filter(env=config.env, username=username.lower()).exists():
        raise HTTPException(status_code=409, detail="that username is taken")
    if phone and await User.filter(env=config.env, phone=phone, deleted_at=None).exists():
        raise HTTPException(status_code=409, detail="an account with this phone number already exists")
    max_users = k.max_users(config)
    if max_users and await User.filter(env=config.env, deleted_at=None).count() >= max_users:
        raise HTTPException(status_code=403, detail="the environment user limit has been reached")
    await quotas.check_users(config)
    user = User(
        env=config.env,
        email=email,
        username=await unique_username(config.env, username, email),
        name=name,
        phone=phone,
        user_metadata=user_metadata or {},
        app_metadata=app_metadata or {},
        email_verified_at=utcnow() if verified else None,
        password=unusable(),
    )
    if password:
        check_password_policy(config, password, email=email, username=user.username, name=name)
        if config.policy("passwords")["breach_check"] and await is_breached(k, password):
            raise policy_refusal(["That password has appeared in a data breach. Choose another."])
        user.password = await k.hasher.make(password)
        user.password_changed_at = utcnow()
    await user.save()
    for role in config.default_roles if grant_default_roles else ():
        await rbac.assign_role(user, role)
    return user


def is_locked(user: User) -> bool:
    return user.locked_until is not None and user.locked_until > datetime.now(UTC)


async def record_failure(user: User, threshold: int, minutes: int) -> None:
    user.failed_logins += 1
    if user.failed_logins >= threshold:
        user.locked_until = utcnow() + timedelta(minutes=minutes)
        user.failed_logins = 0
    await user.save(update_fields=["failed_logins", "locked_until"])


async def record_success(user: User, ip: str | None) -> None:
    user.failed_logins = 0
    user.locked_until = None
    user.last_login = utcnow()
    user.last_sign_in_ip = ip
    await user.save(update_fields=["failed_logins", "locked_until", "last_login", "last_sign_in_ip"])


async def mark_email_verified(user: User) -> None:
    user.email_verified_at = utcnow()
    await user.save(update_fields=["email_verified_at"])


async def user_view(user: User, *, admin: bool = False) -> dict[str, Any]:
    identities = await Identity.filter(user=user).values("id", "provider", "email", "last_sign_in_at")
    data: dict[str, Any] = {
        "id": str(user.id),
        "email": "" if is_guest(user) else user.email,
        "is_anonymous": is_guest(user),
        "username": user.username,
        "name": user.name,
        "phone": user.phone,
        "avatar_url": user.avatar_url,
        "email_verified": user.email_verified_at is not None,
        "email_verified_at": iso(user.email_verified_at),
        "user_metadata": user.user_metadata or {},
        "app_metadata": user.app_metadata or {},
        "roles": await rbac.roles_of(user),
        "mfa_enabled": user.mfa_enabled,
        "identities": [{**i, "last_sign_in_at": iso(i["last_sign_in_at"])} for i in identities],
        "created_at": iso(user.created_at),
        "last_sign_in_at": iso(user.last_login),
    }
    if admin:
        data.update(
            {
                "disabled": user.is_disabled,
                "disabled_at": iso(user.disabled_at),
                "locked_until": iso(user.locked_until),
                "last_sign_in_ip": user.last_sign_in_ip,
                "has_password": usable(user.password),
                "permissions": await rbac.permissions_of(user),
                "organizations": [
                    {"slug": m.organization.slug, "name": m.organization.name, "role": m.role}
                    for m in await Membership.filter(user=user).prefetch_related("organization")
                ],
            }
        )
    return data
