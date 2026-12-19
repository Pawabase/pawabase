"""Schedules, their runs, and the lease of the scheduler that fires them."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from hustl.definitions.models import Definition
from hustl.platform.fields import AnyJSONField, Stamped


class Schedule(Definition):
    """Scheduled work, run by Sillo's scheduler in the scheduler process.

    Attributes:
        cron: A cron expression, or
        interval_seconds: an interval.
        target_type: ``flow`` or ``event``.
        payload: Input for the flow, or the event payload.
    """

    cron = fields.CharField(max_length=64, null=True)
    interval_seconds = fields.IntField(null=True)
    target_type = fields.CharField(max_length=16)
    target = fields.CharField(max_length=255)
    payload = AnyJSONField(null=True)
    enabled = fields.BooleanField(default=True)
    last_run_at = fields.DatetimeField(null=True)
    last_status = fields.CharField(max_length=20, null=True)
    run_count = fields.IntField(default=0)
    #: IANA zone a cron expression is read in (``Africa/Lagos``); empty is UTC.
    timezone = fields.CharField(max_length=64, null=True)
    #: ``allow``: fire even while the previous run is still queued or running. ``skip``: skip that firing.
    overlap = fields.CharField(max_length=8, default="allow")
    #: Fire once on start when a cron slot was missed while no scheduler was running.
    catch_up = fields.BooleanField(default=False)

    class Meta:
        table = "pb_schedules"
        unique_together = (("env", "name"),)
        ordering = ["name"]


class ScheduleRun(Stamped):
    """One firing of a schedule: when, what happened, and the job it queued (whose outcome, timing and error are on its JobRun).

    Keyed by environment and schedule name rather than the schedule's row, so the history outlives the schedule being saved again (a
    version, a promotion). A flow with its own schedule trigger is ``flow:<name>``. The newest 200 per schedule are kept.
    """

    env = fields.CharField(max_length=63)
    schedule = fields.CharField(max_length=200)
    fired_at = fields.DatetimeField(auto_now_add=True)
    #: ``queued`` (a job was queued), ``emitted`` (an event), ``skipped`` (the last run was still going), ``limit`` (this month's flow
    #: runs are used up), ``failed`` (it could not be fired).
    status = fields.CharField(max_length=16)
    manual = fields.BooleanField(default=False)
    job_id = fields.CharField(max_length=64, null=True)
    error = fields.TextField(null=True)

    class Meta:
        table = "pb_schedule_runs"
        indexes = (("env", "schedule", "fired_at"),)


class Lease(Model):
    """A named lease one process holds at a time (the scheduler's leadership), renewed before ``expires_at``."""

    name = fields.CharField(max_length=64, primary_key=True)
    holder = fields.CharField(max_length=200)
    expires_at = fields.DatetimeField()

    class Meta:
        table = "pb_leases"
