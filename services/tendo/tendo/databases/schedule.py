"""When backups are taken and how long they are kept, within what the project's plan allows."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from tendo.databases.tools import BackupError
from tendo.instance.models import Project
from tendo.settings import Settings

DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
FREQUENCY_HOURS = {"hourly": 1, "daily": 24, "weekly": 168}
NOT_INCLUDED = "Database backups come with a paid plan. Upgrade to turn them on."


def allowance(project: Project) -> dict[str, Any]:
    """What the project's plan allows for database backups. A project with no plan limits (a self-hosted installation) may have any;
    one whose plan names the shortest time between backups may have them no more often than that, and none when it is 0 (Free).
    A project with limits that do not name it (not yet updated by the control plane, e.g. a stopped one) has none until they do."""
    limits = project.limits or {}
    if not limits:  # no plan at all: a self-hosted installation, which may back up as it likes
        return {"allowed": True, "every_hours": 1, "keep_days": 0, "frequencies": list(FREQUENCY_HOURS)}
    if "database_backup_every_hours" not in limits:  # a plan that has not said yet (limits not pushed to it): none until it does
        return {"allowed": False, "every_hours": 0, "keep_days": 0, "frequencies": []}
    hours = int(limits["database_backup_every_hours"] or 0)
    return {
        "allowed": hours > 0,
        "every_hours": hours,
        "keep_days": int(limits.get("database_backup_keep_days") or 0),
        "frequencies": [name for name, each in FREQUENCY_HOURS.items() if hours > 0 and each >= hours],
    }


def need_plan(project: Project) -> None:
    """Refuse a backup the plan does not include."""
    if not allowance(project)["allowed"]:
        raise BackupError(NOT_INCLUDED)


def schedule_of(settings: Settings, project: Project) -> dict[str, Any]:
    """The project's backup schedule: what its owner saved, or (until they turn it on) off, daily at 03:00 UTC with the installation's
    retention. Automatic backups are opt-in: nothing is scheduled until the owner switches it on."""
    plan = allowance(project)
    schedule = schedule_from(settings, (project.details or {}).get("backup_schedule") or {})
    if plan["allowed"] and schedule["frequency"] not in plan["frequencies"]:
        schedule["frequency"] = plan["frequencies"][0]  # a plan change moved the limit: the schedule follows it
    if plan["keep_days"]:
        schedule["keep_days"] = min(schedule["keep_days"] or plan["keep_days"], plan["keep_days"])
    schedule["enabled"] = schedule["enabled"] and plan["allowed"]
    return schedule


def schedule_from(settings: Settings, saved: dict[str, Any]) -> dict[str, Any]:
    frequency = saved.get("frequency") if saved.get("frequency") in ("hourly", "daily", "weekly") else "daily"
    return {
        "enabled": bool(saved.get("enabled", False)),
        "frequency": frequency,
        "hour": min(23, max(0, int(saved.get("hour", 3)))),
        "weekday": min(6, max(0, int(saved.get("weekday", 0)))),
        "keep_last": max(0, int(saved.get("keep_last", settings.backup_keep_last))),
        "keep_days": max(0, int(saved.get("keep_days", settings.backup_keep_days))),
    }


def clean_schedule(
    settings: Settings, body: dict[str, Any], project: Project | None = None
) -> dict[str, Any]:
    """A schedule as the page sends it, made safe to store, and within what the project's plan allows."""
    if body.get("frequency") not in ("hourly", "daily", "weekly"):
        raise BackupError("frequency is hourly, daily or weekly")
    if project is not None:
        plan = allowance(project)
        if not plan["allowed"]:
            raise BackupError(NOT_INCLUDED)
        if body["frequency"] not in plan["frequencies"]:
            raise BackupError(
                f"Your plan backs up at most every {plan['every_hours']} hours: choose {' or '.join(plan['frequencies'])}."
            )
        if plan["keep_days"] and int(body.get("keep_days") or 0) > plan["keep_days"]:
            raise BackupError(f"Your plan keeps backups for up to {plan['keep_days']} days.")
    return schedule_from(settings, body)


def latest_slot(schedule: dict[str, Any], now: datetime) -> datetime:
    """The most recent moment the schedule says a backup should have been taken."""
    if schedule["frequency"] == "hourly":
        return now.replace(minute=0, second=0, microsecond=0)
    slot = now.replace(hour=schedule["hour"], minute=0, second=0, microsecond=0)
    if schedule["frequency"] == "daily":
        return slot if slot <= now else slot - timedelta(days=1)
    slot -= timedelta(days=(slot.weekday() - schedule["weekday"]) % 7)
    return slot if slot <= now else slot - timedelta(days=7)


def next_slot(schedule: dict[str, Any], now: datetime) -> datetime:
    step = {"hourly": timedelta(hours=1), "daily": timedelta(days=1), "weekly": timedelta(days=7)}
    return latest_slot(schedule, now) + step[schedule["frequency"]]


def schedule_line(schedule: dict[str, Any]) -> str:
    if not schedule["enabled"]:
        return "Off"
    if schedule["frequency"] == "hourly":
        return "Every hour"
    at = f"{schedule['hour']:02d}:00 UTC"
    if schedule["frequency"] == "daily":
        return f"Every day at {at}"
    return f"Every {DAYS[schedule['weekday']]} at {at}"
