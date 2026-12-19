"""Issues: failures from every part of the platform grouped by what went wrong, counted once, reopened when they come back, and changed
from Studio."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from nesto.observe.issues import alerts, collector, fingerprint, store
from nesto.observe.issues.models import (
    Issue,
    IssueCursor,
    IssueOccurrence,
    IssueSettings,
)
from nesto.observe.mcp.client import ServiceError
from nesto.observe.requests.models import RequestLog
from tests.observe.conftest import FlowRun, JobRun

ENV = "/platform/v1/envs/development"


class FakeMail:
    def __init__(self) -> None:
        self.sent: list[tuple[list[str], str, str]] = []

    async def send(self, state, to, subject="", *, text=None, **_):
        self.sent.append((list(to), subject, text or ""))


class FakePlatform:
    def __init__(self) -> None:
        self.mail = FakeMail()

    async def state(self, env):
        return env


async def fail_request(number: int, *, route: str = "/rest/v1/orders/{id}", error: str | None = None, env: str = "development",
                       when: datetime | None = None) -> RequestLog:
    at = (when or datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    return await RequestLog.create(
        request_id=f"req{number}", service="pawabase", env=env, method="GET", path=route.replace("{id}", str(number)), route=route,
        status=500, duration_ms=12, started_at=at, error=error or f"pawabase_server.data.errors.OrderMissing: order {number} not found",
    )


async def sweep(api, platform=None, *, later: timedelta = timedelta(minutes=1)) -> dict[str, int]:
    """Run the collector as if a minute (by default) had passed, past the settle margin."""
    held = platform or api.nesto
    return await collector.collect(held, now=datetime.now(UTC) + later)


# ── grouping ─────────────────────────────────────────────────────────────

def test_the_same_error_with_different_values_is_one_fingerprint():
    a = {"service": "api", "kind": "OrderMissing", "title": "GET /rest/v1/orders/{id}", "message": "order 81723 not found"}
    b = {**a, "message": "order 99120 not found"}
    other_route = {**a, "title": "GET /rest/v1/carts/{id}"}
    other_kind = {**a, "kind": "Timeout"}
    assert fingerprint.of(a) == fingerprint.of(b)
    assert fingerprint.of(a) != fingerprint.of(other_route)
    assert fingerprint.of(a) != fingerprint.of(other_kind)


def test_normalize_takes_out_everything_that_varies():
    text = "user 'ada@x.io' 01HZX3K5V8Q6R2T4Y7W9N1M3P5 at 2026-12-13T08:00:00Z from 10.0.0.4: id 550e8400-e29b-41d4-a716-446655440000 (42)"
    assert fingerprint.normalize(text) == "user '<value>' <id> at <time> from <ip>: id <uuid> (<n>)"
    # only the first line counts: tracebacks differ in their line numbers
    assert fingerprint.normalize("Boom: x\n  File a.py line 10") == fingerprint.normalize("Boom: x\n  File a.py line 99")


def test_a_raw_path_is_grouped_by_its_shape():
    assert fingerprint.culprit({"service": "api", "title": "GET /rest/v1/orders/123/items?x=1"}) == "GET /rest/v1/orders/{value}/items"
    assert fingerprint.culprit({"service": "flows", "title": "flow checkout", "step": "charge (http)"}) == "flow checkout › charge"


# ── collecting ───────────────────────────────────────────────────────────

async def test_failures_become_one_issue_counted_once(api):
    for n in range(3):
        await fail_request(n)
    await fail_request(9, route="/rest/v1/carts/{id}", error="Timeout: upstream took too long")
    result = await sweep(api)
    assert result == {"recorded": 4, "new": 2, "regressed": 0}
    orders = await Issue.get(culprit="GET /rest/v1/orders/{id}")
    assert orders.count == 3 and orders.service == "api" and orders.status == "unresolved"
    assert orders.title == "OrderMissing: order 2 not found" or orders.title.startswith("OrderMissing: order")
    # a second pass re-reads the overlap window and counts nothing twice
    assert (await sweep(api))["recorded"] == 0
    assert (await Issue.get(id=orders.id)).count == 3
    assert await IssueOccurrence.filter(issue_id=orders.id).count() == 3
    assert await IssueCursor.exists(source="api")


async def test_a_resolved_issue_that_fails_again_is_a_regression(api):
    await fail_request(1)
    await sweep(api)
    issue = await Issue.get(env="development")
    issue.status, issue.resolved_at = "resolved", datetime.now(UTC)
    await issue.save()
    await fail_request(2, when=datetime.now(UTC) + timedelta(seconds=5))
    result = await sweep(api, later=timedelta(minutes=2))
    assert result["regressed"] == 1
    back = await Issue.get(id=issue.id)
    assert back.status == "unresolved" and back.times_regressed == 1 and back.resolved_at is None and back.count == 2


async def test_flows_and_jobs_count_once_as_the_flow_that_broke(api):
    job = await JobRun.create(id="job1", queue="default", env="development", job="flow", target="checkout", status="failed", error="FlowError: card declined")
    await FlowRun.create(
        id="run1", env="development", flow="checkout", trigger="event", status="failed", error="FlowError: card declined", job_id=job.id,
        trace=[{"node": "charge", "block": "http", "status": "failed", "error": "FlowError: card declined"}],
    )
    await sweep(api)
    issues = await Issue.filter(env="development")
    assert [(i.service, i.culprit) for i in issues] == [("flows", "flow checkout › charge")]


# ── alerts ───────────────────────────────────────────────────────────────

async def test_new_issues_are_one_email_per_environment_and_only_to_recipients(api):
    platform = FakePlatform()

    async def mail(env, to, subject, text):
        platform.mail.sent.append((list(to), subject, text))

    api.nesto.observe.mail = mail
    await fail_request(1)
    await sweep(api)
    assert platform.mail.sent == []  # nobody set up: quiet
    await IssueSettings.create(env="development", recipients=["ops@example.com"])
    for n in range(5):
        await fail_request(100 + n, route=f"/rest/v1/thing{n}/{{id}}")
    await sweep(api, later=timedelta(minutes=2))
    assert len(platform.mail.sent) == 1
    to, subject, text = platform.mail.sent[0]
    assert to == ["ops@example.com"] and subject == "[development] 5 new issues" and "thing0" in text


def test_a_message_names_at_most_ten_issues():
    many = [Issue(env="e", title=f"Boom {n}", culprit="x", service="api", count=1) for n in range(12)]
    subject, text = alerts.compose("e", many, [])
    assert subject == "[e] 12 new issues" and "…and 2 more." in text


# ── the API ──────────────────────────────────────────────────────────────

async def test_studio_lists_reads_and_resolves_issues(api):
    for n in range(2):
        await fail_request(n)
    await fail_request(5, route="/rest/v1/carts/{id}", error="Timeout: slow")
    await sweep(api)
    page = await api.studio.get(f"{ENV}/issues")
    assert page["total"] == 2 and page["counts"] == {"unresolved": 2, "resolved": 0, "ignored": 0}
    top = next(i for i in page["data"] if i["culprit"] == "GET /rest/v1/orders/{id}")
    assert top["count"] == 2 and top["last_24h"] == 2

    detail = await api.studio.get(f"{ENV}/issues/{top['id']}")
    assert len(detail["histogram"]["24h"]) == 24 and sum(b["count"] for b in detail["histogram"]["24h"]) == 2
    assert len(detail["recent"]) == 2 and detail["recent"][0]["service"] == "api"

    resolved = await api.studio.patch(f"{ENV}/issues/{top['id']}", json={"action": "resolve"})
    assert resolved["status"] == "resolved" and resolved["resolved_at"]
    assert (await api.studio.get(f"{ENV}/issues"))["counts"]["resolved"] == 1
    assert (await api.studio.get(f"{ENV}/issues", params={"status": "resolved"}))["data"][0]["id"] == top["id"]

    searched = await api.studio.get(f"{ENV}/issues", params={"q": "slow", "status": "all"})
    assert [i["culprit"] for i in searched["data"]] == ["GET /rest/v1/carts/{id}"]


async def test_ignore_for_a_while_assign_bulk_and_delete(api):
    await fail_request(1)
    await fail_request(2, route="/rest/v1/carts/{id}", error="Timeout: slow")
    await sweep(api)
    ids = [i["id"] for i in (await api.studio.get(f"{ENV}/issues"))["data"]]
    ignored = await api.studio.patch(f"{ENV}/issues/{ids[0]}", json={"action": "ignore", "minutes": 60})
    assert ignored["status"] == "ignored" and ignored["ignored_until"]
    assigned = await api.studio.patch(f"{ENV}/issues/{ids[1]}", json={"action": "assign", "assignee": "ada@example.com"})
    assert assigned["assignee"] == "ada@example.com"
    assert (await api.studio.post(f"{ENV}/issues/bulk", json={"action": "resolve", "ids": ids}))["changed"] == 2
    await api.studio.patch(f"{ENV}/issues/{ids[0]}", json={"action": "delete"})
    assert not await Issue.exists(id=ids[0]) and not await IssueOccurrence.filter(issue_id=ids[0]).exists()
    with pytest.raises(ServiceError) as missing:
        await api.studio.get(f"{ENV}/issues/{ids[0]}")
    assert missing.value.status == 404


async def test_bad_input_is_refused(api):
    with pytest.raises(ServiceError) as status:
        await api.studio.get(f"{ENV}/issues", params={"status": "open"})
    assert status.value.status == 422
    with pytest.raises(ServiceError) as service:
        await api.studio.get(f"{ENV}/issues", params={"service": "billing"})
    assert service.value.status == 422
    with pytest.raises(ServiceError) as recipients:
        await api.studio.put(f"{ENV}/issue-settings", json={"recipients": ["not-an-email"]})
    assert recipients.value.status == 422


async def test_alert_settings_round_trip(api):
    saved = await api.studio.put(f"{ENV}/issue-settings", json={"recipients": ["a@x.io", "A@x.io", "b@x.io"], "notify_regressions": False})
    assert saved == {"env": "development", "recipients": ["a@x.io", "b@x.io"], "notify_new": True, "notify_regressions": False}
    assert await api.studio.get(f"{ENV}/issue-settings") == saved


async def test_the_story_behind_an_occurrence_is_its_trace(api):
    await fail_request(7)
    await sweep(api)
    issue = await Issue.get(env="development")
    occurrence = await IssueOccurrence.get(issue_id=issue.id)
    story = await api.studio.get(f"{ENV}/issues/{issue.id}/occurrences/{occurrence.id}/trace")
    assert story["request_id"] == "req7" and story["failed"][0]["error"]["kind"] == "OrderMissing"


async def test_record_is_safe_to_repeat(api):
    failure = {"service": "api", "env": "development", "ref": "request:x", "kind": "Boom", "title": "GET /a", "message": "bad",
               "at": datetime.now(UTC).isoformat(), "trace": "x", "changed": datetime.now(UTC)}
    first = await store.record([failure])
    again = await store.record([failure])
    assert first.recorded == 1 and len(first.new) == 1 and again.recorded == 0
    assert (await Issue.get(env="development")).count == 1


async def test_old_occurrences_go_with_the_request_log_and_the_issue_stays(api):

    from nesto.observe.activity import retention

    await fail_request(1)
    await sweep(api)
    issue = await Issue.get(env="development")
    await IssueOccurrence.filter(issue_id=issue.id).update(at=datetime.now(UTC) - timedelta(days=40))
    api.nesto.settings.request_retention_days = 30
    removed = await retention.sweep(api.nesto)
    assert removed.get("request_retention_days", 0) >= 1
    assert not await IssueOccurrence.filter(issue_id=issue.id).exists()
    assert (await Issue.get(id=issue.id)).count == 1


async def test_who_resolved_is_the_person_named_in_the_service_token(api):

    await fail_request(1)
    await sweep(api)
    issue = await Issue.get(env="development")
    await api.studio.patch(
        f"{ENV}/issues/{issue.id}",
        json={"action": "resolve"},
        headers=api.kessi.headers(user="ada", secret=True, env="development"),
    )
    assert (await Issue.get(id=issue.id)).resolved_by == "ada@example.com"
