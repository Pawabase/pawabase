"""Indexes for the lookups Studio makes: a request's runs, events and jobs, and a window of recent ones.

Made with ``IF NOT EXISTS`` when the service starts, so they reach a project whose tables were made before them as well as a new one.
"""

from __future__ import annotations

from tortoise import connections

INDEXES = (
    "CREATE INDEX IF NOT EXISTS pb_ix_flow_runs_request ON pb_flow_runs (request_id) WHERE request_id IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS pb_ix_flow_runs_created ON pb_flow_runs (created_at DESC)",
    "CREATE INDEX IF NOT EXISTS pb_ix_flow_runs_status ON pb_flow_runs (status, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS pb_ix_event_log_request ON pb_event_log (request_id) WHERE request_id IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS pb_ix_event_log_created ON pb_event_log (created_at DESC)",
    "CREATE INDEX IF NOT EXISTS pb_ix_job_runs_created ON pb_job_runs (created_at DESC)",
    "CREATE INDEX IF NOT EXISTS pb_ix_job_runs_status ON pb_job_runs (status, created_at DESC)",
)


async def ensure() -> None:
    connection = connections.get("default")
    for statement in INDEXES:
        await connection.execute_script(statement)
