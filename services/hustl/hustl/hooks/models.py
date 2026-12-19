"""Webhooks: endpoints events are sent to, hooks others call, and what went through both."""

from __future__ import annotations

from tortoise import fields

from hustl.definitions.models import Definition
from hustl.platform.fields import AnyJSONField, Stamped


class WebhookEndpoint(Definition):
    """An outbound webhook: events POSTed, signed, to a URL."""

    url = fields.CharField(max_length=2048)
    events = AnyJSONField(default=list)
    secret_ciphertext = fields.TextField()
    headers = AnyJSONField(default=dict)
    enabled = fields.BooleanField(default=True)
    max_attempts = fields.IntField(default=5)

    class Meta:
        table = "pb_webhooks"
        unique_together = (("env", "name"),)
        ordering = ["name"]


class WebhookDelivery(Stamped):
    """One attempt series to deliver an event to an outbound webhook."""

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


class InboundHook(Definition):
    """An inbound webhook: a URL third parties call.

    Attributes:
        slug: The URL segment (``/hooks/v1/<slug>``).
        verification: ``none``, ``hmac-sha256``, ``hmac-sha512``, ``hmac-sha256-ts`` (HMAC-SHA256
            of ``<timestamp>.<body>``, as Bachs signs), ``pawabase`` or ``token``.
        signature_header: Where the signature (or token) arrives.
        target_type: ``event`` (publish ``target``) or ``flow``.
    """

    slug = fields.CharField(max_length=128)
    verification = fields.CharField(max_length=20, default="hmac-sha256")
    signature_header = fields.CharField(max_length=128, default="x-signature")
    secret_ciphertext = fields.TextField(null=True)
    target_type = fields.CharField(max_length=16, default="event")
    target = fields.CharField(max_length=255)
    enabled = fields.BooleanField(default=True)
    received = fields.IntField(default=0)
    last_received_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_inbound_hooks"
        unique_together = (("env", "slug"),)
        ordering = ["slug"]


class InboundCall(Stamped):
    """One call to an inbound webhook: what arrived, whether it was let in, and what it started.

    ``status`` is ``accepted`` (verified and handed to its event or flow), ``rejected`` (refused before anything ran: a bad
    signature, a body too large) or ``failed`` (verified, but its event or flow could not be started). The signature itself is
    never kept, only whether one came. ``body`` keeps up to :data:`BODY_KEPT` bytes; a longer one is ``truncated`` and cannot
    be replayed.
    """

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
