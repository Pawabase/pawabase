"""The runtime agent: what it will carry out, once, and what it refuses."""

import asyncio
import time

import httpx
import pytest

from tendo.instance.models import Project
from tendo.station import protocol
from tendo.station.executor import Executor
from tendo.station.models import AgentOperation
from tendo.station.runner import Agent, ConfigurationError, check_configuration
from tests.conftest import POOL, STATION_TOKEN as SECRET

ENV = "/platform/v1/envs/development"


class FakePlane:
    def __init__(self, jobs=None, down=False):
        self.jobs = list(jobs or [])
        self.reports = []
        self.down = down

    async def poll(self):
        if self.down:
            raise httpx.ConnectError("control plane unreachable")
        jobs, self.jobs = self.jobs, []
        return jobs

    async def report(self, job, *, ok, result=None, error="", retryable=False):
        self.reports.append({"id": job["id"], "ok": ok, "result": result, "error": error, "retryable": retryable})

    async def close(self):
        pass


def job(kind, project_id="local", *, id=None, payload=None, pool=POOL, expires=None, attempt=1):
    body = {
        "id": id or f"op-{kind}-{time.time_ns()}",
        "kind": kind,
        "pool": pool,
        "project_id": project_id,
        "payload": payload or {},
        "expires_at": expires or time.time() + 300,
        "attempt": attempt,
    }
    body["sig"] = protocol.sign_job(SECRET, body)
    return body


def make_agent(api, jobs=None, down=False):
    plane = FakePlane(jobs, down)
    return Agent(api.platform, plane=plane, executor=Executor(api.platform)), plane


def test_a_request_is_only_believed_with_its_signature_and_a_fresh_time():
    envelope = protocol.sign_request(SECRET, "agent-1", {"pool": POOL})
    assert protocol.verify_request(SECRET, envelope) == {"pool": POOL}
    with pytest.raises(protocol.ProtocolError):
        protocol.verify_request("another-secret", envelope)
    tampered = {**envelope, "body": {"pool": "pool-other"}}
    with pytest.raises(protocol.ProtocolError):
        protocol.verify_request(SECRET, tampered)
    with pytest.raises(protocol.ProtocolError):
        protocol.verify_request(SECRET, envelope, now=time.time() + 3600)


def test_an_instruction_must_be_signed_allowed_unexpired_and_for_this_pool():
    good = job("project.create", payload={"name": "Shop", "slug": "shop"})
    assert protocol.verify_job(SECRET, good, pool=POOL)["kind"] == "project.create"
    for bad, why in (
        ({**good, "payload": {"name": "Evil", "slug": "evil"}}, "signature"),
        (job("project.create", pool="pool-other"), "pool"),
        (job("project.create", expires=time.time() - 5), "expired"),
        (job("shell.run"), "not an operation"),
    ):
        with pytest.raises(protocol.ProtocolError, match=why.split()[0]):
            protocol.verify_job(SECRET, bad, pool=POOL)


def test_the_agent_will_not_start_misconfigured(settings):
    settings.station_url = "http://cloud.example.com"
    settings.station_token = "t"
    with pytest.raises(ConfigurationError, match="https"):
        check_configuration(settings)
    settings.station_url = ""
    with pytest.raises(ConfigurationError, match="STATION_URL"):
        check_configuration(settings)


async def test_this_instance_answers_status_and_can_add_an_environment(api):
    jobs = [
        job("project.update", id="op-1", payload={"name": "Shop", "limits": {"rate_limit": 10}}),
        job("environment.create", id="op-2", payload={"slug": "staging"}),
        job("project.status", id="op-3"),
    ]
    agent, plane = make_agent(api, jobs)
    assert await agent.step() == 3
    assert [r["ok"] for r in plane.reports] == [True, True, True]
    status = plane.reports[-1]["result"]
    assert "ready" in status
    assert (await Project.get(id="local")).name == "Shop"


async def test_creating_or_deleting_another_project_is_refused(api):
    agent, plane = make_agent(
        api,
        [
            job("project.create", "someone-else", id="op-c", payload={"name": "Other", "slug": "other"}),
            job("project.delete", "local", id="op-d"),
            job("project.bind_database", "local", id="op-b", payload={"database": {"mode": "managed"}}),
        ],
    )
    assert await agent.step() == 0
    assert all(not r["ok"] for r in plane.reports) and len(plane.reports) == 3


async def test_a_signed_instruction_can_be_pushed_to_the_runtime(api):
    pushed = job("project.update", id="op-push", payload={"name": "Pushed"})
    answer = await api.studio.post("/platform/v1/agent/execute", json={"job": pushed})
    assert answer["ok"] is True
    assert (await Project.get(id="local")).name == "Pushed"
    forged = {**pushed, "id": "op-forged", "payload": {"name": "X"}}
    with pytest.raises(Exception, match="signature"):
        await api.studio.post("/platform/v1/agent/execute", json={"job": forged})


async def test_an_instruction_done_twice_is_answered_not_done_again(api):
    update = job("project.update", id="op-once", payload={"name": "Once"})
    agent, plane = make_agent(api, [update])
    await agent.step()
    plane.jobs = [update]
    await agent.step()
    assert [r["ok"] for r in plane.reports] == [True, True]
    assert plane.reports[1]["result"].get("replayed") is True
    assert (await AgentOperation.get(id="op-once")).status == "done"


async def test_what_the_agent_refuses_is_reported_and_changes_nothing(api):
    tampered = job("project.update", id="op-t", payload={"name": "Shop"})
    tampered["payload"] = {"name": "Evil"}
    other_pool = job("project.update", id="op-p", payload={"name": "Shop"}, pool="pool-other")
    agent, plane = make_agent(api, [tampered, other_pool])
    assert await agent.step() == 0
    assert all(not r["ok"] for r in plane.reports) and len(plane.reports) == 2


async def test_the_agent_survives_an_unreachable_control_plane_and_requests_do_not_need_it(api):
    api.settings.station_poll_seconds = 0.01
    api.platform.settings.station_poll_seconds = 0.01
    agent, plane = make_agent(api, down=True)
    stop = asyncio.Event()
    task = asyncio.create_task(agent.run(stop))
    await asyncio.sleep(0.15)
    assert not task.done()
    assert (await api.http.get("/healthz")).status_code == 200
    plane.down = False
    plane.jobs = [job("project.status", id="op-late")]
    for _ in range(100):
        if plane.reports:
            break
        await asyncio.sleep(0.05)
    stop.set()
    await task
    assert plane.reports and plane.reports[0]["ok"]


def test_core_and_cloud_sign_the_same_way():
    envelope = protocol.sign_request("vector-secret", "agent-1", {"pool": "p", "capacity": 4}, now=1760000000, nonce="n0nce")
    assert envelope["sig"] == "deafb2144b86508fad2af714c3105933ec4300980f1a9cdad2a194abd73e91fb"
