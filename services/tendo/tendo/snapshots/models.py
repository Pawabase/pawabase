"""Saved copies of an environment and the schedule that takes them."""

from __future__ import annotations

from tortoise import fields

from tendo.platform.fields import AnyJSONField, Stamped


class BackupSnapshot(Stamped):
    """A saved copy of an environment, kept in the backup bucket."""

    env = fields.CharField(max_length=63, db_index=True)
    name = fields.CharField(max_length=160)
    note = fields.TextField(default="")
    #: ``manual``, ``scheduled`` or ``before-restore``.
    trigger = fields.CharField(max_length=16, default="manual")
    include = AnyJSONField(default=list)
    size_bytes = fields.IntField(default=0)
    checksum = fields.CharField(max_length=64, default="")
    storage_key = fields.CharField(max_length=255, default="")
    status = fields.CharField(max_length=16, default="complete")
    error = fields.TextField(null=True)
    counts = AnyJSONField(default=dict)
    #: A kept snapshot is never removed by retention.
    pinned = fields.BooleanField(default=False)
    #: When it was last read back and checked, and what came of it.
    verified_at = fields.DatetimeField(null=True)
    verified_ok = fields.BooleanField(null=True)
    verify_error = fields.TextField(null=True)

    class Meta:
        table = "pb_backup_snapshots"
        ordering = ["-id"]


class BackupSchedule(Stamped):
    env = fields.CharField(max_length=63, unique=True)
    enabled = fields.BooleanField(default=False)
    #: ``hourly``, ``daily`` or ``weekly``.
    frequency = fields.CharField(max_length=8, default="daily")
    hour = fields.IntField(default=3)
    weekday = fields.IntField(default=0)
    keep_last = fields.IntField(default=7)
    keep_days = fields.IntField(default=30)
    include = AnyJSONField(default=list)
    last_run_at = fields.DatetimeField(null=True)
    last_status = fields.CharField(max_length=16, default="")

    class Meta:
        table = "pb_backup_schedules"
