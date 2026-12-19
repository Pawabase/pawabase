"""``/auth/v1``: what the environment offers, sign-up, and the signed-in person's own account."""

from __future__ import annotations

from collections.abc import AsyncIterator

from sillo import HttpContext, Router, created
from sillo.exceptions import HTTPException

from kessi.container import kessi_of, route_limit
from kessi.control.gate.deps import config_for, signed_in_user
from kessi.credentials.user_keys import service as user_keys
from kessi.federation.sso import service as sso
from kessi.identity.accounts import legal, signup_form
from kessi.identity.accounts.schemas import SignUp, UserUpdate
from kessi.identity.accounts.service import (
    create_account,
    find_by_email,
    normalise_email,
    set_password,
    user_view,
)
from kessi.identity.avatars import service as avatars
from kessi.identity.emails import service as auth_emails
from kessi.identity.links import service as links
from kessi.identity.sessions.service import log_event, start_session
from kessi.platform.crypto.passwords import usable
from kessi.security.captcha import service as captcha
from kessi.security.passkeys import service as passkeys

AUTH_LIMIT = route_limit("akz:auth", 30, 60)


async def _body_stream(ctx: HttpContext) -> tuple[AsyncIterator[bytes], str]:
    """The upload: a multipart ``file`` field, or the raw request body."""
    content_type = ctx.headers.get("content-type", "")
    if content_type.startswith("multipart/form-data"):
        files = await ctx.files
        upload = files.get("file") or next(iter(files.values()), None)
        if upload is None:
            raise HTTPException(status_code=400, detail="send the file in a 'file' form field")

        async def chunks() -> AsyncIterator[bytes]:
            while chunk := await upload.read(64 * 1024):
                yield chunk

        return chunks(), upload.content_type or ""
    return ctx.stream(), content_type


def register(r: Router) -> None:
    @r.get("/settings", summary="What this environment offers for sign-in")
    async def settings(ctx: HttpContext):
        config = await config_for(ctx)
        return {
            "signup_enabled": config.signup_enabled,
            "email_verification_required": config.require_email_verification,
            "magic_link_enabled": config.magic_link_enabled,
            "email_code_enabled": config.email_code_enabled,
            "anonymous_enabled": config.anonymous_enabled,
            "passkeys_enabled": config.passkeys_enabled and passkeys.AVAILABLE,
            "mfa_enabled": config.mfa_enabled,
            "providers": config.enabled_providers(),
            "password_policy": {"kind": config.password_policy, "min_length": config.password_min_length},
            "captcha": captcha.public_view(captcha.resolved(config.captcha)),
        }

    @r.post("/signup", request_model=SignUp, middleware=[AUTH_LIMIT, *captcha.guard("signup")], summary="Create an account")
    async def signup(ctx: HttpContext, payload: SignUp):
        k = kessi_of(ctx)
        config = await config_for(ctx)
        if not config.signup_enabled:
            raise HTTPException(status_code=403, detail="sign-up is disabled")
        await sso.refuse_unless_sso(config.env, payload.email, "password")
        if payload.redirect_to and not config.redirect_allowed(payload.redirect_to):
            raise HTTPException(status_code=400, detail="redirect_to is not an allowed URL")
        collected = signup_form.collect(
            config.signup_form,
            {**payload.data, "name": payload.name or payload.data.get("name"), "username": payload.username or payload.data.get("username")},
        )
        if collected.problems:
            raise HTTPException(status_code=422, detail={"message": "the sign-up form is incomplete", "problems": collected.problems})
        docs = legal.documents(config.legal)
        if refusal := legal.problem(docs, payload.accepted_terms):
            raise HTTPException(status_code=422, detail=refusal)
        consent = legal.consent(config.legal, docs)
        user = await create_account(
            k,
            config,
            email=payload.email,
            password=payload.password,
            app_metadata={"consent": consent} if consent else None,
            username=collected.username or payload.username,
            phone=collected.phone,
            name=collected.name or payload.name,
            user_metadata={**payload.data, **collected.metadata},
        )
        await k.emit(config.env, "user.created", {"user_id": str(user.id), "email": user.email, "method": "password"}, actor=str(user.id))
        if config.require_email_verification:
            token = await links.issue(k, config, "verify", user=user)
            await auth_emails.send(k, config, "verify", user.email, link=links.link(config, "verify", token, payload.redirect_to))
            return created({"user": await user_view(user), "session": None, "verification_required": True})
        session = await start_session(k, config, user, method="password", ctx=ctx)
        return created({**session, "verification_required": False})

    @r.get("/user", summary="The signed-in user")
    async def me(ctx: HttpContext):
        user, principal = await signed_in_user(ctx)
        return {**await user_view(user), "aal": principal.claims.get("aal"), "session_id": principal.claims.get("sid")}

    async def set_avatar(ctx: HttpContext):
        k = kessi_of(ctx)
        user, _ = await signed_in_user(ctx)
        config = await k.config(user.env)
        stream, declared = await _body_stream(ctx)
        try:
            await avatars.store(k, config, user, stream, declared)
        except avatars.AvatarError as error:
            raise HTTPException(status_code=error.status, detail=error.message) from error
        await k.emit(user.env, "user.updated", {"user_id": str(user.id), "changed": ["avatar_url"]}, actor=str(user.id))
        await log_event(user.env, "profile_updated", user=user, method="api", reason="picture", ctx=ctx)
        return await user_view(user)

    r.put("/user/avatar", handler=set_avatar, middleware=[AUTH_LIMIT], summary="Upload the signed-in user's picture (raw body or multipart 'file')")
    r.post("/user/avatar", handler=set_avatar, middleware=[AUTH_LIMIT], exclude_from_schema=True)

    @r.delete("/user/avatar", summary="Remove the signed-in user's picture")
    async def delete_avatar(ctx: HttpContext):
        k = kessi_of(ctx)
        user, _ = await signed_in_user(ctx)
        await avatars.remove(k, await k.config(user.env), user)
        await log_event(user.env, "profile_updated", user=user, method="api", reason="picture", ctx=ctx)
        return await user_view(user)

    @r.patch("/user", request_model=UserUpdate, summary="Update the signed-in user")
    async def update_me(ctx: HttpContext, payload: UserUpdate):
        k = kessi_of(ctx)
        user, principal = await signed_in_user(ctx)
        if (payload.password is not None or payload.email is not None) and str(principal.claims.get("sid", "")).startswith(user_keys.SESSION_PREFIX):
            raise HTTPException(status_code=403, detail="an API key cannot change a password or email")
        config = await k.config(user.env)
        changed: list[str] = []
        if payload.name is not None:
            user.name = payload.name
            changed.append("name")
        if payload.avatar_url is not None:
            user.avatar_url = payload.avatar_url
            changed.append("avatar_url")
        if payload.data is not None:
            existing = user.user_metadata or {}
            collected = signup_form.collect(config.signup_form, payload.data, partial=True)
            problems = list(collected.problems)
            locked = set(signup_form.resolved(config.signup_form)["locked"])
            for key in locked & set(payload.data):
                if existing.get(key) not in (None, "") and existing.get(key) != payload.data[key]:
                    problems.append(f"{key} can only be changed by an administrator")
            if problems:
                raise HTTPException(status_code=422, detail={"message": "the profile is not valid", "problems": problems})
            user.user_metadata = {**existing, **payload.data, **collected.metadata}
            changed.append("user_metadata")
        if payload.password is not None:
            if usable(user.password) and not await k.hasher.check(payload.current_password or "", user.password):
                raise HTTPException(status_code=400, detail="current_password is wrong")
            await set_password(k, config, user, payload.password)
            changed.append("password")
        await user.save()
        if payload.email is not None:
            email = normalise_email(payload.email)
            if await find_by_email(user.env, email):
                raise HTTPException(status_code=409, detail="that email is in use")
            token = await links.issue(k, config, "email_change", user=user, email=email)
            await auth_emails.send(k, config, "email_change", email, link=links.link(config, "email_change", token))
            changed.append("email (pending confirmation)")
        if "password" in changed and config.policy("recovery")["notify_change"]:
            # The notice matters most when someone else changed it from a session they took over.
            await auth_emails.send(k, config, "password_changed", user.email)
        if "password" in changed:
            await k.emit(user.env, "user.password_changed", {"user_id": str(user.id)}, actor=str(user.id))
        await k.emit(user.env, "user.updated", {"user_id": str(user.id), "changed": changed}, actor=str(user.id))
        edited = [name for name in changed if name != "password"]
        if edited:
            readable = {"avatar_url": "picture", "user_metadata": "profile details"}
            await log_event(user.env, "profile_updated", user=user, method="api", reason=", ".join(readable.get(n, n) for n in edited), ctx=ctx)
        if "password" in changed:
            await log_event(user.env, "password_changed", user=user, method="api", ctx=ctx)
        return {**await user_view(user), "changed": changed}
