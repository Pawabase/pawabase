from __future__ import annotations

from tortoise import fields

from nesto.platform.fields import AnyJSONField, Stamped


class MailTemplate(Stamped):
    """A stored email template, rendered in Jinja2's sandbox.

    ``subject``, ``preheader``, ``html`` and ``text`` are the published version: what sending uses. Edits made in Studio's editor live in
    ``draft`` until they are published. ``design`` is the editor's document for the published version, so the visual editor can reopen it;
    a template without one was written as HTML.
    """

    env = fields.CharField(max_length=63, db_index=True)
    name = fields.CharField(max_length=128)
    description = fields.TextField(default="")
    subject = fields.CharField(max_length=255, default="")
    preheader = fields.CharField(max_length=255, default="")
    html = fields.TextField(default="")
    text = fields.TextField(default="")
    design = AnyJSONField(null=True)
    #: Unpublished edits: ``{subject, preheader, html, text, design, saved_at}``.
    draft = AnyJSONField(null=True)
    #: ``draft`` (never published), ``published`` or ``archived``.
    status = fields.CharField(max_length=12, default="published")
    category = fields.CharField(max_length=32, default="")
    tags = AnyJSONField(default=list)
    folder = fields.CharField(max_length=64, default="")
    favorite = fields.BooleanField(default=False)
    #: The values a template reads: ``[{name, description, sample}]``.
    variables = AnyJSONField(default=list)
    published_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_mail_templates"
        unique_together = (("env", "name"),)
        ordering = ["name"]


class MailTemplateVersion(Stamped):
    """One published version of a mail template, kept so an older one can be restored."""

    env = fields.CharField(max_length=63)
    template = fields.CharField(max_length=128)
    number = fields.IntField()
    subject = fields.CharField(max_length=255, default="")
    preheader = fields.CharField(max_length=255, default="")
    html = fields.TextField(default="")
    text = fields.TextField(default="")
    design = AnyJSONField(null=True)
    note = fields.CharField(max_length=255, default="")

    class Meta:
        table = "pb_mail_template_versions"
        unique_together = (("env", "template", "number"),)
        ordering = ["-number"]


class MailKit(Stamped):
    """An environment's shared email styling: brand, colour palettes, reusable blocks and template folders."""

    env = fields.CharField(max_length=63, unique=True)
    #: ``{font, text_color, link_color, background, content_background, accent, width, radius, logo}``.
    brand = AnyJSONField(default=dict)
    #: ``[{name, colors: [hex, …]}]``.
    palettes = AnyJSONField(default=list)
    #: ``[{id, name, kind: block|header|footer|signature, content}]``: editor content to insert.
    blocks = AnyJSONField(default=list)
    folders = AnyJSONField(default=list)

    class Meta:
        table = "pb_mail_kits"


class MailLog(Stamped):
    """A message: queued, being sent, or what became of it. It is both the log Studio shows and the queue the delivery loop works from."""

    env = fields.CharField(max_length=63, db_index=True)
    to = AnyJSONField(default=list)
    subject = fields.TextField(default="")
    template = fields.CharField(max_length=128, null=True)
    #: Waiting: ``queued``, ``scheduled``, ``sending``. Settled: ``sent``, ``suppressed``, ``canceled`` or ``failed`` (every attempt used
    #: up, or refused for good; it stays here to be retried by hand). Sendly then reports ``delivered``, ``bounced`` or ``complained``.
    status = fields.CharField(max_length=16, db_index=True)
    message_id = fields.CharField(max_length=255, null=True, db_index=True)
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
    attempts = fields.IntField(default=0)
    max_attempts = fields.IntField(default=1)
    retry_of = fields.CharField(max_length=26, null=True)
    scheduled_at = fields.DatetimeField(null=True)
    sent_at = fields.DatetimeField(null=True)
    #: When a queued message may be tried (again).
    next_attempt_at = fields.DatetimeField(null=True)
    #: Until when whoever is sending it holds it. Past that, its sender died and another takes over.
    claimed_until = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_mail_log"
        ordering = ["-id"]


class MailProvider(Stamped):
    """Where an environment's own mail goes (the old ``infra.mail`` block), sealed for the environment because it may hold a password."""

    env = fields.CharField(max_length=63, unique=True)
    sealed = fields.TextField()

    class Meta:
        table = "pb_mail_providers"


class MailUsage(Stamped):
    """How many delivery attempts were made in a month, for the plan's monthly limits."""

    #: ``emails`` or ``pawabase_emails`` (those that went through Pawabase's own sender).
    metric = fields.CharField(max_length=32)
    period = fields.CharField(max_length=7)  # 2026-12
    value = fields.BigIntField(default=0)

    class Meta:
        table = "pb_mail_usage"
        unique_together = (("metric", "period"),)
