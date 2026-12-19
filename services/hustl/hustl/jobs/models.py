"""Background jobs: the queue, their history, the failed ones and the workers."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from hustl.platform.fields import AnyJSONField, Stamped


class JobRun(Model):
    """A queued job's lifecycle, recorded by job middleware for Studio.

    Sillo's queue holds the job itself; this row is its history.
    """

    id = fields.CharField(max_length=64, primary_key=True)
    env = fields.CharField(max_length=63)
    queue = fields.CharField(max_length=128, db_index=True)
    job = fields.CharField(max_length=128)
    target = fields.CharField(max_length=255, default="")
    source = fields.CharField(max_length=32, default="api")
    request_id = fields.CharField(max_length=64, null=True, db_index=True)
    status = fields.CharField(max_length=16, default="queued", db_index=True)
    attempts = fields.IntField(default=0)
    max_attempts = fields.IntField(default=1)
    payload = AnyJSONField(null=True)
    result = AnyJSONField(null=True)
    error = fields.TextField(null=True)
    available_at = fields.DatetimeField(null=True)
    started_at = fields.DatetimeField(null=True)
    finished_at = fields.DatetimeField(null=True)
    duration_ms = fields.FloatField(null=True)
    worker = fields.CharField(max_length=128, null=True)
    #: What the caller named the work, so asking for it twice makes one job.
    dedupe_key = fields.CharField(max_length=200, null=True)

    class Meta:
        table = "pb_job_runs"
        unique_together = (("env", "dedupe_key"),)
        ordering = ["-created_at"]


class FailedJobRecord(Stamped):
    """Sillo's failed-job store, persisted (see ``hustl.jobs.failed``)."""

    job_id = fields.CharField(max_length=64, db_index=True)
    queue = fields.CharField(max_length=128, db_index=True)
    job_class = fields.CharField(max_length=255)
    payload = fields.TextField()
    exception = fields.TextField()
    failed_at = fields.FloatField()

    class Meta:
        table = "pb_failed_jobs"
        ordering = ["-id"]


class WorkerHeartbeat(Stamped):
    """A queue worker or scheduler process, as last seen."""

    name = fields.CharField(max_length=255, unique=True)
    kind = fields.CharField(max_length=16, default="worker")
    queues = AnyJSONField(default=list)
    status = fields.CharField(max_length=16, default="running")
    concurrency = fields.IntField(default=1)
    processed = fields.IntField(default=0)
    started_at = fields.DatetimeField(null=True)
    last_seen = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_workers"
        ordering = ["-last_seen"]


class QueuedJob(Model):
    """Work waiting or running. A worker claims a row with ``SKIP LOCKED`` and holds it until ``reserved_until``; it is deleted when the
    job settles, and taken by another worker when the one that held it died.

    ``params`` is what the job was asked to do, kept whole (``JobRun.payload`` is cut for display).
    """

    id = fields.CharField(max_length=64, primary_key=True)
    env = fields.CharField(max_length=63)
    queue = fields.CharField(max_length=128)
    job = fields.CharField(max_length=128)
    params = AnyJSONField(default=dict)
    available_at = fields.DatetimeField()
    reserved_until = fields.DatetimeField(null=True)
    reserved_by = fields.CharField(max_length=128, null=True)
    deliveries = fields.IntField(default=0)

    class Meta:
        table = "pb_job_queue"
        indexes = (("queue", "available_at"), ("env", "queue"))
