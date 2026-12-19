"""Organizations' enterprise sign-in connections (OpenID Connect or SAML 2.0)."""

from __future__ import annotations

from tortoise import fields

from kessi.platform.fields import AnyJSONField, Stamped


class SsoConnection(Stamped):
    """An organization's enterprise sign-in: the company's own identity provider (OpenID Connect or SAML 2.0).

    The organization owns the connection, and its verified email domains decide who is sent to it: the connection holds no domains
    of its own. Signing in through it makes the person a member of the organization (with ``default_role``, or a role mapped from
    the provider's groups) and scopes the session to it. ``required`` refuses every other way of signing in for addresses at those
    domains.
    """

    env = fields.CharField(max_length=63, db_index=True)
    #: Null only for a connection carried over from the old environment-wide providers that no organization could be matched to:
    #: it stays switched off until it is given one.
    organization = fields.ForeignKeyField(
        "models.Organization", related_name="sso_connections", on_delete=fields.CASCADE, null=True
    )
    #: The name in its sign-in and callback addresses (``/auth/v1/authorize/<env>/<name>``). Unique in the environment.
    name = fields.CharField(max_length=63)
    #: ``oidc`` or ``saml``.
    type = fields.CharField(max_length=8)
    #: OIDC: ``issuer``, ``client_id``, ``client_secret`` (may be ``secret://NAME``), ``scopes``. SAML: ``idp_entity_id``,
    #: ``idp_sso_url``, ``idp_cert``. Both: ``attribute_map`` and ``provider_brand``.
    settings = AnyJSONField(default=dict)
    enabled = fields.BooleanField(default=False)
    #: Treat the email the provider asserts as verified.
    trust_email = fields.BooleanField(default=True)
    #: The organization role a person gets when no group mapping applies.
    default_role = fields.CharField(max_length=63, default="member")
    #: The attribute (SAML) or claim (OIDC) that lists the person's groups, for ``role_mapping``.
    groups_attribute = fields.CharField(max_length=255, default="")
    #: ``{"group name": "role"}``, checked in order: the first group the person has decides the role, at every sign-in.
    role_mapping = AnyJSONField(default=dict)
    #: People at the organization's verified domains must sign in through this connection.
    required = fields.BooleanField(default=False)

    class Meta:
        table = "akz_sso_connections"
        unique_together = (("env", "name"),)
