import asyncio

import pytest

from pawabase_server.agent.service import jobs
from pawabase_server.agent.service.errors import AgentError


@pytest.mark.asyncio
async def test_job_runs_in_background_and_reports_result():
    gate = asyncio.Event()

    async def work():
        await gate.wait()
        return {"backup_id": "b1"}

    started = jobs.start("p1", "archive", work)
    assert started["state"] == "running"
    assert jobs.start("p1", "archive", work)["state"] == "running"  # asking again joins it
    with pytest.raises(AgentError) as busy:
        jobs.start("p1", "resume", work)
    assert busy.value.code == "busy"
    gate.set()
    await asyncio.sleep(0.05)
    assert jobs.read("p1") == {**jobs.read("p1"), "state": "done", "result": {"backup_id": "b1"}}


@pytest.mark.asyncio
async def test_job_failure_is_reported_not_raised():
    async def work():
        raise AgentError("copy not safe", status=409, code="unsafe")

    jobs.start("p2", "archive", work)
    await asyncio.sleep(0.05)
    seen = jobs.read("p2")
    assert seen["state"] == "failed" and seen["status"] == 409 and seen["error"]["error"] == "unsafe"


def test_unknown_job_is_404():
    with pytest.raises(AgentError) as missing:
        jobs.read("nope")
    assert missing.value.status == 404
