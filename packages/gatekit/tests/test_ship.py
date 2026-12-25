import json
import logging

import httpx
from sillo import HttpContext, SilloApp
from sillo.testclient import TestClient

from gatekit.ship import Shipper, install
from gatekit.telemetry import RequestRecord, Telemetry

ENV = {"LOGS_URL": "http://tw.test", "LOGS_TOKEN": "t0k", "LOGS_PROJECT": "p"}


def test_off_unless_both_settings_exist():
    assert install(SilloApp(), "tablo", {}) is None
    assert install(SilloApp(), "tablo", {**ENV, "LOGS_TOKEN": ""}) is None


async def test_warnings_are_batched_to_trafficwatch_and_a_dead_server_is_harmless():
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append((request.url.path, request.headers["authorization"], request.read()))
        return httpx.Response(200, json={"accepted": 1})

    shipper = Shipper(url="http://tw.test", token="t0k", project="p", service="tablo")
    shipper.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    log = logging.getLogger("tablo.thing")
    log.addHandler(shipper)
    log.setLevel(logging.INFO)
    log.info("not shipped")
    log.error("boom %s", 7)
    shipper.measure("up", 1)
    await shipper.post("logs", "events", shipper.logs)
    await shipper.post("metrics", "metrics", shipper.metrics)
    log.removeHandler(shipper)
    assert [s[0] for s in sent] == ["/ingest/v1/logs", "/ingest/v1/metrics"]
    assert sent[0][1] == "Bearer t0k"
    assert b'"boom 7"' in sent[0][2] and b"not shipped" not in sent[0][2] and b'"source":"tablo"' in sent[0][2].replace(b" ", b"")

    async def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("away")

    shipper.client = httpx.AsyncClient(transport=httpx.MockTransport(down))
    shipper.measure("up", 1)
    await shipper.post("metrics", "metrics", shipper.metrics)  # no exception
    assert not shipper.metrics


async def test_a_request_ships_its_trace_and_its_logs_name_it(monkeypatch):
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    app = SilloApp()
    shipper = install(app, "demo")
    shipper.start = shipper.stop = None  # the loops are not under test
    app2 = SilloApp()
    Telemetry("demo").install(app2).add_sink(shipper.trace)

    @app2.get("/rest/v1/thing")
    async def thing(ctx: HttpContext):
        logging.getLogger("demo").error("it broke")
        return {"ok": True}

    with TestClient(app2) as client:
        client.get("/rest/v1/thing?apikey=sekret", headers={"x-request-id": "req-1234567890"})
        client.get("/healthz")
    logging.getLogger().removeHandler(shipper)
    assert [json.loads(t)["request_id"] for t in shipper.traces] == [shipper.logs[-1]["request_id"]]
    assert "sekret" not in str(list(shipper.traces))


async def test_failing_to_send_is_said_once_until_it_works_again(caplog):
    answers = [401, 401, 200, 401]
    shipper = Shipper(url="http://tw.test", token="old", project="p", service="tablo")
    shipper.client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(answers.pop(0))))
    said = []
    for _ in range(4):
        shipper.measure("up", 1)
        await shipper.post("metrics", "metrics", shipper.metrics)
        said.append(len([r for r in caplog.records if r.name == "gatekit.ship"]))
    assert said == [1, 1, 1, 2] and "401" in caplog.text


async def test_only_slow_and_failed_statements_get_a_line_and_all_are_counted():
    shipper = Shipper(url="http://tw.test", token="t0k", project="p", service="tablo")
    spans = [{"kind": "db", "name": name, "duration_ms": took, "status": status, "attrs": {"error": "no"} if status == "error" else {}}
             for name, took, status in (("fast", 1.0, "ok"), ("slow", 80.0, "ok"), ("failed", 2.0, "error"))]  # fmt: skip
    await shipper.trace(RequestRecord(service="tablo", request_id="r1", method="GET", path="/rest/v1/x", route=None, status=200, duration_ms=90, started_at="2026-12-25T00:00:00Z", notes={"spans": spans}))
    assert [line["message"] for line in shipper.logs] == ["slow", "failed"]
    assert len(json.loads(shipper.traces[0])["notes"]["spans"]) == 3  # the trace still has every step
    shipper.count_queries()
    assert {m["name"]: m["value"] for m in shipper.metrics} == {"db_queries": 3, "db_query_ms": 83}
