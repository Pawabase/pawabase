"""The public status page: the project's own services, how each is doing now, and the history behind it.

A component is one thing the project's people depend on. Most are the project's own services (the data API, sign-in, storage, realtime,
flows) and the workers behind jobs and schedules: each is asked for its health every minute, and its recent real requests say whether it is slow or failing. Samples roll up into a daily uptime for the last ninety days.
The page exists without any setup; turning it off is a choice.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from html import escape
from typing import Any

from gatekit import plan

from control.container import Control
from control.observe import feeds, registry
from control.observe.requests.models import RequestLog
from control.observe.status.models import StatusPage, StatusSample

_control: Control | None = None


def bind(n: Control) -> None:
    global _control
    _control = n


log = logging.getLogger("pawabase.status")

#: A component's source and the service that answers for it. ``workers`` is not a service of its own.
SERVICES = {"data": "tablo", "auth": "idhub", "storage": "storage_api", "realtime": "realtime", "flows": "flowrun"}
#: What an older page called its parts: both stood for the data API.
LEGACY = {"gateway": "data", "api": "data"}
SOURCES = ("data", "auth", "storage", "realtime", "flows", "workers", *LEGACY)
PROBED = ("data", "auth", "storage", "realtime", "flows", "workers")
DEFAULT_COMPONENTS = [
    {"name": "Data API", "source": "data", "description": "Tables and the REST API"},
    {"name": "Sign-in", "source": "auth", "description": "Accounts, sessions and tokens"},
    {"name": "Storage", "source": "storage", "description": "Uploading and serving files"},
    {"name": "Realtime", "source": "realtime", "description": "Live channels and push"},
    {"name": "Flows", "source": "flows", "description": "Flows, events and webhooks"},
    {"name": "Jobs and schedules", "source": "workers", "description": "Background jobs and scheduled runs"},
]
HISTORY_DAYS = 90
ORDER = {"operational": 0, "degraded": 1, "outage": 2}
WORKER_TTL = timedelta(seconds=45)
#: A service is judged on its last quarter hour of traffic, once it had enough to judge by.
RECENT = timedelta(minutes=15)
ENOUGH = 20
SLOW_MS = 3000
CACHE_SECONDS = 15
ROW_CAP = 100_000
_cache: dict[str, Any] = {"until": 0.0, "data": None}


def aware(moment: datetime | None) -> datetime | None:
    if moment is None:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def worse(a: str, b: str) -> str:
    return a if ORDER[a] >= ORDER[b] else b


def invalidate() -> None:
    _cache["until"] = 0.0


async def workers_ok(n: Control) -> bool:
    now = datetime.now(UTC)
    try:
        rows = await feeds.workers(n)
    except feeds.SourceDown:
        return False
    return any(row.alive or (row.last_seen and aware(row.last_seen) >= now - WORKER_TTL) for row in rows if (row.kind or "worker") == "worker" or row.status == "running")


def watched(n: Control | None) -> tuple[str, ...]:
    """The parts this instance runs. One left out on purpose (``PAWABASE_OFF``) is not a part that is down."""
    off = {part.strip() for part in (n.settings.off if n else "").split(",")}
    return tuple(source for source in PROBED if SERVICES.get(source, "flowrun") not in off)


async def probe(n: Control, source: str) -> bool:
    """Whether one component is answering right now."""
    try:
        if source in SERVICES:
            reply = await asyncio.wait_for(n.call(SERVICES[source], "GET", "/healthz"), 4)
            healthy = reply.status_code == 200
            return healthy and await workers_ok(n) if source == "flows" else healthy
        if source == "workers":
            return await workers_ok(n)
    except Exception:  # noqa: BLE001 - whatever stopped the answer, it is not answering
        return False
    return True


async def sample_local(n: Control) -> None:
    """Ask every part how it is, once, and keep ninety days of the answers."""
    now = datetime.now(UTC)
    sources = watched(n)
    answers = await asyncio.gather(*(probe(n, source) for source in sources))
    await StatusSample.bulk_create([StatusSample(component=source, at=now, ok=ok) for source, ok in zip(sources, answers)])
    await StatusSample.filter(at__lt=now - timedelta(days=HISTORY_DAYS + 5)).delete()


async def record(samples: list[dict[str, Any]]) -> int:
    now = datetime.now(UTC)
    kept = 0
    for item in samples[:20]:
        component = LEGACY.get(str(item.get("component", ""))[:64], str(item.get("component", ""))[:64])
        if component in SOURCES:
            await StatusSample.create(component=component, at=now, ok=bool(item.get("ok")))
            kept += 1
    return kept


def _current(recent: list[bool]) -> str:
    """Operational when the last probes passed, degraded when some failed, an outage when the latest did."""
    if not recent:
        return "operational"
    if not recent[0]:
        return "outage" if not any(recent[1:3]) or len(recent) < 2 else "degraded"
    return "operational" if all(recent) else "degraded"


def _p95(values: list[float]) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))])


async def traffic() -> dict[str, dict[str, Any]]:
    """What each service has served: the last day's totals, and how the last quarter hour went."""
    now = datetime.now(UTC)
    rows = await RequestLog.filter(created_at__gte=now - timedelta(days=1)).limit(ROW_CAP).values_list("service", "status", "duration_ms", "created_at")
    seen: dict[str, dict[str, list[Any]]] = defaultdict(lambda: {"day": [], "now": []})
    for service, status, duration, at in rows:
        seen[service]["day"].append((status, duration))
        if aware(at) >= now - RECENT:
            seen[service]["now"].append((status, duration))
    out: dict[str, dict[str, Any]] = {}
    for service, groups in seen.items():
        day, recent = groups["day"], groups["now"]
        failed = sum(1 for status, _ in day if status >= 500)
        verdict = "operational"
        if len(recent) >= ENOUGH:
            share = sum(1 for status, _ in recent if status >= 500) / len(recent)
            verdict = "outage" if share >= 0.5 else "degraded" if share >= 0.05 else "operational"
            if verdict == "operational" and (_p95([d for _, d in recent]) or 0) > SLOW_MS:
                verdict = "degraded"
        out[service] = {
            "requests": len(day),
            "error_rate": round(failed / len(day) * 100, 2) if day else None,
            "p95_ms": _p95([d for _, d in day]),
            "verdict": verdict,
        }
    return out


def normalise(components: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """A page's parts as they are watched today. Older pages named them differently, or listed ones nothing watches any more."""
    kept = []
    for item in components or []:
        source = LEGACY.get(item.get("source", ""), item.get("source", ""))
        if source in PROBED:
            kept.append({**item, "source": source})
    if [c["source"] for c in kept] == ["data", "auth", "realtime", "workers"]:
        return DEFAULT_COMPONENTS  # the four a page used to start with: now the parts are watched one by one
    return kept or DEFAULT_COMPONENTS


async def build(*, include_disabled: bool = False) -> dict[str, Any] | None:
    page = await StatusPage.first()
    if page is not None and not (page.enabled or include_disabled):
        return None
    project = (_control.settings.project_name if _control else "") or "Pawabase"
    title = page.title if page and page.title != "Status" else f"{project} status"
    description = page.description if page and page.description else f"How {project} is doing right now."
    runs = watched(_control)
    configured = [item for item in normalise(page.components if page else None) if item["source"] in runs]
    now = datetime.now(UTC)
    since = now - timedelta(days=HISTORY_DAYS)
    samples = await StatusSample.filter(at__gte=since).order_by("-at").limit(200_000)
    by_source: dict[str, list[StatusSample]] = defaultdict(list)
    for sample in samples:
        by_source[sample.component].append(sample)
    served = await traffic()

    components = []
    for item in configured:
        source = item["source"]
        rows = by_source.get(source, [])
        seen = served.get(SERVICES.get(source, ""), {})
        status = worse(_current([row.ok for row in rows[:3]]), seen.get("verdict", "operational"))
        today = now.date()
        buckets: dict[Any, list[bool]] = defaultdict(list)
        for row in rows:
            buckets[aware(row.at).date()].append(row.ok)
        days = []
        for offset in range(HISTORY_DAYS - 1, -1, -1):
            day = today - timedelta(days=offset)
            oks = buckets.get(day)
            uptime = round(sum(oks) / len(oks) * 100, 2) if oks else None
            days.append({"date": day.isoformat(), "uptime": uptime})
        measured = [d["uptime"] for d in days if d["uptime"] is not None]
        components.append(
            {
                "name": item["name"],
                "description": item.get("description", ""),
                "source": source,
                "status": status,
                "uptime": round(sum(measured) / len(measured), 2) if measured else None,
                "days": days,
            }
        )
    overall = "operational"
    for component in components:
        overall = worse(overall, component["status"])

    return {
        "enabled": page.enabled if page else True,
        "title": title,
        "description": description,
        "contact_url": page.contact_url if page else "",
        "branded": plan.shows_brand(await registry.limits(_control) if _control else None),
        "overall": overall,
        "components": components,
        "generated_at": now.isoformat(),
    }


async def page() -> dict[str, Any] | None:
    """The public page's data; ``None`` when its owner turned it off. Held for a few seconds: anyone may ask, and the answer is the same."""
    if time.monotonic() < _cache["until"]:
        return _cache["data"]
    data = await build()
    _cache.update(until=time.monotonic() + CACHE_SECONDS, data=data)
    return data


# ── the page ────────────────────────────────────────────────────────────────

CLASSES = {"operational": "o", "degraded": "d", "outage": "x"}
COLORS = {"operational": "#1f9d63", "degraded": "#d9922b", "outage": "#d64545"}
LABELS = {"operational": "Operational", "degraded": "Degraded", "outage": "Outage"}
HEADLINES = {
    "operational": "All systems operational",
    "degraded": "Some systems are degraded",
    "outage": "Some systems are down",
}

CSS = """
:root{--bg:#f6f6f3;--card:#fff;--ink:#15171c;--mut:#6a7280;--line:#e7e7e1;--o:#1f9d63;--d:#d9922b;--x:#d64545;--n:#dcdee3;color-scheme:light dark}
@media(prefers-color-scheme:dark){:root{--bg:#0d0e11;--card:#15171c;--ink:#eceef2;--mut:#98a0ad;--line:#252932;--n:#2a2e37}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif;-webkit-font-smoothing:antialiased}
main{max-width:46rem;margin:0 auto;padding:3rem 1.25rem 4rem}
h1{margin:0;font-size:1.35rem;letter-spacing:-.01em}h2{margin:2.4rem 0 .8rem;font-size:.78rem;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--mut)}
.top p{margin:.3rem 0 0;color:var(--mut)}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px}
.banner{display:flex;align-items:center;gap:.9rem;margin:1.6rem 0 0;padding:1.15rem 1.3rem}
.banner b{display:block;font-size:1.1rem;letter-spacing:-.01em}.banner small{color:var(--mut)}
.dot{position:relative;flex:none;width:.8rem;height:.8rem;border-radius:50%;background:var(--c)}
.o{--c:var(--o)}.d{--c:var(--d)}.x{--c:var(--x)}
.dot.live::after{content:"";position:absolute;inset:0;border-radius:50%;background:var(--c);animation:pulse 2.2s ease-out infinite}
@keyframes pulse{from{opacity:.55;transform:scale(1)}to{opacity:0;transform:scale(2.6)}}
@media(prefers-reduced-motion:reduce){.dot.live::after{animation:none}}
.list{margin-top:1rem;overflow:hidden}
.part{padding:1.05rem 1.3rem;border-top:1px solid var(--line)}.part:first-child{border-top:0}
.head{display:flex;align-items:center;justify-content:space-between;gap:1rem}
.head b{font-weight:600}.head small{display:block;color:var(--mut);font-size:.82rem}
.chip{display:inline-flex;align-items:center;gap:.45rem;font-size:.82rem;font-weight:500;color:var(--c);white-space:nowrap}
.chip i{width:.5rem;height:.5rem;border-radius:50%;background:var(--c)}
.bar{display:flex;gap:2px;margin:.8rem 0 .35rem;height:1.9rem}
.bar i{position:relative;flex:1;min-width:1px;border-radius:2px;background:var(--n)}
.bar i.o{background:var(--o)}.bar i.d{background:var(--d)}.bar i.x{background:var(--x)}
.bar i:hover{opacity:.8}
.bar i::after{content:attr(data-tip);position:absolute;bottom:calc(100% + .45rem);left:50%;transform:translateX(-50%);padding:.3rem .55rem;border-radius:7px;background:var(--ink);color:var(--bg);font-size:.75rem;font-style:normal;white-space:nowrap;pointer-events:none;opacity:0;transition:opacity .12s;z-index:2}
.bar i:hover::after,.bar i:focus::after{opacity:1}
.foot{display:flex;justify-content:space-between;color:var(--mut);font-size:.78rem}
footer.site{display:flex;flex-wrap:wrap;justify-content:space-between;gap:.5rem;margin-top:3rem;color:var(--mut);font-size:.82rem}footer.site a{color:inherit}
@media(max-width:34rem){main{padding-top:1.8rem}"""


def _when(value: str) -> str:
    try:
        return datetime.fromisoformat(value).astimezone(UTC).strftime("%b %-d, %H:%M UTC")
    except ValueError:
        return value[:16].replace("T", " ")


def _day_label(value: str) -> str:
    try:
        return datetime.fromisoformat(value).strftime("%b %-d, %Y")
    except ValueError:
        return value


def _bar(days: list[dict[str, Any]]) -> str:
    cells = []
    for day in days:
        up = day["uptime"]
        klass = "" if up is None else "o" if up >= 99.9 else "d" if up >= 98 else "x"
        tip = f"{_day_label(day['date'])} · " + ("No data" if up is None else f"{up:g}% uptime")
        cells.append(f'<i class="{klass}" tabindex="0" data-tip="{escape(tip, quote=True)}"></i>')
    return "".join(cells)


def _component(c: dict[str, Any]) -> str:
    status = c["status"]
    note = f"<small>{escape(c['description'])}</small>" if c["description"] else ""
    uptime = "No history yet" if c["uptime"] is None else f"{c['uptime']:g}% uptime"
    return (
        f'<div class="part {CLASSES[status]}"><div class="head"><div><b>{escape(c["name"])}</b>{note}</div>'
        f'<span class="chip"><i></i>{LABELS[status]}</span></div>'
        f'<div class="bar">{_bar(c["days"])}</div>'
        f'<div class="foot"><span>90 days ago</span><span>{uptime}</span><span>Today</span></div></div>'
    )


def render(data: dict[str, Any]) -> str:
    overall = data["overall"]
    now = datetime.now(UTC)
    parts = data["components"]
    working = sum(1 for c in parts if c["status"] == "operational")
    summary = f"{working} of {len(parts)} systems operational" if parts else "Nothing is being watched yet"
    title = escape(data["title"])
    description = escape(data["description"])
    contact = f'<a href="{escape(data["contact_url"], quote=True)}">Contact support</a>' if data["contact_url"] else "<span></span>"
    icon = f"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Ccircle cx='8' cy='8' r='6' fill='{COLORS[overall].replace('#', '%23')}'/%3E%3C/svg%3E"
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="60"><meta name="robots" content="noindex"><title>{HEADLINES[overall]} · {title}</title>
<link rel="icon" href="{icon}"><style>{CSS}</style></head>
<body><main>
<div class="top"><h1>{title}</h1>{f"<p>{description}</p>" if description else ""}</div>
<div class="card banner {CLASSES[overall]}"><span class="dot live"></span><div><b>{HEADLINES[overall]}</b><small>{summary} · updated {now.strftime("%H:%M")} UTC</small></div></div>
<h2>Systems</h2><div class="card list">{"".join(_component(c) for c in parts)}</div>
<footer class="site">{contact}<span><a href="/status.json">JSON</a>{" · Powered by Pawabase" if data.get("branded", True) else ""}</span></footer>
</main></body></html>"""
