"""Flows and their runs."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from hustl.definitions.models import Definition
from hustl.platform.fields import AnyJSONField


class Flow(Definition):
    """A visual backend flow (``@xyflow/react`` nodes and edges)."""

    definition = AnyJSONField(default=dict)
    enabled = fields.BooleanField(default=True)
    timeout = fields.FloatField(default=60.0)
    record_runs = fields.BooleanField(default=True)
    tags = AnyJSONField(default=list)

    class Meta:
        table = "pb_flows"
        unique_together = (("env", "name"),)
        ordering = ["name"]


class FlowRun(Model):
    """One execution of a flow, with its step trace."""

    id = fields.CharField(max_length=32, primary_key=True)
    env = fields.CharField(max_length=63)
    flow = fields.CharField(max_length=128, db_index=True)
    trigger = fields.CharField(max_length=32)
    status = fields.CharField(max_length=16)
    input = AnyJSONField(null=True)
    output = AnyJSONField(null=True)
    error = fields.TextField(null=True)
    trace = AnyJSONField(default=list)
    logs = AnyJSONField(default=list)
    duration_ms = fields.FloatField(default=0)
    request_id = fields.CharField(max_length=64, null=True)
    job_id = fields.CharField(max_length=64, null=True)

    class Meta:
        table = "pb_flow_runs"
        ordering = ["-created_at"]
