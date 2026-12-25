"""Handing one message to a mail server (SMTP), to Sendly, or to Pawabase Cloud, which sends it with credentials this server never sees.
A failure says whether trying again can help."""

from __future__ import annotations

import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid, parseaddr
from typing import Any

import httpx
from sillo.helpers.concurrency import run_in_threadpool

TIMEOUT = 15


class NotSent(Exception):
    """The message did not go. ``final``: the same message would be refused again."""

    def __init__(self, message: str, *, final: bool = False) -> None:
        super().__init__(message)
        self.final = final


@dataclass(frozen=True)
class Message:
    to: str
    subject: str
    text: str
    html: str | None = None


def address(sender: dict[str, Any], name: str = "") -> str:
    """The From line. *name* is used when the saved address has none."""
    own, mailbox = parseaddr(sender.get("from") or "")
    return formataddr((own or name, mailbox))


async def send(
    sender: dict[str, Any], message: Message, *, key: str, name: str = "", project_key: str = "", http: httpx.AsyncBaseTransport | None = None
) -> None:
    """Send *message* with *sender*'s credentials, or raise :class:`NotSent`. *key* makes a repeat count as one message at Sendly and at
    Cloud. *project_key* is what Cloud knows this project by."""
    if sender.get("kind") == "sendly":
        await _sendly(sender, message, key, name, http)
    elif sender.get("kind") == "cloud":
        await _cloud(sender, message, key, name, project_key, http)
    else:
        await run_in_threadpool(_smtp, sender, message, name)


def _smtp(sender: dict[str, Any], message: Message, name: str) -> None:
    mail = EmailMessage()
    host, port = str(sender["host"]), int(sender.get("port") or 587)
    username, password = sender.get("username") or "", sender.get("password") or ""
    try:
        mail["From"], mail["To"], mail["Subject"] = address(sender, name), message.to, message.subject
        mail["Date"], mail["Message-ID"] = formatdate(), make_msgid(domain=parseaddr(mail["From"])[1].rpartition("@")[2] or None)
        if sender.get("reply_to"):
            mail["Reply-To"] = sender["reply_to"]
        mail.set_content(message.text)
        if message.html:
            mail.add_alternative(message.html, subtype="html")
    except (ValueError, IndexError) as exc:
        raise NotSent(f"The message could not be written: {exc}", final=True) from exc
    try:
        context = ssl.create_default_context()
        server = smtplib.SMTP_SSL(host, port, timeout=TIMEOUT, context=context) if port == 465 else smtplib.SMTP(host, port, timeout=TIMEOUT)
        with server:
            server.ehlo()
            if port != 465 and server.has_extn("starttls"):
                server.starttls(context=context)
                server.ehlo()
            elif port != 465 and username:
                raise NotSent("The mail server offers no encryption, so the login was not sent to it.", final=True)
            if username:
                server.login(username, password)
            server.send_message(mail)
    except smtplib.SMTPAuthenticationError as exc:
        raise NotSent("The mail server did not accept the username or password.", final=True) from exc
    except smtplib.SMTPRecipientsRefused as exc:
        code, said = next(iter(exc.recipients.values()))
        raise NotSent(f"The mail server refused the address: {code} {_text(said)}", final=code >= 500) from exc
    except smtplib.SMTPResponseException as exc:
        raise NotSent(f"The mail server refused the message: {exc.smtp_code} {_text(exc.smtp_error)}", final=exc.smtp_code >= 500) from exc
    except smtplib.SMTPNotSupportedError as exc:
        raise NotSent(f"The mail server cannot do this: {exc}", final=True) from exc
    except (OSError, smtplib.SMTPException) as exc:
        raise NotSent(f"The mail server could not be reached: {type(exc).__name__}: {exc}") from exc


def _text(said: Any) -> str:
    return said.decode("utf-8", "replace") if isinstance(said, bytes) else str(said)


async def _sendly(sender: dict[str, Any], message: Message, key: str, name: str, http: httpx.AsyncBaseTransport | None) -> None:
    body = {
        "channel": "email",
        "to": [message.to],
        "from": address(sender, name),
        "subject": message.subject,
        "text": message.text,
        "tracking": False,  # its click tracking would rewrite the sign-in links
        **({"html": message.html} if message.html else {}),
        **({"replyTo": sender["reply_to"]} if sender.get("reply_to") else {}),
    }
    headers = {"Authorization": f"Bearer {sender.get('api_key') or ''}", "Idempotency-Key": key}
    try:
        async with httpx.AsyncClient(base_url="https://api.sendlyai.com", timeout=TIMEOUT, transport=http) as client:
            reply = await client.post("/v1/messages", json=body, headers=headers)
    except httpx.HTTPError as exc:
        raise NotSent(f"Sendly could not be reached: {type(exc).__name__}") from exc
    try:
        said = reply.json()
    except ValueError:
        said = {}
    said = said if isinstance(said, dict) else {}
    if reply.status_code < 300:
        if said.get("accepted") == 0:
            raise NotSent("Sendly did not send it: the address is on its do-not-send list.", final=True)
        return
    why = {401: "Sendly did not accept the API key.", 402: "The Sendly account has no credit left."}.get(reply.status_code)
    why = why or f"Sendly refused the message: {reply.status_code} {said.get('message') or said.get('error') or ''}".strip()
    raise NotSent(why, final=reply.status_code < 500 and reply.status_code != 429)


async def _cloud(sender: dict[str, Any], message: Message, key: str, name: str, project_key: str, http: httpx.AsyncBaseTransport | None) -> None:
    """Ask Cloud to send it. Cloud decides the From address and keeps the limits; *name* is only the name beside the address."""
    if not project_key:
        raise NotSent("This server has no key to ask Pawabase Cloud with.", final=True)
    body = {"to": message.to, "name": name, "subject": message.subject, "text": message.text, "html": message.html, "key": key}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, transport=http) as client:
            reply = await client.post(sender["url"], json=body, headers={"Authorization": f"Bearer {project_key}"})
    except httpx.HTTPError as exc:
        raise NotSent(f"Pawabase Cloud could not be reached: {type(exc).__name__}") from exc
    if reply.status_code < 300:
        return
    try:
        said = reply.json()
    except ValueError:
        said = {}
    why = said.get("message") if isinstance(said, dict) else None
    raise NotSent(str(why or f"Pawabase Cloud answered {reply.status_code}."), final=reply.status_code < 500)
