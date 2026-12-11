"""What a restore rewinds, and what it never touches.

A project's database holds two kinds of data side by side. **State** is the system itself: your application's tables, the definitions,
settings, users, keys and secrets. A restore brings it back to how it was. **History** is the record of what really happened: request
logs, flow, job, webhook and mail runs, events, the audit trail, sign-in history, alarms and firewall events. That cannot un-happen, so
a restore must never rewind it: a log that can be rolled back is not a log, and queued work that is "remembered" from before would run
twice.

The backup is always the whole database (one ``pg_dump``): a total loss loses nothing. Which part a restore replaces is its own choice.
This module is the one list that says which is which; ``tests`` fail when a new table is neither, or when a history table gains a link
to a state table (a link would follow the old table when the state is swapped, so history tables refer to what they belong to by name).

Registry models (``db.tenancy.REGISTRY_MODELS``) live in the installation's own database, not the project's, so they are in neither.
"""

from __future__ import annotations

HISTORY = frozenset(
    {
        "AgentRun",
        "AiRequest",
        "AlarmEvent",
        "AuditEntry",
        "EventLog",
        "FailedJobRecord",
        "FirewallEvent",
        "FlowRun",
        "JobRun",
        "LoginEvent",
        "MailLog",
        "MetricCounter",
        "OrgAuditEvent",
        "RealtimeUsageRecord",
        "RequestLog",
        "ScheduleRun",
        "StatusSample",
        "WebhookDelivery",
    }
)

#: Links from a history table to a state table that exist today and must be turned into plain name columns before a selective restore
#: can swap state without breaking history (model, field, what it points to). The test pins this list: it can shrink, never grow.
LINKS_TO_REMOVE = frozenset(
    {
        ("AlarmEvent", "rule", "AlarmRule"),
        ("OrgAuditEvent", "organization", "Organization"),
        ("RealtimeUsageRecord", "environment", "Environment"),
        ("WebhookDelivery", "endpoint", "WebhookEndpoint"),
    }
)


def is_history(model_name: str) -> bool:
    return model_name in HISTORY
