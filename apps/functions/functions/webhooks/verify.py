"""Whether a message really is from who it says, by the signature its sender puts on it, and what the message is about.

Every check is over the bytes as they came. One that has a time in it is refused when that is more than five minutes off, so a message somebody
caught cannot be sent again later.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl

LATE = 300
#: What a person may leave out: these messages are not signed.
UNSIGNED = {"none"}


class Refused(ValueError):
    """The message is not from who it should be. Says why, for the person who set it up; the sender only hears that it was refused."""


@dataclass
class Message:
    #: The sender's own id of it, to notice one that comes twice. ``None`` when it sends none.
    id: str | None
    type: str
    #: What to answer, for senders that first ask whether anybody is there.
    answer: Any = None


def key_of(secret: str) -> bytes:
    """The key in a ``whsec_…`` secret (Standard Webhooks)."""
    text = secret.removeprefix("whsec_")
    try:
        return base64.b64decode(text + "=" * (-len(text) % 4), validate=True)
    except (binascii.Error, ValueError):
        return secret.encode()


def signed(secret: str, id_: str, at: int, body: bytes) -> str:
    """One entry of ``webhook-signature``."""
    return "v1," + base64.b64encode(hmac.new(key_of(secret), f"{id_}.{at}.".encode() + body, hashlib.sha256).digest()).decode()


def contents(body: bytes, headers: Mapping[str, str]) -> Any:
    """The body as data: JSON, a form, or else its text."""
    if "x-www-form-urlencoded" in headers.get("content-type", ""):
        return dict(parse_qsl(body.decode("utf-8", "replace"), keep_blank_values=True))
    try:
        return json.loads(body)
    except ValueError:
        return body.decode("utf-8", "replace")


def _need(headers: Mapping[str, str], name: str) -> str:
    if not (value := headers.get(name)):
        raise Refused(f"It came without the {name} header.")
    return value


def _same(given: str, wanted: str) -> bool:
    return hmac.compare_digest(given.strip().encode(), wanted.encode())


def _recent(text: str) -> None:
    if not text.isdigit():
        raise Refused("Its time is not a number.")
    if abs(time.time() - int(text)) > LATE:
        raise Refused("It was signed more than five minutes ago.")


def _digest(secret: str, body: bytes, algorithm: str = "sha256", encoding: str = "hex") -> str:
    made = hmac.new(secret.encode(), body, algorithm)
    return made.hexdigest() if encoding == "hex" else base64.b64encode(made.digest()).decode()


WRONG = "Its signature does not fit the secret."


def _text(data: Any, *path: str) -> str:
    for name in path:
        data = data.get(name) if isinstance(data, dict) else None
    return data if isinstance(data, str) else ""


def stripe(secret: str, options: dict[str, Any], headers: Mapping[str, str], body: bytes, data: Any) -> Message:
    parts = [part.strip().partition("=") for part in _need(headers, "stripe-signature").split(",")]
    at = next((value for name, _, value in parts if name == "t"), "")
    wanted = _digest(secret, f"{at}.".encode() + body)
    if not any(_same(value, wanted) for name, _, value in parts if name == "v1"):
        raise Refused(WRONG)
    _recent(at)
    return Message(_text(data, "id") or None, _text(data, "type"))


def github(secret: str, options: dict[str, Any], headers: Mapping[str, str], body: bytes, data: Any) -> Message:
    if not _same(_need(headers, "x-hub-signature-256"), "sha256=" + _digest(secret, body)):
        raise Refused(WRONG)
    return Message(headers.get("x-github-delivery"), ".".join(filter(None, (headers.get("x-github-event"), _text(data, "action")))))


def shopify(secret: str, options: dict[str, Any], headers: Mapping[str, str], body: bytes, data: Any) -> Message:
    if not _same(_need(headers, "x-shopify-hmac-sha256"), _digest(secret, body, encoding="base64")):
        raise Refused(WRONG)
    return Message(headers.get("x-shopify-webhook-id"), headers.get("x-shopify-topic", ""))


def paystack(secret: str, options: dict[str, Any], headers: Mapping[str, str], body: bytes, data: Any) -> Message:
    if not _same(_need(headers, "x-paystack-signature"), _digest(secret, body, "sha512")):
        raise Refused(WRONG)
    # it gives a message no id, and sends the very same one again
    return Message(hashlib.sha256(body).hexdigest(), _text(data, "event"))


def slack(secret: str, options: dict[str, Any], headers: Mapping[str, str], body: bytes, data: Any) -> Message:
    at = _need(headers, "x-slack-request-timestamp")
    if not _same(_need(headers, "x-slack-signature"), "v0=" + _digest(secret, f"v0:{at}:".encode() + body)):
        raise Refused(WRONG)
    _recent(at)
    answer = {"challenge": data["challenge"]} if _text(data, "type") == "url_verification" and "challenge" in data else None
    return Message(_text(data, "event_id") or None, _text(data, "event", "type") or _text(data, "type") or _text(data, "command"), answer)


def standard(secret: str, options: dict[str, Any], headers: Mapping[str, str], body: bytes, data: Any) -> Message:
    prefix = "svix" if "svix-id" in headers else "webhook"
    id_, at = _need(headers, f"{prefix}-id"), _need(headers, f"{prefix}-timestamp")
    _recent(at)
    wanted = signed(secret, id_, int(at), body)
    if not any(_same(one, wanted) for one in _need(headers, f"{prefix}-signature").split()):
        raise Refused(WRONG)
    return Message(id_, _text(data, "type"))


def _any(headers: Mapping[str, str], options: dict[str, Any], data: Any) -> Message:
    """A sender this does not know. An ``id`` in its body may be of the thing it is about, so only a header it was told of counts."""
    return Message(headers.get((options.get("id_header") or "").lower()) or None, _text(data, "type") or _text(data, "event"))


def generic(secret: str, options: dict[str, Any], headers: Mapping[str, str], body: bytes, data: Any) -> Message:
    given = _need(headers, options["header"].lower())
    if not _same(given, options.get("prefix", "") + _digest(secret, body, options.get("algorithm", "sha256"), options.get("encoding", "hex"))):
        raise Refused(WRONG)
    return _any(headers, options, data)


def token(secret: str, options: dict[str, Any], headers: Mapping[str, str], body: bytes, data: Any) -> Message:
    if not _same(_need(headers, options["header"].lower()).removeprefix("Bearer "), secret):
        raise Refused("Its token is not the one that was set.")
    return _any(headers, options, data)


def unsigned(secret: str, options: dict[str, Any], headers: Mapping[str, str], body: bytes, data: Any) -> Message:
    return _any(headers, options, data)


CHECKS: dict[str, Callable[[str, dict[str, Any], Mapping[str, str], bytes, Any], Message]] = {
    "stripe": stripe, "paystack": paystack, "github": github, "shopify": shopify, "slack": slack, "standard": standard, "hmac": generic, "token": token, "none": unsigned,
}  # fmt: skip
