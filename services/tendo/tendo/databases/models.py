"""The list of database backups and what happened to them. A restore never touches these tables."""

from __future__ import annotations

from tortoise import fields

from tendo.platform.fields import AnyJSONField, Stamped


class DatabaseBackup(Stamped):
    """One backup of the whole instance: a dump of every service's database, taken as one set.

    The owner is copied in when the backup is made, so the list still names it later.
    """

    project_id = fields.CharField(max_length=64, db_index=True)
    project_slug = fields.CharField(max_length=63, default="")
    project_name = fields.CharField(max_length=120, default="")
    owner_ref = fields.CharField(max_length=64, default="")
    owner_slug = fields.CharField(max_length=63, default="")
    owner_name = fields.CharField(max_length=120, default="")
    #: ``scheduled``, ``manual``, ``before-restore`` or ``pause``.
    trigger = fields.CharField(max_length=16, default="scheduled")
    note = fields.CharField(max_length=300, default="")
    #: ``running``, ``complete``, ``failed`` or ``deleted``.
    status = fields.CharField(max_length=12, default="running")
    #: The folder of the set in the bucket, and its manifest.
    storage_key = fields.CharField(max_length=400, default="")
    manifest_key = fields.CharField(max_length=400, default="")
    #: One entry per database: ``service``, ``database``, ``key``, ``sha256`` (of the stored file), ``dump_bytes``, ``stored_bytes``,
    #: ``schemas``, ``taken_at``.
    files = AnyJSONField(default=list)
    #: The sizes of the whole set: dumped, and stored (sealed).
    dump_bytes = fields.BigIntField(default=0)
    stored_bytes = fields.BigIntField(default=0)
    #: SHA-256 of the manifest, which holds each file's own.
    sha256 = fields.CharField(max_length=64, default="")
    encrypted = fields.BooleanField(default=True)
    #: ``service.schema``, and rows per ``service.schema.table`` as Postgres estimated them.
    schemas = AnyJSONField(default=list)
    counts = AnyJSONField(default=dict)
    pg_version = fields.CharField(max_length=40, default="")
    pawabase_version = fields.CharField(max_length=24, default="")
    error = fields.TextField(default="")
    started_at = fields.DatetimeField(null=True)
    finished_at = fields.DatetimeField(null=True)
    verified_at = fields.DatetimeField(null=True)
    verify_status = fields.CharField(max_length=12, default="")
    verify_detail = fields.TextField(default="")
    #: A pinned backup is never removed by retention.
    pinned = fields.BooleanField(default=False)

    class Meta:
        table = "pb_database_backups"
        ordering = ["-id"]


class DatabaseBackupLog(Stamped):
    """One line per thing that happened: taken, failed, checked, restored, removed, rescheduled. Outlives the backup it is about."""

    project_id = fields.CharField(max_length=64, db_index=True)
    project_slug = fields.CharField(max_length=63, default="")
    owner_slug = fields.CharField(max_length=63, default="")
    backup_id = fields.CharField(max_length=26, default="")
    #: ``backup``, ``restore``, ``check``, ``cleanup`` or ``schedule``.
    kind = fields.CharField(max_length=12, default="backup")
    #: ``info``, ``ok``, ``warn`` or ``error``.
    level = fields.CharField(max_length=8, default="info")
    message = fields.CharField(max_length=400, default="")
    #: ``schedule``, a person's email, or ``system``.
    actor = fields.CharField(max_length=120, default="system")
    detail = AnyJSONField(default=dict)

    class Meta:
        table = "pb_database_backup_logs"
        ordering = ["-id"]
