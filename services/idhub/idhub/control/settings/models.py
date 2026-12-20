"""The instance's own settings: the project name, request-edge settings, and the auth section every sign-in reads."""

from __future__ import annotations

from tortoise import fields

from idhub.platform.fields import AnyJSONField, Stamped


class InstanceSettings(Stamped):
    #: The project's display name, shown in emails and on authenticator apps.
    project_name = fields.CharField(max_length=200, default="")
    #: Request-edge settings: ``cors_origins``, ``ip_allowlist``, ``maintenance``.
    settings = AnyJSONField(default=dict)
    #: The auth section: everything :class:`idhub.control.settings.config.AuthConfig` reads.
    auth = AnyJSONField(default=dict)

    class Meta:
        table = "idhub_settings"
