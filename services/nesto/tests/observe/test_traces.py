"""Following failures across the platform: the failure feed and traces."""

import json
from datetime import UTC, datetime, timedelta

from nesto.delivery.mail.models import MailLog
from nesto.observe.requests.models import RequestLog
from nesto.observe.traces.service import split_error
from tests.observe.conftest import (
    EventLog,
    FlowRun,
    JobRun,
    WebhookDelivery,
    WebhookEndpoint,
)

ENV = "acme-shop-development"


async def a_failing_checkout(api):
    """A request that failed in the database, queued a flow that failed at one step, emitted an event whose webhook failed; and a mail that
    bounced on its own."""
    now = datetime.now(UTC)
    api.nesto.settings.project_ref = "acme-shop"
    api.kessi.envs = list({*api.kessi.envs, ENV, "zed-blog-development"})
    await api.nesto.redis.hset(
        "pawabase:environments",
        mapping={
            ENV: json.dumps({"default": True, "settings": {}}),
            "zed-blog-development": json.dumps({"default": False, "settings": {}}),
            "development": json.dumps({"default": False, "settings": {}}),
            "production": json.dumps({"default": False, "settings": {}}),
        },
    )
    await RequestLog.create(
        request_id="req-1",
        service="api",
        env=ENV,
        method="POST",
        path="/rest/v1/orders",
        route="/rest/v1/orders",
        status=500,
        duration_ms=41.5,
        started_at=(now - timedelta(seconds=30)).isoformat(),
        error='asyncpg.exceptions.UniqueViolationError: duplicate key value violates unique constraint "orders_ref"',
        notes={
            "spans": [
                {
                    "id": 1,
                    "parent": None,
                    "kind": "policy",
                    "name": "orders.create",
                    "start_ms": 1.0,
                    "duration_ms": 2.0,
                    "status": "ok",
                    "attrs": {},
                },
                {
                    "id": 2,
                    "parent": None,
                    "kind": "db",
                    "name": "INSERT INTO orders",
                    "start_ms": 4.0,
                    "duration_ms": 30.0,
                    "status": "error",
                    "attrs": {"error": "UniqueViolationError: duplicate key"},
                },
            ],
            "traceback": "routes/orders.py:12 in create",
        },
    )
    await JobRun.create(
        id="job-1",
        env=ENV,
        queue="flows",
        job="RunFlowJob",
        target="send_receipt",
        request_id="req-1",
        status="failed",
        attempts=3,
        max_attempts=3,
        error="pawabase_server.flows.engine.FlowError: secret 'PAYSTACK_SECRET_KEY' is not set",
        started_at=now - timedelta(seconds=29),
        finished_at=now - timedelta(seconds=28),
        created_at=now - timedelta(seconds=29),
        updated_at=now - timedelta(seconds=28),
    )
    await FlowRun.create(
        id="flow-1",
        env=ENV,
        flow="send_receipt",
        trigger="event",
        status="failed",
        job_id="job-1",
        request_id="req-1",
        error="FlowError: secret 'PAYSTACK_SECRET_KEY' is not set",
        duration_ms=12.0,
        created_at=now - timedelta(seconds=29),
        updated_at=now - timedelta(seconds=28),
        trace=[
            {
                "node": "start",
                "block": "trigger.event",
                "status": "succeeded",
                "sequence": 1,
                "started_at": (now - timedelta(seconds=29)).timestamp(),
                "duration_ms": 0.2,
            },
            {
                "node": "key",
                "block": "secret.get",
                "status": "failed",
                "sequence": 2,
                "error": "FlowError: secret 'PAYSTACK_SECRET_KEY' is not set",
                "started_at": (now - timedelta(seconds=29)).timestamp(),
                "duration_ms": 0.1,
            },
        ],
    )
    await JobRun.create(
        id="job-2",
        env=ENV,
        queue="default",
        job="ExportJob",
        target="orders.csv",
        status="failed",
        attempts=1,
        max_attempts=1,
        error="OSError: disk full",
        created_at=now,
        updated_at=now,
        finished_at=now,
    )
    await EventLog.create(
        id="evt-1",
        event_id="evt-1",
        env=ENV,
        name="orders.failed",
        source="api",
        request_id="req-1",
        occurred_at=(now - timedelta(seconds=29)).isoformat(),
        created_at=now - timedelta(seconds=29),
    )
    await WebhookEndpoint.create(id="hook-1", env=ENV, name="crm", url="https://crm.test/hook")
    await WebhookDelivery.create(
        id="del-1",
        env=ENV,
        endpoint="crm",
        event_id="evt-1",
        event="orders.failed",
        status="failed",
        attempts=5,
        response_status=502,
        created_at=now,
        updated_at=now,
    )
    await MailLog.create(
        env=ENV,
        to=["ada@acme.test"],
        subject="Your receipt",
        status="failed",
        error="SMTPRecipientsRefused: mailbox full",
    )
    await JobRun.create(
        id="job-3",
        env="zed-blog-development",
        queue="default",
        job="ExportJob",
        target="x",
        status="failed",
        error="ValueError: elsewhere",
        created_at=now,
        updated_at=now,
    )


def headers(api):
    from gatekit.testing import SECRET

    api.kessi.keys[SECRET] = {
        **api.kessi.keys[SECRET],
        "environments": list({*api.kessi.envs, ENV, "zed-blog-development"}),
    }
    return api.kessi.headers(secret=True, env=ENV)


def test_errors_are_split_into_their_kind_and_message():
    assert split_error("pawabase_server.flows.engine.FlowError: secret 'X' is not set") == (
        "FlowError",
        "secret 'X' is not set",
    )
    assert split_error("OutboundRefused: resolves to a private address") == (
        "OutboundRefused",
        "resolves to a private address",
    )
    assert split_error("plain words") == (None, "plain words")
    assert split_error(None) == (None, None)


async def test_the_feed_has_every_kind_of_failure_with_its_step_and_project(api):
    await a_failing_checkout(api)
    answer = (await api.http.get("/ops/v1/traces/failures", params={"minutes": 60}, headers=headers(api))).json()
    by_id = {f["id"]: f for f in answer["data"]}
    request = next(f for f in answer["data"] if f["service"] == "api")
    assert (
        request["kind"] == "UniqueViolationError"
        and request["step"] == "db: INSERT INTO orders"
        and request["trace"] == "req-1"
    )
    assert request["project"] == "acme-shop" and request["title"] == "POST /rest/v1/orders"
    flow = by_id["flow:flow-1"]
    assert (
        flow["step"] == "key (secret.get)"
        and flow["kind"] == "FlowError"
        and "PAYSTACK_SECRET_KEY" in flow["message"]
    )
    assert (
        "job:job-1" not in by_id
    )  # the job that ran the flow is shown once, as the flow run that says which step broke
    assert (
        by_id["job:job-2"]["message"] == "disk full" and by_id["job:job-2"]["trace"] == "job:job-2"
    )
    assert next(f for f in answer["data"] if f["service"] == "webhooks")["kind"] == "HTTP 502"
    assert (
        next(f for f in answer["data"] if f["service"] == "mail")["kind"] == "SMTPRecipientsRefused"
    )
    assert answer["counts"] == {"api": 1, "jobs": 2, "flows": 1, "webhooks": 1, "mail": 1}
    times = [f["at"] for f in answer["data"]]
    assert times == sorted(times, reverse=True)


async def test_the_feed_filters_by_project_service_and_words(api):
    await a_failing_checkout(api)
    get = lambda **params: api.http.get("/ops/v1/traces/failures", params=params, headers=headers(api))  # noqa: E731
    assert {f["id"] for f in (await get(project="acme-shop")).json()["data"]} >= {"flow:flow-1"}
    assert "job:job-3" not in {f["id"] for f in (await get(project="acme-shop")).json()["data"]}
    assert {f["service"] for f in (await get(service="jobs,mail")).json()["data"]} == {
        "jobs",
        "mail",
    }
    assert [f["id"] for f in (await get(q="disk full")).json()["data"]] == ["job:job-2"]
    assert (await get(project="nobody")).json()["data"] == []
    later = (datetime.now(UTC) + timedelta(seconds=5)).isoformat()
    assert (await get(after=later)).json()[
        "data"
    ] == []  # a live view asks only for what failed since its last look


async def test_a_trace_joins_the_request_its_jobs_flows_events_and_deliveries(api):
    await a_failing_checkout(api)
    for ref in ("req-1", "job:job-1", "flow:flow-1", "event:evt-1"):
        answer = await api.http.get(f"/ops/v1/traces/{ref}", headers=headers(api))
        assert answer.status_code == 200, (ref, answer.text)
        trace = answer.json()
        kinds = [n["service"] for n in trace["nodes"]]
        assert trace["request_id"] == "req-1" and set(kinds) == {
            "api",
            "events",
            "jobs",
            "flows",
            "webhooks",
        }, (ref, kinds)
    request = next(n for n in trace["nodes"] if n["service"] == "api")
    assert [c["name"] for c in request["children"]] == [
        "policy: orders.create",
        "db: INSERT INTO orders",
    ]
    assert (
        request["error"]["step"] == "db: INSERT INTO orders"
        and request["error"]["traceback"] == "routes/orders.py:12 in create"
    )
    flow = next(n for n in trace["nodes"] if n["service"] == "flows")
    assert flow["error"]["step"] == "key (secret.get)" and flow["children"][1]["status"] == "failed"
    assert (
        trace["status"] == "failed"
        and trace["projects"] == ["acme-shop"]
        and trace["nodes"][0]["offset_ms"] == 0
    )
    assert {f["service"] for f in trace["failed"]} == {"api", "jobs", "flows", "webhooks"}


async def test_a_job_or_mail_with_no_request_is_its_own_trace_and_unknown_refs_are_404(api):
    await a_failing_checkout(api)
    alone = (await api.http.get("/ops/v1/traces/job:job-2", headers=headers(api))).json()
    assert alone["request_id"] is None and [n["id"] for n in alone["nodes"]] == ["job:job-2"]
    mail = await MailLog.get(subject="Your receipt")
    assert (await api.http.get(f"/ops/v1/traces/mail:{mail.id}", headers=headers(api))).json()["nodes"][
        0
    ]["error"]["kind"] == "SMTPRecipientsRefused"
    missing = await api.http.get("/ops/v1/traces/nothing-like-this", headers=headers(api))
    assert missing.status_code == 404 and missing.json()["error"] == "not_found"


async def test_top_groups_what_repeats(api):
    await a_failing_checkout(api)
    top = (await api.http.get("/ops/v1/traces/top", headers=headers(api))).json()["data"]
    assert {(g["service"], g["what"]) for g in top} >= {
        ("api", "/rest/v1/orders → 500"),
        ("flows", "flow send_receipt"),
        ("jobs", "ExportJob → orders.csv"),
    }
    assert all(g["count"] >= 1 for g in top)


async def test_traces_need_a_key(api):
    assert (await api.inner.get("/ops/v1/traces/failures")).status_code == 401
