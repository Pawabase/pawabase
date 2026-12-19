"""Data export and erasure requests, kept as proof without personal data."""

from __future__ import annotations

from tortoise import fields

from kessi.platform.fields import AnyJSONField, Stamped


class PrivacyRequest(Stamped):
    """A request about one person's data: an ``export`` of what is held about them, or ``erase`` to remove it.

    The record is kept as proof the request was handled, so it holds no personal data: the person's id, a hash of the email address
    they had, and counts of what was found or removed.
    """

    env = fields.CharField(max_length=63, db_index=True)
    kind = fields.CharField(max_length=16)
    status = fields.CharField(max_length=16, default="completed")
    subject_id = fields.CharField(max_length=26, db_index=True)
    subject_hash = fields.CharField(max_length=64)
    requested_by = fields.CharField(max_length=120, default="admin")
    result = AnyJSONField(default=dict)
    completed_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_privacy_requests"
        ordering = ["-id"]
