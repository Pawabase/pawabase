"""A flow's `http.request` that gets no answer at all (a timeout, a refused connection) takes its `failed` way out, like an error status."""

import httpx
import pytest

from pawabase_server.flows.api_runtime import ApiRuntime
from pawabase_server.infra import outbound


@pytest.mark.parametrize("error", [httpx.ReadTimeout("slow"), httpx.ConnectError("refused")])
async def test_no_answer_is_a_failed_response_not_a_crashed_flow(monkeypatch, error):
    async def gone(*args, **kwargs):
        raise error

    monkeypatch.setattr(outbound, "request_with_retries", gone)
    runtime = ApiRuntime.__new__(ApiRuntime)
    runtime.platform = type("P", (), {"outbound": None, "settings": type("S", (), {"outbound_allow_hosts": ""})()})()
    response = await runtime.http_request("GET", "https://example.com/x", timeout=1)
    assert response["status"] == 0 and response["body"]["error"] == type(error).__name__
