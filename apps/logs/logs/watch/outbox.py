"""Sending alert messages. A failed one is tried again for about a day, each wait longer than the last.

The address is typed in by a customer and called from inside our network, so it must be https and resolve only to public addresses, and the
connection goes to the address that was checked (not to whatever the name says a moment later). Redirects are not followed."""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import hmac
import ipaddress
import logging
import socket
import time
from urllib.parse import urlsplit

import asyncpg
import httpx

logger = logging.getLogger("logs.outbox")
#: Seconds to wait after each failed try; after the last one the message is given up on.
WAITS = (10, 60, 300, 900, 3600, 10_800, 21_600, 43_200)
LEASE = 60


class Refused(ValueError):
    pass


async def public_address(url: str, private: bool = False) -> str:
    """The address to connect to for *url*, or :class:`Refused` with a reason a person can act on."""
    parts = urlsplit(url)
    if parts.scheme not in (("https", "http") if private else ("https",)) or not parts.hostname:
        raise Refused("The address must start with https://")
    if parts.username or parts.password:
        raise Refused("The address must not contain a user name or password")
    try:
        found = await asyncio.get_running_loop().getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, ValueError):
        raise Refused("That address could not be found") from None
    addresses = [entry[4][0] for entry in found]
    if not private and any(not ipaddress.ip_address(a.split("%")[0]).is_global or ipaddress.ip_address(a.split("%")[0]).is_multicast for a in addresses):
        raise Refused("That address is not on the public internet")
    return addresses[0]


def sign(secret: str, body: str, at: int) -> str:
    """``t=<time>,v1=<hmac-sha256 of "time.body">``: lets a receiver check that a message is ours and is fresh."""
    return f"t={at},v1={hmac.new(secret.encode(), f'{at}.{body}'.encode(), hashlib.sha256).hexdigest()}"


async def send(http: httpx.AsyncClient, url: str, body: str, secret: str | None, private: bool = False) -> None:
    address = await public_address(url, private)
    parts = httpx.URL(url)
    headers = {"host": parts.netloc.decode(), "content-type": "application/json", "user-agent": "Pawabase-Alerts/1"}
    if secret:
        headers["x-pawabase-signature"] = sign(secret, body, int(time.time()))
    async with http.stream("POST", parts.copy_with(host=address), content=body, headers=headers, extensions={"sni_hostname": parts.host}) as response:
        if response.status_code >= 300:
            raise httpx.HTTPError(f"answered {response.status_code}")


async def flush(pool: asyncpg.Pool, private: bool = False) -> int:
    """Send what is due. Rows are leased first, so two senders never send the same one at once."""
    async with pool.acquire() as conn:
        now = dt.datetime.now(dt.UTC)
        due = await conn.fetch("""UPDATE deliveries SET next_at = $2, attempts = attempts + 1 WHERE id IN
            (SELECT id FROM deliveries WHERE sent_at IS NULL AND failed_at IS NULL AND next_at <= $1 ORDER BY next_at LIMIT 50 FOR UPDATE SKIP LOCKED) RETURNING *""", now, now + dt.timedelta(seconds=LEASE))
    if not due:
        return 0

    async def one(http: httpx.AsyncClient, row: asyncpg.Record) -> None:
        try:
            await send(http, row["url"], row["body"], row["secret"], private)
        except (httpx.HTTPError, Refused, OSError) as exc:
            now = dt.datetime.now(dt.UTC)
            wait = WAITS[row["attempts"] - 1] if row["attempts"] <= len(WAITS) and not isinstance(exc, Refused) else None
            await pool.execute("UPDATE deliveries SET error = $2, next_at = $3, failed_at = $4 WHERE id = $1", row["id"], (str(exc) or type(exc).__name__)[:300], now + dt.timedelta(seconds=wait or 0), now if wait is None else None)
            return
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute("UPDATE deliveries SET sent_at = now(), error = NULL WHERE id = $1", row["id"])
            await conn.execute("UPDATE alert_events SET delivered = true WHERE id = $1", row["event_id"])

    async with httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as http:
        await asyncio.gather(*(one(http, row) for row in due))
    return len(due)


async def run(pool: asyncpg.Pool, private: bool = False) -> None:
    while True:
        try:
            if await flush(pool, private):
                continue
        except Exception:  # noqa: BLE001
            logger.exception("sending alerts failed")
        await asyncio.sleep(2)
