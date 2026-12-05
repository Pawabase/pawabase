"""Sendly (https://sendlyai.com) as a mail and SMS transport.

Pawabase's own mail goes out through one Sendly account (``PAWABASE_SENDLY_KEY``); an environment can bring its own (a key saved in
Studio). Either way the call is the same: ``POST /v1/messages`` with a bearer key. The answer is ``202``: Sendly has *accepted* the message,
and what happened to it (delivered, bounced, complained) arrives later on the webhook (see :mod:`pawabase_server.infra.sendly_events`).

What this module relies on, from Sendly's published API:

* a key beginning ``sk_test_`` runs the whole request and never delivers or bills; ``sk_live_`` delivers;
* the ``from`` address must be on a domain verified in that Sendly account (otherwise a 400 names the problem);
* ``Idempotency-Key`` makes a retry send once; the same key with a different body is a 400;
* recipients on Sendly's suppression list are skipped and not billed; the answer's ``skipped`` counts them;
* ``tracking: false`` leaves links exactly as written, which sign-in and password-reset links need;
* failures carry a stable ``code``; ``402`` is no credit on that channel, ``429`` an account cap, ``5xx`` is safe to retry.

The key is never logged and never part of an error message.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from sillo.mail import EmailResult

from pawabase_server.core import jsonio

logger = logging.getLogger("pawabase.sendly")

DEFAULT_BASE_URL = "https://api.sendlyai.com"
#: Statuses worth another try: Sendly says a 5xx is safe to retry, and a network failure never reached it.
RETRY_STATUSES = {500, 502, 503, 504}
ATTEMPTS = 3
BACKOFF = 0.4

#: Plain words for the failures an owner can fix. The key is the ``code`` Sendly sends back, else the HTTP status.
EXPLAINED = {
    "credits_exhausted": "Sendly has no credit left for this kind of message. Buy credit in the Sendly dashboard and try again.",
    402: "Sendly has no credit left for this kind of message. Buy credit in the Sendly dashboard and try again.",
    401: "Sendly did not accept the API key. Check that it is copied in full and has not been revoked.",
    403: "This Sendly key is not allowed to do that. It needs the messages:send scope.",
    429: "Sendly's sending limit for this account was reached. The message says when it resets.",
}


def key_mode(key: str | None) -> str:
    """``live`` or ``test`` for a Sendly key, ``unknown`` for anything else (including no key)."""
    value = (key or "").strip()
    if value.startswith("sk_live_"):
        return "live"
    if value.startswith("sk_test_"):
        return "test"
    return "unknown"


class SendlyError(Exception):
    """Sendly refused a request, or could not be reached. ``explained`` is the sentence to show a person."""

    def __init__(self, message: str, *, status: int | None = None, code: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def _explain(status: int | None, code: str | None, message: str) -> str:
    return EXPLAINED.get(code or "") or EXPLAINED.get(status or 0) or message


def _message_text(body: Any, fallback: str) -> str:
    """The sentence Sendly sent, whichever shape it came in (a string, or a list of validation problems)."""
    if isinstance(body, dict):
        value = body.get("message") or body.get("error")
        if isinstance(value, list):
            return "; ".join(str(item) for item in value)
        if value:
            return str(value)
    return fallback


class SendlyClient:
    """One Sendly account, over one pooled HTTP client. Cheap to keep: Pawabase holds one per key."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._key = (api_key or "").strip()
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout
        self._transport = transport
        self._http: httpx.AsyncClient | None = None

    # ── what the key is ──────────────────────────────────────────────────

    @property
    def mode(self) -> str:
        return key_mode(self._key)

    @property
    def configured(self) -> bool:
        return bool(self._key)

    def __repr__(self) -> str:  # never show the key
        return f"SendlyClient(mode={self.mode!r}, base_url={self.base_url!r})"

    # ── the HTTP call ────────────────────────────────────────────────────

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=self.timeout,
                transport=self._transport,
                headers={
                    "Authorization": f"Bearer {self._key}",
                    "User-Agent": "pawabase-server",
                },
            )
        return self._http

    async def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[int, Any, dict[str, str]]:
        """One call, retried on a 5xx or a dropped connection. Returns ``(status, parsed body, headers)``; never raises for an HTTP
        status (the caller decides), only for a connection that could not be made at all."""
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
        if body is not None:
            headers["Content-Type"] = "application/json"  # without it Sendly reads no body at all and answers "to must be an array"
        last: Exception | None = None
        for attempt in range(ATTEMPTS):
            try:
                response = await self._client().request(
                    method,
                    path,
                    headers=headers,
                    content=jsonio.dumps_bytes(body) if body is not None else None,
                )
            except (httpx.TransportError, httpx.TimeoutException) as exc:
                last = exc
            else:
                if response.status_code in RETRY_STATUSES and attempt + 1 < ATTEMPTS:
                    await asyncio.sleep(BACKOFF * (2**attempt))
                    continue
                try:
                    parsed = jsonio.loads(response.content) if response.content else None
                except ValueError:
                    parsed = None
                return response.status_code, parsed, dict(response.headers)
            if attempt + 1 < ATTEMPTS:
                await asyncio.sleep(BACKOFF * (2**attempt))
        raise SendlyError(
            f"Sendly could not be reached ({type(last).__name__ if last else 'no answer'})"
        )

    async def aclose(self) -> None:
        client, self._http = self._http, None
        if client is not None:
            await client.aclose()

    stop = aclose  # the name Sillo's mail client uses; MailManager.close() calls it

    # ── email ────────────────────────────────────────────────────────────

    async def send_email(
        self,
        *,
        to: list[str],
        subject: str,
        body: str = "",
        html_body: str | None = None,
        from_email: str | None = None,
        reply_to: str | None = None,
        cc: list[str] | None = None,
        bcc: list[str] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        idempotency_key: str | None = None,
        tracking: bool = False,
    ) -> EmailResult:
        """Send one message. The arguments are Sillo's ``MailClient.send_email``'s, so the mail manager treats both the same way.

        ``tracking`` is off by default: Pawabase mail is transactional (sign-in links, resets, alerts), and Sendly's click tracking would
        rewrite the links in it.
        """
        payload: dict[str, Any] = {
            "channel": "email",
            "to": list(to),
            "subject": subject,
            "tracking": tracking,
        }
        if html_body:
            payload["html"] = html_body
        if body:
            payload["text"] = body
        if from_email:
            payload["from"] = from_email
        if reply_to:
            payload["replyTo"] = reply_to
        if cc:
            payload["cc"] = list(cc)
        if bcc:
            payload["bcc"] = list(bcc)
        if attachments:
            # the manager decodes stored base64 for SMTP; the HTTP API wants it encoded again
            payload["attachments"] = [
                {
                    "filename": item["filename"],
                    "content": base64.b64encode(item["content"]).decode("ascii")
                    if isinstance(item.get("content"), (bytes, bytearray))
                    else item.get("content") or "",
                    **({"contentType": item["content_type"]} if item.get("content_type") else {}),
                }
                for item in attachments
            ]
        return await self._send(
            payload, to=list(to), subject=subject, idempotency_key=idempotency_key
        )

    # ── SMS ──────────────────────────────────────────────────────────────

    async def send_sms(
        self,
        *,
        to: list[str],
        text: str,
        sender_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> EmailResult:
        """Send a text. Sendly sends only to Nigerian numbers today and only from an approved sender ID (named in *sender_id*, else the
        account's default). Numbers it cannot send to come back in ``rejected`` and are not charged."""
        payload: dict[str, Any] = {"channel": "sms", "to": list(to), "text": text}
        if sender_id:
            payload["from"] = sender_id
        return await self._send(
            payload, to=list(to), subject="sms", idempotency_key=idempotency_key
        )

    async def _send(
        self, payload: dict[str, Any], *, to: list[str], subject: str, idempotency_key: str | None
    ) -> EmailResult:
        key = idempotency_key or uuid.uuid4().hex  # a retry inside this call must not send twice
        try:
            status, parsed, headers = await self.request(
                "POST", "/v1/messages", body=payload, idempotency_key=key
            )
        except SendlyError as exc:
            return EmailResult(success=False, message_id="", to=to, subject=subject, error=str(exc))
        request_id = headers.get("x-request-id")
        if status in (200, 201, 202) and isinstance(parsed, dict):
            accepted = int(parsed.get("accepted", len(to)) or 0)
            skipped = int(parsed.get("skipped", 0) or 0)
            return EmailResult(
                success=True,
                message_id=str(parsed.get("id") or ""),
                to=to,
                subject=subject,
                sent_at=datetime.now(UTC),
                provider_response={
                    "provider": "sendly",
                    "status": parsed.get("status", "queued"),
                    "accepted": accepted,
                    "skipped": skipped,
                    # Everyone on the message was on Sendly's suppression list: nothing was sent, and nothing was billed.
                    "suppressed": accepted == 0 and skipped > 0,
                    "rejected": parsed.get("rejected") or [],
                    "request_id": request_id,
                    "mode": self.mode,
                },
            )
        code = parsed.get("code") if isinstance(parsed, dict) else None
        message = _explain(status, code, _message_text(parsed, f"Sendly answered {status}"))
        return EmailResult(
            success=False,
            message_id="",
            to=to,
            subject=subject,
            error=message,
            provider_response={
                "provider": "sendly",
                "http_status": status,
                "code": code,
                "request_id": request_id,
            },
        )

    # ── checking a key ───────────────────────────────────────────────────

    async def check(self) -> dict[str, Any]:
        """Whether the key works and what it can send from, without sending. Uses ``GET /v1/domains`` (needs ``domains:manage`` or any
        key Sendly lets list them); a key that can only send is told so rather than reported broken."""
        if not self.configured:
            return {"ok": False, "error": "No Sendly key is set."}
        if self.mode == "unknown":
            return {"ok": False, "error": "A Sendly key starts with sk_live_ or sk_test_."}
        try:
            status, parsed, _ = await self.request("GET", "/v1/domains")
        except SendlyError as exc:
            return {"ok": False, "error": str(exc)}
        if status == 401:
            return {"ok": False, "error": _explain(401, None, "")}
        rows = parsed.get("data") if isinstance(parsed, dict) else parsed
        domains = [
            {"domain": row.get("domain") or row.get("name"), "verified": _verified(row)}
            for row in (rows if isinstance(rows, list) else [])
            if isinstance(row, dict)
        ]
        if status == 403:
            # The key is valid but is a send-only key: it cannot list domains. That is fine for sending.
            return {
                "ok": True,
                "mode": self.mode,
                "domains": [],
                "note": "This key can send but cannot list your sending domains.",
            }
        if status >= 400:
            return {"ok": False, "error": _explain(status, None, f"Sendly answered {status}")}
        return {"ok": True, "mode": self.mode, "domains": domains}


def _verified(row: dict[str, Any]) -> bool:
    status = str(row.get("status") or "").lower()
    return bool(row.get("verified")) or status in ("verified", "active", "ready")
