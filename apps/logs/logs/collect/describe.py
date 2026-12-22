"""Turning raw request details into things that can be counted and shown: routes instead of paths, client kinds instead of user agents, and no credentials."""

from __future__ import annotations

import hashlib
import re
from functools import lru_cache
from urllib.parse import unquote

#: Query parameters whose value must never be stored.
SECRET = re.compile(r"(?i)(key|token|secret|password|passwd|signature|sig|code|credential|session|auth|jwt|otp)")
IDENT = re.compile(r"^(\d+|[0-9a-fA-F]{8}-[0-9a-fA-F-]{27}|(?=[^/]*\d)[0-9A-Za-z_-]{16,}|[0-9a-fA-F]{12,})$")
FILE = re.compile(r"^.+\.[A-Za-z0-9]{1,5}$")
AGENTS = (
    ("bot", re.compile(r"(?i)bot|crawl|spider|slurp|facebookexternalhit|scanner|nmap|sqlmap|nikto|zgrab|masscan")),
    ("pawabase sdk", re.compile(r"(?i)pawabase")),
    ("curl", re.compile(r"(?i)^curl|^wget")),
    ("python", re.compile(r"(?i)python|httpx|aiohttp")),
    ("node", re.compile(r"(?i)node|undici|axios|got ")),
    ("go", re.compile(r"(?i)^go-http")),
    ("mobile app", re.compile(r"(?i)okhttp|dart|cfnetwork|expo")),
    ("postman", re.compile(r"(?i)postman|insomnia")),
    ("edge", re.compile(r"Edg/")),
    ("firefox", re.compile(r"Firefox/")),
    ("chrome", re.compile(r"Chrome/|CriOS/")),
    ("safari", re.compile(r"Safari/")),
)


def clean(text: str | None, limit: int) -> str | None:
    """Text Postgres can store (it refuses NUL) at a bounded length."""
    return text.replace("\x00", "")[:limit] if text else None


def scrub(path: str) -> str:
    """The path with the value of every credential in its query replaced. API keys may be sent as ``?apikey=``, and a log must not hold them."""
    head, mark, query = path.partition("?")
    if not mark:
        return head
    out = []
    for pair in query.split("&"):
        name, eq, _ = pair.partition("=")
        out.append(f"{name}=[hidden]" if eq and SECRET.search(unquote(name)) else pair)
    return f"{head}?{'&'.join(out)}"


@lru_cache(maxsize=20_000)
def route_of(path: str) -> str:
    """``/rest/v1/orders/42?x=1`` -> ``/rest/v1/orders/:id``: one name for every call of the same kind."""
    parts = path.split("?", 1)[0].split("/")
    named = [":id" if IDENT.match(p) else ":file" if FILE.match(p) else p[:60] for p in parts]
    return "/".join(named[:7]) + ("/…" if len(named) > 7 else "")


@lru_cache(maxsize=5_000)
def agent_of(ua: str | None) -> str:
    return next((name for name, pattern in AGENTS if ua and pattern.search(ua)), "other" if ua else "none")


VARYING = re.compile(r"""0x[0-9a-fA-F]+|[0-9a-fA-F]{8}-[0-9a-fA-F-]{27}|\b(?=\w*\d)\w{12,}\b|\d+(\.\d+)?|'[^']*'|"[^"]*\"""")
FRAME = re.compile(r'File "([^"]+)", line \d+, in (\S+)')


def describe_error(message: str) -> tuple[str, str]:
    """``(title, what makes it the same problem)`` of an error log line: its words without the ids and numbers, and where a traceback ended."""
    lines = [line for line in message.splitlines() if line.strip()]
    if not lines:
        return "(empty)", ""
    frames = FRAME.findall(message)
    title = (lines[-1] if frames else lines[0]).strip()[:200]
    where = "|".join(f"{path.rsplit('/', 1)[-1]}:{name}" for path, name in frames[-2:])
    return title, f"{VARYING.sub('?', title)}|{where}"


def fingerprint(*parts: object) -> str:
    return hashlib.sha256("\x1f".join(map(str, parts)).encode()).hexdigest()[:20]
