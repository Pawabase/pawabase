"""What a restore rewinds, and what it never touches.

The services' databases hold two kinds of data. **State** is the system itself: application tables, definitions, settings, users, keys.
A restore brings it back to how it was. **History** records what really happened: request logs, runs, events, the audit trail, sign-in
history. That cannot un-happen, so a restore must never rewind it: a log that can be rolled back is not a log, and queued work
"remembered" from before would run twice.

The backup is always every database, whole, so a total loss loses nothing. Which part a restore in place replaces is its own choice, and
this list decides it. Services keep the old table names; one that adds a table of history reports it here.
"""

from __future__ import annotations

HISTORY = frozenset(
    {
        "akz_login_events",
        "akz_org_audit",
        "pb_agent_runs",
        "pb_ai_requests",
        "pb_alarm_events",
        "pb_audit",
        "pb_event_log",
        "pb_failed_jobs",
        "pb_firewall_events",
        "pb_flow_runs",
        "pb_job_runs",
        "pb_mail_log",
        "pb_metrics",
        "pb_realtime_usage_records",
        "pb_request_logs",
        "pb_schedule_runs",
        "pb_status_samples",
        "pb_webhook_deliveries",
    }
)

#: Tendo's own database holds the list of backups and is in use while a restore runs. A restore in place leaves all of it alone.
OWN = "tendo"
