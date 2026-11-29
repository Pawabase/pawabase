"""How Sonar draws things: times, durations, service colours and the waterfall bars of a trace. Plain functions, so they are easy to test."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from rich.text import Text

#: Each service's colour, used everywhere it appears.
SERVICE_STYLE = {
    "api": "bold #5fd7ff",
    "jobs": "bold #ffd75f",
    "flows": "bold #d787ff",
    "webhooks": "bold #87afff",
    "mail": "bold #87d787",
    "events": "bold #d0d0d0",
}
SERVICES = ("api", "jobs", "flows", "webhooks", "mail")
BRAND = "#ff6a00"
#: The windows ``w`` cycles through, in minutes.
WINDOWS = (15, 60, 360, 1440, 10080)
STATUS_MARK = {
    "failed": ("✗", "bold red"),
    "error": ("✗", "bold red"),
    "refused": ("!", "bold yellow"),
    "ok": ("✓", "green"),
    "succeeded": ("✓", "green"),
    "completed": ("✓", "green"),
    "delivered": ("✓", "green"),
    "sent": ("✓", "green"),
}


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def ago(value: str | None, now: datetime | None = None) -> str:
    """``"12s ago"``, ``"4m ago"``, ``"3h ago"``, ``"2d ago"``."""
    when = parse_time(value)
    if when is None:
        return "—"
    seconds = max(0, int(((now or datetime.now(UTC)) - when).total_seconds()))
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size:
            return f"{seconds // size}{unit} ago"
    return f"{seconds}s ago"


def clock(value: str | None) -> str:
    """The local time of day: ``"21:15:36"``."""
    when = parse_time(value)
    return when.astimezone().strftime("%H:%M:%S") if when else "—"


def duration(ms: float | None) -> str:
    if ms is None:
        return "—"
    if ms == 0:
        return "0ms"
    if ms < 1:
        return f"{ms * 1000:.0f}µs"
    if ms < 1000:
        return f"{ms:.0f}ms" if ms >= 10 else f"{ms:.1f}ms"
    if ms < 60_000:
        return f"{ms / 1000:.2f}s"
    return f"{ms / 60_000:.1f}min"


def window_label(minutes: int) -> str:
    if minutes % 1440 == 0:
        days = minutes // 1440
        return f"{days} day" + ("s" if days > 1 else "")
    if minutes % 60 == 0:
        return f"{minutes // 60}h"
    return f"{minutes}m"


def next_window(minutes: int) -> int:
    later = [w for w in WINDOWS if w > minutes]
    return later[0] if later else WINDOWS[0]


def service_text(service: str | None) -> Text:
    return Text(service or "?", style=SERVICE_STYLE.get(service or "", "bold"))


def status_text(status: str | None) -> Text:
    mark, style = STATUS_MARK.get(status or "", ("•", "dim"))
    return Text(mark, style=style)


def error_line(item: dict[str, Any], width: int = 90) -> Text:
    """``FlowError: secret 'X' is not set`` with the kind in red."""
    text = Text()
    if item.get("kind"):
        text.append(str(item["kind"]), style="bold red")
        text.append(": ")
    message = " ".join(str(item.get("message") or "").split())
    if len(message) > width:
        message = message[: width - 1] + "…"
    text.append(message)
    return text


def bar(
    offset_ms: float | None,
    duration_ms: float | None,
    total_ms: float | None,
    width: int = 28,
    *,
    failed: bool = False,
) -> Text:
    """One waterfall row: where a step sits in the whole trace, and how long it took, in ``width`` cells."""
    text = Text()
    if total_ms is None or total_ms <= 0 or offset_ms is None:
        text.append("·" * width, style="grey27")
        return text
    start = max(0, min(width - 1, round(offset_ms / total_ms * width)))
    length = max(1, round((duration_ms or 0) / total_ms * width))
    length = min(length, width - start)
    text.append("·" * start, style="grey27")
    text.append("█" * length, style="bold red" if failed else BRAND)
    text.append("·" * (width - start - length), style="grey27")
    return text


def shorten(value: Any, width: int) -> str:
    text = " ".join(str(value if value is not None else "—").split())
    return text if len(text) <= width else text[: width - 1] + "…"


__all__ = [
    "BRAND",
    "SERVICES",
    "SERVICE_STYLE",
    "WINDOWS",
    "ago",
    "bar",
    "clock",
    "duration",
    "error_line",
    "next_window",
    "parse_time",
    "service_text",
    "shorten",
    "status_text",
    "window_label",
]
