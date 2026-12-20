"""Roles and permissions (``editor``, ``invoices.write``), separate from organization roles."""

from __future__ import annotations

from tortoise import fields

from idhub.platform.fields import AnyJSONField, Stamped


class Role(Stamped):
    name = fields.CharField(max_length=100, unique=True)
    description = fields.CharField(max_length=500, default="")
    permissions = AnyJSONField(default=list)

    class Meta:
        table = "idhub_roles"


class Permission(Stamped):
    """Every permission defined, through a role or a direct grant."""

    name = fields.CharField(max_length=150, unique=True)

    class Meta:
        table = "idhub_permissions"


class UserRole(Stamped):
    user = fields.ForeignKeyField("models.User", related_name="role_links", on_delete=fields.CASCADE)
    role = fields.ForeignKeyField("models.Role", related_name="user_links", on_delete=fields.CASCADE)

    class Meta:
        table = "idhub_user_roles"
        unique_together = (("user", "role"))


class UserPermission(Stamped):
    """A permission granted to one person directly, not through a role."""

    user = fields.ForeignKeyField("models.User", related_name="permission_links", on_delete=fields.CASCADE)
    name = fields.CharField(max_length=150)

    class Meta:
        table = "idhub_user_permissions"
        unique_together = (("user", "name"))
