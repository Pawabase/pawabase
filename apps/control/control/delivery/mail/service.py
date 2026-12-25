"""Mail for the project: which provider sends it, the queue it waits in, and what became of it.

The project brings its own provider, saved in Studio (``PUT /mail/v1/manage/mail/provider``). Without one it falls back to
``PAWABASE_MAIL_*`` variables, then to the instance's own sender (``CONTROL_SENDLY_KEY`` or ``CONTROL_MAIL_*``). Without a host, messages are
suppressed (Sillo's ``suppress_send``) and still logged, so development works with no mail server and Studio shows what would have gone out.

The mail log is the queue: a message is written down before anything is sent. ``enqueue`` leaves it for the delivery loop, which claims
rows with ``SKIP LOCKED``, retries with a growing delay and leaves what it gives up on as ``failed``. ``send`` (Studio's composer and test)
delivers within the request, because the person waits for the outcome.

Stored templates render in Jinja2's sandbox: templates are written in Studio and must not reach Python internals.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import smtplib
import time
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from email.utils import formataddr, parseaddr
from typing import Any

from gatekit import span
from jinja2.sandbox import SandboxedEnvironment
from sillo.helpers.concurrency import run_in_threadpool
from sillo.mail import EmailResult, MailClient, MailConfig
from tortoise import connections

from control.container import Control
from control.delivery import envvars
from control.delivery.mail.models import MailLog, MailTemplate
from control.delivery.mail.provider import MASK
from control.delivery.mail.sendly import SendlyClient, key_mode
from control.delivery.mail.usage import QuotaExceeded, consume
from control.delivery.state import State, load

logger = logging.getLogger("control.mail")

_jinja = SandboxedEnvironment(autoescape=True)

#: How long a sender holds a message. Past that it is taken to have died, and another takes over.
LEASE = timedelta(minutes=10)
#: How often a queued message is tried before it is left as ``failed``.
MAX_ATTEMPTS = 3
#: Seconds before the second attempt; doubled each time.
RETRY_DELAY = 5
#: Messages one process sends at the same time.
SENDERS = 8

CLAIM = """
UPDATE pb_mail_log SET status = 'sending', attempts = attempts + 1, claimed_until = $2, updated_at = $1
WHERE id = (
    SELECT id FROM pb_mail_log
    WHERE (status = 'queued' AND next_attempt_at <= $1)
       OR (status = 'scheduled' AND scheduled_at <= $1)
       OR (status = 'sending' AND claimed_until < $1 AND attempts < max_attempts)
    ORDER BY COALESCE(next_attempt_at, scheduled_at) LIMIT 1 FOR UPDATE SKIP LOCKED
)
RETURNING id
"""
ABANDONED = """
UPDATE pb_mail_log SET status = 'failed', error = 'interrupted while it was being sent', claimed_until = NULL, updated_at = $1
WHERE status = 'sending' AND claimed_until < $1 AND attempts >= max_attempts
"""


class MailManager:
    def __init__(self, control: Control) -> None:
        self.control = control
        self._clients: dict[tuple[str, ...], Any] = {}
        #: An SMTP client holds one connection, so it carries one message at a time.
        self._locks: dict[int, asyncio.Lock] = {}
        #: Set when a message is queued, so the loop in this process does not wait for its next look.
        self.waiting = asyncio.Event()

    def _text(self, state: State, key: str, fallback: str) -> str:
        """``<ENV>_<KEY>`` from the process environment (secret references resolved), else *fallback*."""
        return str(state.resolve(envvars.get(key)) or fallback or "")

    def _stored(self, state: State) -> dict[str, Any]:
        """The provider saved on the environment in Studio, with secret references resolved; empty when none."""
        raw = self._saved(state)
        return raw if raw.get("host") and raw.get("kind") != "sendly" else {}

    def _saved(self, state: State) -> dict[str, Any]:
        """Everything saved on the environment's mail provider, with secret references resolved."""
        return {
            key: state.resolve(value)
            for key, value in state.mail.items()
        }

    def sendly_account(self, state: State) -> dict[str, Any]:
        """The environment's own Sendly account (saved in Studio as ``kind: sendly``, or ``<ENV>_SENDLY_KEY``); empty when it has none."""
        saved = self._saved(state)
        if saved.get("kind") == "sendly" and saved.get("api_key"):
            return {
                "key": str(saved["api_key"]),
                "from": saved.get("from") or "",
                "reply_to": saved.get("reply_to") or "",
                "suppress": bool(saved.get("suppress")),
                "webhook_secret": str(saved.get("webhook_secret") or ""),
                "source": "saved",
            }
        key = self._text(state, "SENDLY_KEY", "")
        if key:
            return {
                "key": key,
                "from": self._text(state, "SENDLY_FROM", ""),
                "reply_to": self._text(state, "MAIL_REPLY_TO", ""),
                "suppress": envvars.boolean("MAIL_SUPPRESS", False),
                "webhook_secret": self._text(state, "SENDLY_WEBHOOK_SECRET", ""),
                "source": "environment",
            }
        return {}

    def provider(self, state: State) -> str:
        """Who sends this environment's mail: ``sendly`` (the environment's own Sendly account), ``own`` (an SMTP service saved in Studio,
        or ``<ENV>_MAIL_HOST``), ``pawabase`` (the server's own service for environments without one: Sendly when ``CONTROL_SENDLY_KEY``
        is set, else the ``CONTROL_MAIL_*`` SMTP service; limited by ``max_pawabase_emails_per_month``), or ``none`` (nothing is sent;
        messages are logged)."""
        saved = self._saved(state)
        if saved.get("kind") == "sendly":
            return "sendly" if self.sendly_account(state) else "none"
        if saved.get("host") or envvars.get("MAIL_HOST"):
            return "own"
        if self.sendly_account(state):
            return "sendly"
        settings = self.control.settings
        return "pawabase" if (settings.sendly_key or settings.mail_host) else "none"

    def transport(self, state: State) -> str:
        """``sendly`` when this environment's mail goes out through Sendly's API, else ``smtp``."""
        provider = self.provider(state)
        if provider == "sendly" or (provider == "pawabase" and self.control.settings.sendly_key):
            return "sendly"
        return "smtp"

    def _pawabase_sender(
        self, from_email: str | None, reply_to: str | None
    ) -> tuple[str, str | None]:
        """Pawabase's mailbox sends as itself only: the sender's name is kept on Pawabase's address and its own address becomes
        the reply-to, so replies still reach the app's owner."""
        settings = self.control.settings
        own = settings.sendly_from if settings.sendly_key else settings.mail_from
        own_name, address = parseaddr(own or settings.mail_from or "")
        name, wanted = parseaddr(from_email or "")
        return formataddr((name or own_name, address)), reply_to or wanted or None

    def _config(self, state: State) -> MailConfig:
        """The environment's SMTP service: the provider saved in Studio, else variables.

        A host saved on the environment wins. Without one, ``<ENV>_MAIL_*`` beats ``CONTROL_MAIL_*``.
        """
        stored = self._stored(state)
        if stored:
            port = int(stored.get("port") or 587)
            use_ssl = bool(stored.get("use_ssl", port == 465))
            return MailConfig(
                smtp_host=stored["host"],
                smtp_port=port,
                smtp_username=stored.get("username") or None,
                smtp_password=stored.get("password") or None,
                use_ssl=use_ssl,
                use_tls=bool(stored.get("use_tls", not use_ssl and port == 587)),
                default_from=stored.get("from") or "no-reply@pawabase.local",
                default_reply_to=stored.get("reply_to") or None,
                suppress_send=bool(stored.get("suppress")),
                template_directory=None,
            )
        settings = self.control.settings
        host = self._text(state, "MAIL_HOST", settings.mail_host)
        port = envvars.integer("MAIL_PORT", settings.mail_port or 587)
        ssl_default = settings.mail_use_ssl if settings.mail_use_ssl is not None else port == 465
        use_ssl = envvars.boolean("MAIL_USE_SSL", ssl_default)
        tls_default = (
            settings.mail_use_tls
            if settings.mail_use_tls is not None
            else not use_ssl and port == 587
        )
        return MailConfig(
            smtp_host=host or "localhost",
            smtp_port=port,
            smtp_username=self._text(state, "MAIL_USERNAME", settings.mail_username) or None,
            smtp_password=self._text(state, "MAIL_PASSWORD", settings.mail_password) or None,
            use_ssl=use_ssl,
            use_tls=envvars.boolean("MAIL_USE_TLS", tls_default),
            default_from=self._text(state, "MAIL_FROM", settings.mail_from)
            or "no-reply@pawabase.local",
            default_reply_to=self._text(state, "MAIL_REPLY_TO", settings.mail_reply_to) or None,
            suppress_send=not host
            or envvars.boolean("MAIL_SUPPRESS", settings.mail_suppress),
            template_directory=None,
        )

    #: Setting, its variable key, and the settings attribute that holds the deployment-wide value.
    FIELDS = (
        ("host", "MAIL_HOST", "mail_host"),
        ("port", "MAIL_PORT", "mail_port"),
        ("username", "MAIL_USERNAME", "mail_username"),
        ("password", "MAIL_PASSWORD", "mail_password"),
        ("use_ssl", "MAIL_USE_SSL", "mail_use_ssl"),
        ("use_tls", "MAIL_USE_TLS", "mail_use_tls"),
        ("from", "MAIL_FROM", "mail_from"),
        ("reply_to", "MAIL_REPLY_TO", "mail_reply_to"),
        ("suppress", "MAIL_SUPPRESS", "mail_suppress"),
    )

    def describe(self, state: State) -> dict[str, Any]:
        """The mail setup an environment actually has, and which variable each part comes from.

        Never contains the password: only whether one is set.
        """
        config = self._config(state)
        settings = self.control.settings
        prefix = envvars.PREFIX
        stored = self._stored(state)
        host = stored.get("host") or self._text(state, "MAIL_HOST", settings.mail_host)
        effective = {
            "host": host,
            "port": config.smtp_port,
            # Postmark's login is its token: never shown.
            "username": "" if config.smtp_username == config.smtp_password else config.smtp_username or "",
            "password": bool(config.smtp_password),
            "use_ssl": config.use_ssl,
            "use_tls": config.use_tls,
            "from": config.default_from,
            "reply_to": config.default_reply_to or "",
            "suppress": config.suppress_send and bool(stored.get("suppress"))
            if stored
            else envvars.boolean("MAIL_SUPPRESS", settings.mail_suppress),
        }
        rows = []
        for name, key, attribute in self.FIELDS:
            default = type(settings).model_fields[attribute].default
            if stored:
                source = "saved"
            elif envvars.get(key) is not None:
                source = "environment"
            elif getattr(settings, attribute) != default:
                source = "deployment"
            else:
                source = "default"
            rows.append(
                {
                    "setting": name,
                    "value": effective[name],
                    "source": source,
                    "variable": f"{prefix}_{key}",
                    "global_variable": f"CONTROL_{key}",
                }
            )
        provider = self.provider(state)
        if provider == "pawabase":
            # The server's own service is Pawabase's: its host and login are not the environment's to see.
            for row in rows:
                if row.get("setting") in (
                    "host",
                    "username",
                    "password",
                    "port",
                    "use_ssl",
                    "use_tls",
                ):
                    row["value"] = "Pawabase mail" if row["setting"] == "host" else None
                    row["source"] = "pawabase"
                    row.pop("global_variable", None)
        transport = self.transport(state)
        own = self.sendly_account(state)
        sendly = None
        if transport == "sendly":
            key = own["key"] if own else settings.sendly_key
            sendly = {
                "mode": key_mode(key),
                "from": own.get("from") if own else settings.sendly_from,
                "reply_to": own.get("reply_to") if own else "",
                "source": own.get("source", "pawabase") if own else "pawabase",
                "webhook": bool(own.get("webhook_secret"))
                if own
                else bool(settings.sendly_webhook_secret),
            }
        return {
            "configured": bool(effective["host"]) or transport == "sendly",
            "provider": provider,
            "transport": transport,
            "sendly": sendly,
            "suppressed": bool(own.get("suppress"))
            if transport == "sendly"
            else config.suppress_send,
            "settings": rows,
            "source": "saved" if stored else ("variables" if host else "none"),
            "environment_prefix": f"{prefix}_MAIL_",
        }

    def sendly_client(self, state: State) -> SendlyClient:
        """The Sendly account this environment's mail goes through: its own, else Pawabase's."""
        own = self.sendly_account(state)
        settings = self.control.settings
        key = own["key"] if own else settings.sendly_key
        digest = hashlib.sha256(key.encode()).hexdigest()[
            :16
        ]  # the key itself is never a dictionary key we could print
        cache = ("sendly", digest, settings.sendly_base_url)
        client = self._clients.get(cache)
        if client is None:
            client = self._clients[cache] = SendlyClient(
                key, base_url=settings.sendly_base_url, timeout=settings.sendly_timeout
            )
        return client

    def client(self, state: State) -> MailClient | SendlyClient:
        if self.transport(state) == "sendly":
            return self.sendly_client(state)
        config = self._config(state)
        key = (repr(sorted(vars(config).items())))
        client = self._clients.get(key)
        if client is None:
            client = self._clients[key] = MailClient(config)
        return client

    @staticmethod
    def render_source(
        subject: str, html: str | None, text: str | None, data: Mapping[str, Any]
    ) -> tuple[str, str | None, str | None]:
        """Render a subject and bodies in the sandbox, for a stored template or a draft being previewed."""
        return (
            _jinja.from_string(subject or "").render(**data),
            _jinja.from_string(html).render(**data) if html else None,
            _jinja.from_string(text).render(**data) if text else None,
        )

    async def render(
        self, state: State, template: str, data: Mapping[str, Any]
    ) -> tuple[str, str | None, str | None]:
        stored = await MailTemplate.get_or_none(name=template)
        if stored is None:
            raise KeyError(f"no mail template {template!r}")
        if getattr(stored, "status", "published") == "draft" and not (stored.html or stored.text):
            raise KeyError(f"mail template {template!r} has not been published yet")
        return self.render_source(
            stored.subject, stored.html, stored.text, dict(data)
        )

    async def _deliver(
        self,
        state: State,
        *,
        to: list[str],
        subject: str,
        html: str | None,
        text: str | None,
        from_email: str | None = None,
        reply_to: str | None = None,
        cc: list[str] | None = None,
        bcc: list[str] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        label: str = "",
        idempotency_key: str | None = None,
    ):
        # Every delivery attempt counts against the plan's monthly emails, a retry too: a provider charges for it.
        await consume(state, "max_emails_per_month")
        provider = self.provider(state)
        if provider == "pawabase":
            # Pawabase's own service has its own, smaller allowance, and sends from Pawabase's address.
            await consume(state, "max_pawabase_emails_per_month")
            saved = self._saved(state)
            if not from_email:
                from_email, reply_to = saved.get("from"), reply_to or saved.get("reply_to")
            from_email, reply_to = self._pawabase_sender(from_email, reply_to)
        files = [
            {
                "filename": item["filename"],
                "content": base64.b64decode(item.get("content") or ""),
                "content_type": item.get("content_type") or None,
            }
            for item in attachments or []
        ]
        with span("mail", f"send {label or subject}"[:200], recipients=len(to)):
            if self.transport(state) == "sendly":
                own = self.sendly_account(state)
                if own.get("suppress"):
                    # "Log but never send": the message is recorded as suppressed, and Sendly is not called.
                    return EmailResult(
                        success=True,
                        message_id="",
                        to=to,
                        subject=subject,
                        provider_response={"provider": "sendly", "suppressed": True},
                    )
                return await self.sendly_client(state).send_email(
                    to=to,
                    subject=subject,
                    body=text or "",
                    html_body=html,
                    from_email=from_email or own.get("from") or None,
                    reply_to=reply_to or own.get("reply_to") or None,
                    cc=cc or None,
                    bcc=bcc or None,
                    attachments=files or None,
                    idempotency_key=idempotency_key,
                )
            client = self.client(state)
            async with self._locks.setdefault(id(client), asyncio.Lock()):
                return await client.send_email(
                    to=to,
                    subject=subject,
                    body=text or "",
                    html_body=html,
                    from_email=from_email or None,
                    reply_to=reply_to or None,
                    cc=cc or None,
                    bcc=bcc or None,
                    attachments=files or None,
                )

    @staticmethod
    def _status(result) -> str:
        if bool((result.provider_response or {}).get("suppressed")):
            return "suppressed"
        return "sent" if result.success else "failed"

    async def _compose(
        self,
        state: State,
        to: list[str],
        subject: str = "",
        *,
        text: str | None = None,
        html: str | None = None,
        template: str | None = None,
        data: Mapping[str, Any] | None = None,
        source: str = "api",
        from_email: str | None = None,
        reply_to: str | None = None,
        cc: list[str] | None = None,
        bcc: list[str] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        retry_of: str | None = None,
    ) -> dict[str, Any]:
        """The log entry of a message. A template is rendered here, so a message that waits goes out as it was when it was asked for."""
        if not to:
            raise ValueError("a message needs at least one recipient")
        if template:
            rendered_subject, rendered_html, rendered_text = await self.render(
                state, template, data or {}
            )
            subject = subject or rendered_subject
            html = html or rendered_html
            text = text or rendered_text
        return {
            "to": to,
            "subject": subject,
            "template": template,
            "source": source,
            "from_email": from_email or None,
            "reply_to": reply_to or None,
            "cc": cc or None,
            "bcc": bcc or None,
            "html": html,
            "text": text,
            "data": dict(data) if data else None,
            "attachments": list(attachments) if attachments else None,
            "retry_of": retry_of,
        }

    async def _schedule(self, message: dict[str, Any], at: datetime | None) -> MailLog | None:
        if at is None or at <= datetime.now(UTC):
            return None
        return await MailLog.create(
            **message, status="scheduled", scheduled_at=at, max_attempts=MAX_ATTEMPTS
        )

    async def enqueue(
        self, state: State, to: list[str], subject: str = "", *, scheduled_at: datetime | None = None, **message: Any
    ) -> MailLog:
        """Write a message down for the delivery loop. It is sent after this returns, whatever happens to the caller."""
        entry = await self._compose(state, to, subject, **message)
        row = await self._schedule(entry, scheduled_at)
        if row is None:
            row = await MailLog.create(
                **entry, status="queued", next_attempt_at=datetime.now(UTC), max_attempts=MAX_ATTEMPTS
            )
            self.waiting.set()
        return row

    async def send(
        self, state: State, to: list[str], subject: str = "", *, scheduled_at: datetime | None = None, **message: Any
    ) -> dict[str, Any]:
        """Send a message now and say how it went, or store it to send at *scheduled_at*.

        Every message is logged with what it carried, so Studio can show it again, retry it or cancel it before it is sent.

        Raises:
            RuntimeError: It was not sent. The log says why.
        """
        entry = await self._compose(state, to, subject, **message)
        waiting = await self._schedule(entry, scheduled_at)
        if waiting is not None:
            return {
                "id": waiting.id,
                "scheduled": True,
                "scheduled_at": waiting.scheduled_at.isoformat(),
                "to": to,
            }
        row = await MailLog.create(
            **entry, status="sending", attempts=1, claimed_until=datetime.now(UTC) + LEASE
        )
        await self._attempt(state, row)
        if row.status == "failed":
            raise RuntimeError(row.error or "mail delivery failed")
        return {
            "id": row.id,
            "message_id": row.message_id,
            "suppressed": row.status == "suppressed",
            "to": to,
        }

    async def _attempt(self, state: State | None, row: MailLog) -> None:
        """Deliver a claimed message once and record the outcome: settled, or queued again while attempts are left."""
        permanent = False
        outcome: dict[str, Any]
        try:
            state = state or await load(self.control)
            result = await self._deliver(
                state,
                to=list(row.to or []),
                subject=row.subject,
                html=row.html,
                text=row.text,
                from_email=row.from_email,
                reply_to=row.reply_to,
                cc=row.cc,
                bcc=row.bcc,
                attachments=row.attachments,
                label=row.template or row.subject,
                idempotency_key=row.id,
            )
            answered = (result.provider_response or {}).get("http_status") or 0
            permanent = 400 <= answered < 500 and answered != 429
            outcome = {
                "status": self._status(result),
                "message_id": result.message_id,
                "error": result.error,
                "provider_response": result.provider_response,
                "sent_at": datetime.now(UTC) if result.success else None,
            }
        except Exception as exc:  # noqa: BLE001 - whatever broke is the message's outcome, not the loop's
            permanent = isinstance(exc, QuotaExceeded)
            outcome = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
        if outcome["status"] == "failed" and not permanent and row.attempts < row.max_attempts:
            outcome["status"] = "queued"
            outcome["next_attempt_at"] = datetime.now(UTC) + timedelta(
                seconds=RETRY_DELAY * 2 ** (row.attempts - 1)
            )
        if outcome["status"] == "failed":
            logger.warning("mail %s failed: %s", row.id, outcome["error"])
        for key, value in outcome.items():
            setattr(row, key, value)
        # Only while it is still ours: a sender that outlived its lease must not overwrite the one that took over.
        await MailLog.filter(id=row.id, status="sending", attempts=row.attempts).update(
            **outcome, claimed_until=None
        )

    async def retry(self, state: State, row: MailLog) -> dict[str, Any]:
        """Send a logged message again, exactly as it was, as a new log entry pointing back at it."""
        return await self.send(
            state,
            list(row.to or []),
            row.subject,
            html=row.html,
            text=row.text,
            source=row.source,
            from_email=row.from_email,
            reply_to=row.reply_to,
            cc=row.cc,
            bcc=row.bcc,
            attachments=row.attachments,
            data=row.data,
            retry_of=row.id,
        ) | {"template": row.template}

    async def send_due(self, limit: int = 50) -> int:
        """Send what is queued or whose time has come, up to *limit* messages. Returns how many were tried."""
        connection = connections.get("default")
        await connection.execute_query(ABANDONED, [datetime.now(UTC)])
        left, tried = limit, 0

        async def sender() -> None:
            nonlocal left, tried
            while left > 0:
                left -= 1
                now = datetime.now(UTC)
                claimed = await connection.execute_query_dict(CLAIM, [now, now + LEASE])
                if not claimed:
                    return
                tried += 1
                await self._attempt(None, await MailLog.get(id=claimed[0]["id"]))

        await asyncio.gather(*(sender() for _ in range(min(SENDERS, limit))))
        return tried

    async def test_connection(
        self, state: State, settings: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Connect and sign in to an SMTP server without sending anything. A missing login or password uses the saved one, for the saved host only."""
        stored = self._stored(state)
        host = str(settings.get("host") or "").strip()
        if not host:
            raise ValueError("a host is required")
        port = int(settings.get("port") or 587)
        use_ssl = bool(settings.get("use_ssl", port == 465))
        use_tls = bool(settings.get("use_tls", not use_ssl and port == 587))
        same = stored.get("host") == host
        username = settings.get("username") or None
        if username is None or username == MASK:
            username = (stored.get("username") if same else None) or None
        if isinstance(username, str) and username.startswith("secret://"):
            username = state.resolve(username) or None  # a login that is itself a secret (Postmark's token)
        secret = settings.get("password_secret")
        password = (
            settings.get("password")
            or (state.secret_values.get(secret) if secret else None)
            or (stored.get("password") if same else None)
        )

        def probe() -> list[str]:
            steps = []
            started = time.monotonic()
            smtp = (
                smtplib.SMTP_SSL(host, port, timeout=10)
                if use_ssl
                else smtplib.SMTP(host, port, timeout=10)
            )
            steps.append(f"connected to {host}:{port}{' over SSL' if use_ssl else ''}")
            try:
                smtp.ehlo()
                if use_tls and not use_ssl:
                    smtp.starttls()
                    smtp.ehlo()
                    steps.append("started TLS")
                if username and password:
                    smtp.login(username, password)
                    steps.append("signed in" if username == password else f"signed in as {username}")
                elif username:
                    steps.append("no password saved: sign-in not checked")
            finally:
                try:
                    smtp.quit()
                except Exception:
                    pass
            steps.append(f"took {round((time.monotonic() - started) * 1000)} ms")
            return steps

        try:
            return {"ok": True, "steps": await run_in_threadpool(probe)}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    async def test_sendly(
        self, state: State, settings: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Ask Sendly whether a key works, and which domains it can send from, without sending anything. A key left out uses the one
        saved on the environment; ``api_key_secret`` names a secret holding it."""
        secret = settings.get("api_key_secret")
        key = (
            settings.get("api_key")
            or (state.secret_values.get(secret) if secret else None)
            or self.sendly_account(state).get("key")
            or ""
        )
        client = SendlyClient(
            key,
            base_url=self.control.settings.sendly_base_url,
            timeout=self.control.settings.sendly_timeout,
        )
        try:
            return await client.check()
        finally:
            await client.aclose()

    async def close(self) -> None:
        for client in self._clients.values():
            try:
                await client.stop()
            except Exception:
                pass
        self._clients.clear()
        self._locks.clear()
