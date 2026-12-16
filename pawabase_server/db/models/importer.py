"""Moving a project in from Supabase or Appwrite: one record per attempt (see ``importer/``)."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from pawabase_server.core.records import ulid_pk
from pawabase_server.db.fields import AnyJSONField


class ImportRun(Model):
    """One move from another platform into an environment.

    ``state``: ``ready`` (read and planned, nothing changed yet), ``queued``, ``running``, ``done``, ``failed`` or
    ``cancelled`` (a person stopped it; what was copied stays). ``credentials`` and ``secrets`` are sealed with the
    installation's key and cleared once the run is done or deleted. ``snapshot`` is what was read (``importer.model``),
    with the names the move uses; ``files`` the ``.pwa`` it writes; ``plan`` what deploying them changes; ``progress`` and
    ``results`` each step's counts.
    """

    id = ulid_pk()
    env = fields.CharField(max_length=63, db_index=True)
    source = fields.CharField(max_length=16)
    project = fields.CharField(max_length=200, default="")
    state = fields.CharField(max_length=10, default="ready", db_index=True)
    credentials = fields.TextField(default="")
    secrets = fields.TextField(default="")
    snapshot = AnyJSONField(default=dict)
    files = AnyJSONField(default=dict)
    plan = AnyJSONField(default=dict)
    parts = AnyJSONField(default=list)
    progress = AnyJSONField(default=dict)
    results = AnyJSONField(default=dict)
    #: The definitions are deployed: running again only copies.
    deployed = fields.BooleanField(default=False)
    #: The environment snapshot taken before anything changed, to undo the move.
    backup_snapshot_id = fields.CharField(max_length=26, null=True)
    error = fields.TextField(default="")
    actor = fields.CharField(max_length=200, default="")
    started_at = fields.DatetimeField(null=True)
    finished_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_import_runs"
