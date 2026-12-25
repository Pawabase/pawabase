"""Who sends sign-in mail, and the messages waiting to go or already gone."""

from __future__ import annotations

from tortoise import fields

from idhub.platform.fields import AnyJSONField, Stamped


class MailSender(Stamped):
    """Credentials sign-in mail goes out with: ``own`` (the project's, saved in Studio) or ``pawabase`` (Cloud's, with limits)."""

    name = fields.CharField(max_length=16, unique=True)
    #: The credentials as JSON, sealed with the instance's secret. Empty when only limits are set.
    sealed = fields.TextField(null=True)
    #: ``per_hour`` and ``per_month``, on ``pawabase`` only.
    limits = AnyJSONField(default=dict)

    class Meta:
        table = "mail_senders"


class AuthMail(Stamped):
    """One sign-in message. ``sealed`` holds its text (which carries a link or a code) and is cleared once it is sent or given up."""

    kind = fields.CharField(max_length=32)
    to = fields.CharField(max_length=320, db_index=True)
    subject = fields.CharField(max_length=500)
    sealed = fields.TextField(null=True)
    status = fields.CharField(max_length=12, default="queued")  # queued | sending | sent | failed
    via = fields.CharField(max_length=16, null=True)
    error = fields.CharField(max_length=500, null=True)
    attempts = fields.IntField(default=0)
    #: When it may be tried (again); while ``sending``, when a sender that died is taken over from.
    due_at = fields.DatetimeField()
    sent_at = fields.DatetimeField(null=True)

    class Meta:
        table = "auth_mails"
        indexes = (("status", "due_at"),)


class MailCount(Stamped):
    """How many messages went out with Pawabase's credentials in an hour (``2026-12-25T14``) or a month (``2026-12``), in UTC."""

    period = fields.CharField(max_length=13, unique=True)
    value = fields.BigIntField(default=0)

    class Meta:
        table = "mail_counts"
