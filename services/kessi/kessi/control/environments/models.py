"""The project's environments, as kessi needs them: their names, which is the default, and their auth settings.

One instance serves one project. Its environments (``production``, ``staging``…) share the instance and are kept apart by the ``env``
column every kessi table carries. nesto manages the rest of an environment's configuration; the ``auth`` section lives here because
every sign-in reads it.
"""

from __future__ import annotations

from tortoise import fields

from kessi.platform.fields import AnyJSONField, Stamped


class Environment(Stamped):
    #: The name inside the project (``production``): what keys, tokens and requests name.
    name = fields.CharField(max_length=63, unique=True)
    is_default = fields.BooleanField(default=False)
    #: The project's display name, shown in emails and on authenticator apps.
    project_name = fields.CharField(max_length=200, default="")
    #: The request-edge settings of the environment: ``cors_origins``, ``ip_allowlist``, ``maintenance``.
    settings = AnyJSONField(default=dict)
    #: The auth section: everything :class:`kessi.control.environments.config.AuthConfig` reads.
    auth = AnyJSONField(default=dict)

    class Meta:
        table = "kessi_environments"
        ordering = ["created_at", "name"]
