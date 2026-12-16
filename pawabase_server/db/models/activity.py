"""What happened: runs, events, deliveries, jobs and metrics, for inspection."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from pawabase_server.core.records import ulid_pk
from pawabase_server.db.fields import AnyJSONField


class RequestLog(Model):
    """One persisted data-plane request and its structured trace notes."""

    id = ulid_pk()
    request_id = fields.CharField(max_length=64, db_index=True)
    service = fields.CharField(max_length=32, db_index=True)
    env = fields.CharField(max_length=63, db_index=True)
    method = fields.CharField(max_length=16)
    path = fields.TextField()
    route = fields.CharField(max_length=512, null=True)
    status = fields.IntField(db_index=True)
    duration_ms = fields.FloatField(default=0)
    started_at = fields.CharField(max_length=40, db_index=True)
    role = fields.CharField(max_length=64, null=True)
    user = fields.CharField(max_length=255, null=True)
    ip = fields.CharField(max_length=64, null=True)
    #: ISO 3166-1 alpha-2 code of the caller's country (empty when it could not be told: a private address, or no source set up).
    country = fields.CharField(max_length=2, null=True)
    user_agent = fields.TextField(null=True)
    error = fields.TextField(null=True)
    notes = AnyJSONField(default=dict)
    #: Bytes of request body received and of response body sent (empty on rows written before these were counted).
    bytes_in = fields.BigIntField(null=True)
    bytes_out = fields.BigIntField(null=True)

    class Meta:
        table = "pb_request_logs"
        ordering = ["-id"]


class FlowRun(Model):
    """One execution of a flow, with its step trace."""

    id = fields.CharField(max_length=32, primary_key=True)
    env = fields.CharField(max_length=63)
    flow = fields.CharField(max_length=128, db_index=True)
    trigger = fields.CharField(max_length=32)
    status = fields.CharField(max_length=16)
    input = AnyJSONField(null=True)
    output = AnyJSONField(null=True)
    error = fields.TextField(null=True)
    trace = AnyJSONField(default=list)
    logs = AnyJSONField(default=list)
    duration_ms = fields.FloatField(default=0)
    request_id = fields.CharField(max_length=64, null=True)
    job_id = fields.CharField(max_length=64, null=True)

    class Meta:
        table = "pb_flow_runs"
        ordering = ["-created_at"]


class EventLog(Model):
    """A published event and what consumed it."""

    id = ulid_pk()
    event_id = fields.CharField(max_length=64, unique=True, db_index=True)
    env = fields.CharField(max_length=63)
    name = fields.CharField(max_length=128, db_index=True)
    source = fields.CharField(max_length=32)
    actor = fields.CharField(max_length=255, null=True)
    payload = AnyJSONField(null=True)
    request_id = fields.CharField(max_length=64, null=True)
    occurred_at = fields.CharField(max_length=40)
    consumers = AnyJSONField(default=list)
    #: Set once every consumer has been handed its work. A row without it is resumed by a retry, skipping consumers already served.
    routed_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_event_log"
        ordering = ["-id"]


class WebhookDelivery(Model):
    """One attempt series to deliver an event to an outbound webhook."""

    id = ulid_pk()
    endpoint = fields.ForeignKeyField(
        "models.WebhookEndpoint", related_name="deliveries", on_delete=fields.CASCADE
    )
    event_id = fields.CharField(max_length=64, db_index=True)
    event = fields.CharField(max_length=128)
    payload = AnyJSONField(null=True)
    status = fields.CharField(max_length=16, default="pending")
    attempts = fields.IntField(default=0)
    response_status = fields.IntField(null=True)
    response_body = fields.TextField(null=True)
    error = fields.TextField(null=True)
    duration_ms = fields.FloatField(null=True)
    delivered_at = fields.DatetimeField(null=True)
    #: When the next attempt is scheduled, while the delivery is retrying.
    next_attempt_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_webhook_deliveries"
        ordering = ["-id"]


class InboundCall(Model):
    """One call to an inbound webhook: what arrived, whether it was let in, and what it started.

    ``status`` is ``accepted`` (verified and handed to its event or flow), ``rejected`` (refused before anything ran: a bad
    signature, a body too large) or ``failed`` (verified, but its event or flow could not be started). The signature itself is
    never kept, only whether one came. ``body`` keeps up to :data:`BODY_KEPT` bytes; a longer one is ``truncated`` and cannot
    be replayed.
    """

    id = ulid_pk()
    env = fields.CharField(max_length=63, db_index=True)
    hook = fields.CharField(max_length=128, db_index=True)
    status = fields.CharField(max_length=16, db_index=True)
    http_status = fields.IntField()
    error = fields.TextField(null=True)
    headers = AnyJSONField(default=dict)
    body = fields.TextField(null=True)
    body_bytes = fields.IntField(default=0)
    truncated = fields.BooleanField(default=False)
    target_type = fields.CharField(max_length=16, default="")
    target = fields.CharField(max_length=255, default="")
    result = AnyJSONField(null=True)
    ip = fields.CharField(max_length=64, null=True)
    #: The call this one replays, when it was sent again from Studio.
    replay_of = fields.CharField(max_length=26, null=True)

    class Meta:
        table = "pb_inbound_calls"
        ordering = ["-id"]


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

    class Meta:
        table = "pb_job_runs"
        ordering = ["-created_at"]


class FailedJobRecord(Model):
    """Sillo's failed-job store, persisted (see ``pawabase_server.automation.jobs.failed``)."""

    id = ulid_pk()
    job_id = fields.CharField(max_length=64, db_index=True)
    queue = fields.CharField(max_length=128, db_index=True)
    job_class = fields.CharField(max_length=255)
    payload = fields.TextField()
    exception = fields.TextField()
    failed_at = fields.FloatField()

    class Meta:
        table = "pb_failed_jobs"
        ordering = ["-id"]


class MetricCounter(Model):
    """A per-minute counter written by ``metric.increment`` and platform code."""

    id = ulid_pk()
    env = fields.CharField(max_length=63)
    name = fields.CharField(max_length=128, db_index=True)
    tags = fields.CharField(max_length=512, default="")
    window = fields.DatetimeField(index=True)
    value = fields.FloatField(default=0)
    count = fields.IntField(default=0)

    class Meta:
        table = "pb_metrics"
        unique_together = (("env", "name", "tags", "window"),)
        ordering = ["-window"]


class MailLog(Model):
    """A message sent (or suppressed) through an environment's mail settings."""

    id = ulid_pk()
    env = fields.CharField(max_length=63)
    to = AnyJSONField(default=list)
    subject = fields.CharField(max_length=255, default="")
    template = fields.CharField(max_length=128, null=True)
    #: ``sent``, ``failed``, ``suppressed``, ``scheduled`` or ``canceled``.
    status = fields.CharField(max_length=16)
    message_id = fields.CharField(max_length=255, null=True)
    error = fields.TextField(null=True)
    source = fields.CharField(max_length=32, default="api")
    # What was sent, kept so Studio can show it, retry it, or send it later.
    from_email = fields.CharField(max_length=255, null=True)
    reply_to = fields.CharField(max_length=255, null=True)
    cc = AnyJSONField(null=True)
    bcc = AnyJSONField(null=True)
    html = fields.TextField(null=True)
    text = fields.TextField(null=True)
    data = AnyJSONField(null=True)
    #: ``[{filename, content_type, size, content}]``: content is base64.
    attachments = AnyJSONField(null=True)
    provider_response = AnyJSONField(null=True)
    attempts = fields.IntField(default=1)
    retry_of = fields.CharField(max_length=26, null=True)
    scheduled_at = fields.DatetimeField(null=True)
    sent_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_mail_log"
        ordering = ["-id"]


class WorkerHeartbeat(Model):
    """A queue worker or scheduler process, as last seen."""

    id = ulid_pk()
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


class ScheduleRun(Model):
    """One firing of a schedule: when, what happened, and the job it queued (whose outcome, timing and error are on its JobRun).

    Keyed by environment and schedule name rather than the schedule's row, so the history outlives the schedule being saved again (a
    version, a promotion). A flow with its own schedule trigger is ``flow:<name>``. The newest 200 per schedule are kept.
    """

    id = ulid_pk()
    env = fields.CharField(max_length=63)
    schedule = fields.CharField(max_length=200)
    fired_at = fields.DatetimeField(auto_now_add=True)
    #: ``queued`` (a job was queued), ``emitted`` (an event), ``skipped`` (the last run was still going), ``limit`` (this month's flow
    #: runs are used up), ``failed`` (it could not be fired).
    status = fields.CharField(max_length=16)
    manual = fields.BooleanField(default=False)
    job_id = fields.CharField(max_length=64, null=True)
    error = fields.TextField(null=True)

    class Meta:
        table = "pb_schedule_runs"
        indexes = (("env", "schedule", "fired_at"),)
