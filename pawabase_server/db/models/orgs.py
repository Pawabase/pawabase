"""Organizations, their members, teams, invitations, roles, permissions, domains and activity."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from pawabase_server.core.records import ulid_pk
from pawabase_server.db.fields import AnyJSONField

#: The roles every organization has. ``owner`` is fixed; the others' permissions can be changed per environment (see
#: :mod:`pawabase_server.identity.org_access`), and organizations add roles of their own.
ORG_ROLES = ("owner", "admin", "member", "viewer")


class Organization(Model):
    """An organization **your application's users** create and belong to (a company account, a workspace).

    Nothing to do with administering Pawabase itself, which has no organizations.
    """

    id = ulid_pk()
    env = fields.CharField(max_length=63)
    slug = fields.CharField(max_length=63)
    name = fields.CharField(max_length=200)
    #: Details the organization's own managers edit (``org:update``); every member can read them.
    metadata = AnyJSONField(default=dict)
    #: Details only the application (Studio, secret keys) may change, such as a plan. Members read them; tokens carry them as ``org_app``.
    app_metadata = AnyJSONField(default=dict)
    created_by = fields.CharField(max_length=26, null=True)
    #: Members must have signed in with a second factor to enter the organization.
    require_mfa = fields.BooleanField(default=False)
    #: The most members the organization may have (seats). Null: no limit.
    max_members = fields.IntField(null=True)
    #: Set while the application has suspended the organization: nobody can enter it or change it.
    suspended_at = fields.DatetimeField(null=True)

    class Meta:
        table = "akz_organizations"
        unique_together = (("env", "slug"),)


class Membership(Model):
    id = ulid_pk()
    organization = fields.ForeignKeyField(
        "models.Organization", related_name="memberships", on_delete=fields.CASCADE
    )
    user = fields.ForeignKeyField(
        "models.AuthUser", related_name="memberships", on_delete=fields.CASCADE
    )
    role = fields.CharField(max_length=32, default="member")

    class Meta:
        table = "akz_memberships"
        unique_together = (("organization", "user"),)


class Team(Model):
    id = ulid_pk()
    organization = fields.ForeignKeyField(
        "models.Organization", related_name="teams", on_delete=fields.CASCADE
    )
    slug = fields.CharField(max_length=63)
    name = fields.CharField(max_length=200)
    description = fields.CharField(max_length=500, default="")
    #: A role whose permissions the team's members gain, on top of their own role in the organization.
    role = fields.CharField(max_length=63, null=True)

    class Meta:
        table = "akz_teams"
        unique_together = (("organization", "slug"),)


class TeamMember(Model):
    id = ulid_pk()
    team = fields.ForeignKeyField("models.Team", related_name="members", on_delete=fields.CASCADE)
    user = fields.ForeignKeyField(
        "models.AuthUser", related_name="team_memberships", on_delete=fields.CASCADE
    )

    class Meta:
        table = "akz_team_members"
        unique_together = (("team", "user"),)


class Invitation(Model):
    id = ulid_pk()
    organization = fields.ForeignKeyField(
        "models.Organization", related_name="invitations", on_delete=fields.CASCADE
    )
    email = fields.CharField(max_length=255)
    role = fields.CharField(max_length=32, default="member")
    token_id = fields.CharField(max_length=32)
    invited_by = fields.CharField(max_length=26, null=True)
    accepted_at = fields.DatetimeField(null=True)
    revoked_at = fields.DatetimeField(null=True)
    expires_at = fields.DatetimeField()

    class Meta:
        table = "akz_invitations"


class OrgRole(Model):
    """A role and the permissions it grants inside an organization.

    With no ``organization`` it is the environment's: a template every organization has (or the environment's version of a built-in
    role). With one, it belongs to that organization alone.
    """

    id = ulid_pk()
    env = fields.CharField(max_length=63, db_index=True)
    organization = fields.ForeignKeyField(
        "models.Organization", related_name="roles", on_delete=fields.CASCADE, null=True
    )
    key = fields.CharField(max_length=63)
    name = fields.CharField(max_length=120)
    description = fields.CharField(max_length=500, default="")
    permissions = AnyJSONField(default=list)

    class Meta:
        table = "akz_org_roles"
        unique_together = (("env", "organization", "key"),)


class OrgPermission(Model):
    """A permission the application defines for organizations (``invoices.write``), which roles can grant."""

    id = ulid_pk()
    env = fields.CharField(max_length=63, db_index=True)
    key = fields.CharField(max_length=100)
    description = fields.CharField(max_length=500, default="")

    class Meta:
        table = "akz_org_permissions"
        unique_together = (("env", "key"),)


class OrgDomain(Model):
    """An email domain an organization claims, so people with an address there can join it."""

    id = ulid_pk()
    env = fields.CharField(max_length=63, db_index=True)
    organization = fields.ForeignKeyField(
        "models.Organization", related_name="domains", on_delete=fields.CASCADE
    )
    domain = fields.CharField(max_length=253, db_index=True)
    #: The value of the DNS TXT record that proves the domain is the organization's.
    token = fields.CharField(max_length=64)
    verified_at = fields.DatetimeField(null=True)
    #: ``off``, ``suggest`` (offer to join) or ``join`` (added at sign-in).
    join = fields.CharField(max_length=16, default="off")
    role = fields.CharField(max_length=63, default="member")

    class Meta:
        table = "akz_org_domains"
        unique_together = (("organization", "domain"),)


class SsoConnection(Model):
    """An organization's enterprise sign-in: the company's own identity provider (OpenID Connect or SAML 2.0).

    The organization owns the connection, and its verified email domains decide who is sent to it: the connection holds no domains
    of its own. Signing in through it makes the person a member of the organization (with ``default_role``, or a role mapped from
    the provider's groups) and scopes the session to it. ``required`` refuses every other way of signing in for addresses at those
    domains.
    """

    id = ulid_pk()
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


class OrgAuditEvent(Model):
    """Something that changed in an organization, for its own activity log."""

    id = ulid_pk()
    organization = fields.ForeignKeyField(
        "models.Organization", related_name="audit_events", on_delete=fields.CASCADE
    )
    #: A user id, ``admin`` for Studio and secret keys, or ``system``.
    actor = fields.CharField(max_length=64)
    actor_email = fields.CharField(max_length=255, null=True)
    action = fields.CharField(max_length=64)
    target = fields.CharField(max_length=255, null=True)
    data = AnyJSONField(default=dict)

    class Meta:
        table = "akz_org_audit"
