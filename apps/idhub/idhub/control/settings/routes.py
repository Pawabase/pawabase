"""``/platform/v1/settings``: the instance's project name, request-edge settings and auth section."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sillo import HttpContext, Router
from sillo.exceptions import HTTPException

from idhub.container import idhub_of
from idhub.control.directory import rules as directory_rules
from idhub.control.gate.context import require_service
from idhub.control.settings import plan
from idhub.control.settings import service as instance_settings
from idhub.control.settings.config import AuthConfig
from idhub.identity.accounts import legal, signup_form
from idhub.identity.emails import branding
from idhub.identity.emails import service as auth_emails
from idhub.security.captcha import service as captcha


class SettingsUpdate(BaseModel):
    project_name: str | None = Field(default=None, max_length=200)
    settings: dict[str, Any] | None = None
    #: Merged into the auth section; a key set to null is removed.
    auth: dict[str, Any] | None = None


def clean_auth(auth: dict[str, Any]) -> dict[str, Any]:
    """The auth settings that may be stored, each section validated by its owner. Raises 422 listing what is wrong."""
    unknown = sorted(set(auth) - AuthConfig.WRITABLE)
    if unknown:
        raise HTTPException(status_code=422, detail=f"{', '.join(unknown)} {'is not an auth setting' if len(unknown) == 1 else 'are not auth settings'}")
    cleaners = {
        "directory": directory_rules.clean,
        "signup_form": signup_form.clean,
        "legal": legal.clean,
        "branding": branding.clean_branding,
        "captcha": captcha.clean,
        "emails": auth_emails.clean,
    }
    out = dict(auth)
    try:
        for name, cleaner in cleaners.items():
            if out.get(name) is not None:
                out[name] = cleaner(out[name], strict=True)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return out


def register_platform(r: Router) -> None:
    @r.get("/settings", tags=["settings"], summary="The instance's settings, with its auth section")
    async def get_settings(ctx: HttpContext):
        require_service(ctx)
        held = await instance_settings.row()
        return await instance_settings.view(held)

    @r.patch("/settings", tags=["settings"], request_model=SettingsUpdate, summary="Change the instance's settings or its auth section")
    async def update_settings(ctx: HttpContext, payload: SettingsUpdate):
        k = idhub_of(ctx)
        require_service(ctx)
        held = await instance_settings.row()
        if payload.project_name is not None:
            held.project_name = payload.project_name
        if payload.settings is not None:
            held.settings = plan.stripped(payload.settings)
        if payload.auth is not None:
            merged = plan.stripped({**(held.auth or {}), **payload.auth})
            held.auth = clean_auth({key: value for key, value in merged.items() if value is not None})
        await held.save()
        k.configs.forget()
        return await instance_settings.view(held)
