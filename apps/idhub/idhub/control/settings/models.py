"""The instance's own settings: the project name, request-edge settings, and the auth section every sign-in reads."""

from __future__ import annotations

from typing import Any, ClassVar

from tortoise import fields

from idhub.platform.fields import AnyJSONField, Stamped


class InstanceSettings(Stamped):
    #: The auth section a new instance starts with (set from the environment when idhub starts).
    starts_with: ClassVar[dict[str, Any]] = {}

    #: The project's display name, shown in emails and on authenticator apps.
    project_name = fields.CharField(max_length=200, default="")
    #: Request-edge settings: ``cors_origins``, ``ip_allowlist``, ``maintenance``.
    settings = AnyJSONField(default=dict)
    #: The auth section: everything :class:`idhub.control.settings.config.AuthConfig` reads.
    auth = AnyJSONField(default=lambda: dict(InstanceSettings.starts_with))

    class Meta:
        table = "settings"


class ProjectPlan(Stamped):
    """The plan the platform put this project on. One row, and none on a server you run yourself: nothing is limited there."""

    name = fields.CharField(max_length=40, default="")
    #: ``max_users_per_month: 100000``. A limit that is absent or 0 does not apply.
    limits = AnyJSONField(default=dict)
    #: What the plan leaves out: ``["sso", "domains"]``.
    without = AnyJSONField(default=list)

    class Meta:
        table = "project_plan"
