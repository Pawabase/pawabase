"""What Analytics shows about mail, worked out by the database from the mail log.

A provider that reports back (Sendly) moves a message on from ``sent`` to ``delivered``, ``bounced`` or ``complained``, and notes opens and
clicks on it. With plain SMTP a message stays ``sent``: the mail server took it, and nothing more is known.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from gatekit.database import epoch
from tortoise import connections

from control.delivery.mail.usage import METERED, allowance, used
from control.delivery.state import State

#: What became of a message, in groups of the log's statuses.
ACCEPTED = ("sent", "delivered")
RETURNED = ("bounced", "complained")
PROBLEMS = ("failed", *RETURNED)
WAITING = ("queued", "scheduled", "sending")

#: (a window up to this many minutes, seconds one point of its chart covers)
STEPS = ((15, 60), (60, 120), (360, 600), (1440, 1800), (10080, 6 * 3600), (20160, 12 * 3600))
#: A message left within this many seconds.
SPEEDS = (2, 10, 60, 300)
LISTED = 10
#: Different recipient lists read for the domains, and problem messages read for the reasons: the busiest and the newest.
RECIPIENTS, READ = 5000, 1000

#: What a mail server's answer means, first match wins: ``(key, pattern)``. Studio has the words.
REASONS = tuple(
    (key, re.compile(pattern, re.I))
    for key, pattern in (
        ("allowance", r"quota_?exceeded|plan allows"),
        ("login", r"authentication|\b535\b|\b530\b|invalid api key|unauthori[sz]ed|\b401\b"),
        ("sender", r"domain (is )?not verified|sender (address )?(rejected|not)|unverified|not allowed to send|spf|dkim|dmarc"),
        ("full", r"mailbox (is )?full|over ?quota|\b5\.2\.2\b|\b552\b|insufficient storage"),
        ("unknown", r"no such (user|mailbox)|(user|mailbox|recipient|address) .*(unknown|not found|unavailable|does not exist|rejected)|unknown user|\b5\.1\.[0-3]\b|\b550\b"),
        ("spam", r"spam|blacklist|blocklist|blocked|reputation|\b5\.7\.\d"),
        ("rate", r"rate limit|too many|\b429\b|throttl|\b421\b"),
        ("unreachable", r"connect|timed? ?out|refused|unreachable|resolve|name or service|interrupted"),
        ("template", r"template|undefined"),
    )
)


def step_for(minutes: int) -> int:
    return next((step for upto, step in STEPS if minutes <= upto), 86400)


def said(seconds: float) -> str:
    return datetime.fromtimestamp(int(seconds), UTC).isoformat()


def reason_of(status: str, error: str | None) -> str:
    """Why a message did not arrive, as one of :data:`REASONS`, ``complaint`` or ``other``."""
    if status == "complained":
        return "complaint"
    return next((key for key, pattern in REASONS if pattern.search(error or "")), "other")


def _one_of(statuses: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"'{s}'" for s in statuses) + ")"


def _loaded(value: Any) -> Any:
    try:
        return json.loads(value) if isinstance(value, str) else value
    except ValueError:
        return None


_NOTES = "CAST(provider_response AS TEXT)"
#: One row of counts for whichever messages are grouped.
COUNTS = f"""
    count(*) AS total,
    count(*) FILTER (WHERE status IN {_one_of(ACCEPTED + RETURNED)}) AS out,
    count(*) FILTER (WHERE status IN ('delivered', 'complained')) AS delivered,
    count(*) FILTER (WHERE status = 'bounced') AS bounced,
    count(*) FILTER (WHERE status = 'complained') AS complained,
    count(*) FILTER (WHERE status = 'failed') AS failed,
    count(*) FILTER (WHERE status = 'suppressed') AS held,
    count(*) FILTER (WHERE status IN {_one_of(WAITING)}) AS waiting,
    count(*) FILTER (WHERE {_NOTES} LIKE '%message.opened%' OR {_NOTES} LIKE '%message.clicked%') AS opened,
    count(*) FILTER (WHERE {_NOTES} LIKE '%message.clicked%') AS clicked
"""


async def read(state: State, minutes: int) -> dict[str, Any]:
    db, step = connections.get("default"), step_for(minutes)
    now = datetime.now(UTC)
    since, before = now - timedelta(minutes=minutes), now - timedelta(minutes=2 * minutes)
    at = epoch(db, "created_at")

    async def rows(sql: str, *values: Any) -> list[dict[str, Any]]:
        return [dict(row) for row in (await db.execute_query(sql, list(values)))[1]]

    async def totals(start: datetime, end: datetime) -> dict[str, int]:
        return (await rows(f"SELECT {COUNTS} FROM pb_mail_log WHERE created_at >= $1 AND created_at < $2", start, end))[0]

    async def grouped(column: str) -> list[dict[str, Any]]:
        return await rows(f"SELECT {column} AS name, {COUNTS} FROM pb_mail_log WHERE created_at >= $1 GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 50", since)

    first = int(since.timestamp()) // step * step
    points = {t: {"t": said(t), "arrived": 0, "problems": 0, "held": 0} for t in range(first, int(now.timestamp()) + 1, step)}
    for row in await rows(
        f"SELECT CAST(floor({at} / $1) * $1 AS BIGINT) AS t, count(*) FILTER (WHERE status IN {_one_of(ACCEPTED)}) AS arrived, "
        f"count(*) FILTER (WHERE status IN {_one_of(PROBLEMS)}) AS problems, count(*) FILTER (WHERE status = 'suppressed') AS held "
        "FROM pb_mail_log WHERE created_at >= $2 GROUP BY 1", step, since):  # fmt: skip
        if (t := int(row.pop("t"))) in points:
            points[t] |= row

    hours = await rows(
        f"SELECT CAST(floor({at} / 3600) * 3600 AS BIGINT) AS t, count(*) AS n FROM pb_mail_log WHERE created_at >= $1 AND status IN {_one_of(ACCEPTED + RETURNED)} GROUP BY 1 ORDER BY 1", since)  # fmt: skip
    wait = f"({epoch(db, 'sent_at')} - {at})"
    limits = [f"count(*) FILTER (WHERE {wait} < {upto}) AS under_{upto}" for upto in SPEEDS]
    [speed] = await rows(f"SELECT count(*) AS total, {', '.join(limits)} FROM pb_mail_log WHERE created_at >= $1 AND sent_at IS NOT NULL AND scheduled_at IS NULL", since)

    return {
        "window_minutes": minutes,
        "step_seconds": step,
        "totals": await totals(since, now + timedelta(minutes=1)),
        "previous": await totals(before, since),
        "series": list(points.values()),
        "templates": await grouped("coalesce(template, '')"),
        "sources": await grouped("source"),
        "domains": await _domains(rows, since),
        **await _problems(rows, at, since),
        "speed": speed,
        "hours": [{"t": said(row["t"]), "n": row["n"]} for row in hours],
        "allowance": await _allowance(state),
    }


async def _domains(rows: Any, since: datetime) -> list[dict[str, Any]]:
    """Where mail goes, by the part after the ``@``. A message to several people counts once for each domain."""
    found: dict[str, Counter] = {}
    for row in await rows(
        f'SELECT CAST("to" AS TEXT) AS recipients, count(*) AS total, count(*) FILTER (WHERE status IN {_one_of(PROBLEMS)}) AS problems '
        f"FROM pb_mail_log WHERE created_at >= $1 GROUP BY 1 ORDER BY 2 DESC LIMIT {RECIPIENTS}", since):  # fmt: skip
        for domain in {str(address).rsplit("@", 1)[-1].strip(" >").lower() for address in _loaded(row["recipients"]) or [] if "@" in str(address)}:
            found.setdefault(domain, Counter()).update(total=row["total"], problems=row["problems"])
    ranked = sorted(found.items(), key=lambda item: (-item[1]["total"], item[0]))
    return [{"name": name, "total": n["total"], "problems": n["problems"]} for name, n in ranked[:LISTED]]


async def _problems(rows: Any, at: str, since: datetime) -> dict[str, Any]:
    """Why messages did not arrive, and which addresses it keeps happening to."""
    reasons: dict[str, dict[str, Any]] = {}
    addresses: dict[str, dict[str, Any]] = {}
    for row in await rows(
        f'SELECT id, subject, status, error, CAST("to" AS TEXT) AS recipients, {_NOTES} AS notes, {at} AS at FROM pb_mail_log '
        f"WHERE created_at >= $1 AND status IN {_one_of(PROBLEMS)} ORDER BY id DESC LIMIT {READ}", since):  # fmt: skip
        why = reason_of(row["status"], row["error"])
        # Newest first, so the first of each kind is the one worth opening.
        reason = reasons.setdefault(why, {"reason": why, "n": 0, "id": row["id"], "error": (row["error"] or "")[:300]})
        reason["n"] += 1
        everyone = [str(address) for address in _loaded(row["recipients"]) or []]
        notes = _loaded(row["notes"])
        each = (notes.get("recipients") if isinstance(notes, dict) else None) or {}
        # With several recipients only the provider's own report says whose copy went wrong.
        for address in [a for a in everyone if each.get(a) in PROBLEMS] or (everyone if len(everyone) == 1 else []):
            entry = addresses.setdefault(address, {"address": address, "n": 0, "status": row["status"], "reason": why, "id": row["id"], "last": said(row["at"])})
            entry["n"] += 1
    return {
        "reasons": sorted(reasons.values(), key=lambda r: -r["n"]),
        "addresses": sorted(addresses.values(), key=lambda a: -a["n"])[:50],
    }


async def _allowance(state: State) -> list[dict[str, Any]]:
    """This month's sending against the plan, for each limit the plan has."""
    return [{"metric": metric, "used": await used(metric), "limit": limit} for name, metric in METERED.items() if (limit := allowance(state, name))]
