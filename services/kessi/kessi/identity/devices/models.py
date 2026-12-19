"""The browsers and apps a person has signed in from."""

from __future__ import annotations

from tortoise import fields

from kessi.platform.fields import Stamped


class Device(Stamped):
    """A browser or app a person has signed in from.

    ``key`` is the device id the client keeps (a cookie in the browser, or the ``x-device-id`` header), or a fingerprint of the
    user agent when the client sent none. ``trusted_until`` is set when the person asked to be remembered: until then, a second factor
    is not asked for on this device.
    """

    user = fields.ForeignKeyField(
        "models.User", related_name="devices", on_delete=fields.CASCADE
    )
    env = fields.CharField(max_length=63, db_index=True)
    key = fields.CharField(max_length=64, db_index=True)
    label = fields.CharField(max_length=120, default="")
    user_agent = fields.CharField(max_length=512, null=True)
    first_ip = fields.CharField(max_length=64, null=True)
    last_ip = fields.CharField(max_length=64, null=True)
    last_seen_at = fields.DatetimeField(null=True)
    sign_ins = fields.IntField(default=1)
    trusted_until = fields.DatetimeField(null=True)
    revoked_at = fields.DatetimeField(null=True)

    class Meta:
        table = "akz_devices"
        unique_together = (("user", "key"),)
