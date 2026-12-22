"""Flowrun's logs, kept for ``*_retention_days`` (0: for ever): flow runs, events, webhook deliveries, finished jobs and inbound calls."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from flowrun.events.models import EventLog
from flowrun.flows.models import FlowRun
from flowrun.hooks.models import WebhookDelivery
from flowrun.jobs.models import JobRun


async def sweep(settings: Any) -> dict[str, int]:
    removed: dict[str, int] = {}
    now = datetime.now(UTC)
    for name, model, days, extra in (
        ("flow_runs", FlowRun, settings.flow_run_retention_days, {}),
        ("events", EventLog, settings.event_log_retention_days, {}),
        ("webhook_deliveries", WebhookDelivery, settings.webhook_delivery_retention_days, {}),
        ("jobs", JobRun, settings.job_run_retention_days, {"status__in": ["completed", "failed"]}),
    ):
        if days and days > 0:
            removed[name] = await model.filter(created_at__lt=now - timedelta(days=days), **extra).delete()
    return removed
