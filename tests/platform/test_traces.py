"""Following failures across the platform: the agent's failure feed and traces, against a real application on SQLite."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from sillo.testclient import AsyncTestClient

from pawabase_server.agent.service import keys
from pawabase_server.agent.service.app import create_agent_app
from pawabase_server.db.database import database
from pawabase_server.db.models import (
    Environment,
    EventLog,
    FlowRun,
    JobRun,
    MailLog,
    Project,
    RequestLog,
    WebhookDelivery,
    WebhookEndpoint,
)
from pawabase_server.observability.traces import split_error

ENV = "acme-shop-development"


@pytest.fixture
async def service(settings, tmp_path, monkeypatch):
    settings.agent_secret_seed = "seed-for-derived-role-passwords-0123456789"
    settings.agent_database_host = "data"
    monkeypatch.setenv(
        "PAWABASE_AGENT_DATABASES",
        json.dumps({"data": f"sqlite://{tmp_path}/{{database}}/{{{{env}}}}.db"}),
    )
    app = create_agent_app(settings)
    await app._startup()
    client = AsyncTestClient(app, base_url="http://agent.test")
    try:
        yield client
    finally:
        await client.aclose()
        await app._shutdown()


async def read_key():
    full, _ = await keys.create_key("sonar", "read")
    return {"authorization": f"Bearer {full}"}


async def a_failing_checkout(settings):
    """A request that failed in the database, queued a flow that failed at one step, emitted an event whose webhook failed; and a mail that
    bounced on its own."""
    now = datetime.now(UTC)
    async with database(settings):
        project = await Project.create(id="p1", name="Shop", slug="acme-shop")
        env = await Environment.create(name=ENV, project=project, slug="development")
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
        )
        await FlowRun.create(
            id="flow-1",
            env=ENV,
            flow="send_receipt",
            trigger="event",
            status="failed",
            job_id="job-1",
            error="FlowError: secret 'PAYSTACK_SECRET_KEY' is not set",
            duration_ms=12.0,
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
        )
        await EventLog.create(
            event_id="evt-1",
            env=ENV,
            name="orders.failed",
            source="api",
            request_id="req-1",
            occurred_at=(now - timedelta(seconds=29)).isoformat(),
        )
        hook = await WebhookEndpoint.create(
            environment=env, name="crm", url="https://crm.test/hook", secret_ciphertext="x"
        )
        await WebhookDelivery.create(
            endpoint=hook,
            event_id="evt-1",
            event="orders.failed",
            status="failed",
            attempts=5,
            response_status=502,
        )
        await MailLog.create(
            env=ENV,
            to=["ada@acme.test"],
            subject="Your receipt",
            status="failed",
            error="SMTPRecipientsRefused: mailbox full",
        )
        other = await Environment.create(name="zed-blog-development", slug="development")
        await JobRun.create(
            id="job-3",
            env=other.name,
            queue="default",
            job="ExportJob",
            target="x",
            status="failed",
            error="ValueError: elsewhere",
        )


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


async def test_the_feed_has_every_kind_of_failure_with_its_step_and_project(service, settings):
    await a_failing_checkout(settings)
    headers = await read_key()
    answer = (
        await service.get("/agent/v1/traces/failures", params={"minutes": 60}, headers=headers)
    ).json()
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


async def test_the_feed_filters_by_project_service_and_words(service, settings):
    await a_failing_checkout(settings)
    headers = await read_key()
    get = lambda **params: service.get("/agent/v1/traces/failures", params=params, headers=headers)  # noqa: E731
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


async def test_a_trace_joins_the_request_its_jobs_flows_events_and_deliveries(service, settings):
    await a_failing_checkout(settings)
    headers = await read_key()
    for ref in ("req-1", "job:job-1", "flow:flow-1", "event:evt-1"):
        answer = await service.get(f"/agent/v1/traces/{ref}", headers=headers)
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


async def test_a_job_or_mail_with_no_request_is_its_own_trace_and_unknown_refs_are_404(
    service, settings
):
    await a_failing_checkout(settings)
    headers = await read_key()
    alone = (await service.get("/agent/v1/traces/job:job-2", headers=headers)).json()
    assert alone["request_id"] is None and [n["id"] for n in alone["nodes"]] == ["job:job-2"]
    async with database(settings):
        mail = await MailLog.get(subject="Your receipt")
    assert (await service.get(f"/agent/v1/traces/mail:{mail.id}", headers=headers)).json()["nodes"][
        0
    ]["error"]["kind"] == "SMTPRecipientsRefused"
    missing = await service.get("/agent/v1/traces/nothing-like-this", headers=headers)
    assert missing.status_code == 404 and missing.json()["error"] == "not_found"


async def test_top_groups_what_repeats(service, settings):
    await a_failing_checkout(settings)
    top = (await service.get("/agent/v1/traces/top", headers=await read_key())).json()["data"]
    assert {(g["service"], g["what"]) for g in top} >= {
        ("api", "/rest/v1/orders → 500"),
        ("flows", "flow send_receipt"),
        ("jobs", "ExportJob → orders.csv"),
    }
    assert all(g["count"] >= 1 for g in top)


async def test_traces_need_a_key(service):
    assert (await service.get("/agent/v1/traces/failures")).status_code == 401
