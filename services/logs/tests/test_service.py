"""The log service against a real Postgres (``LOGS_TEST_POSTGRES`` as an admin URL): what the services send, the front door's access log, and every read route."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import time
import uuid

import asyncpg
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sillo.testclient import TestClient

from logs.app import create_app
from logs.settings import Settings

ADMIN = os.environ.get("LOGS_TEST_POSTGRES")
TOKEN = "service-token-0123456789"


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


async def run(url: str, sql: str) -> None:
    conn = await asyncpg.connect(url)
    try:
        await conn.execute(sql)
    finally:
        await conn.close()


@pytest.fixture
def database():
    if not ADMIN:
        pytest.skip("no Postgres for the log service's tests")
    name = "logs_test_" + uuid.uuid4().hex[:10]
    base = ADMIN.rsplit("/", 1)[0]
    asyncio.run(run(ADMIN, f'CREATE DATABASE "{name}"'))
    asyncio.run(run(f"{base}/{name}", "CREATE EXTENSION IF NOT EXISTS pg_trgm"))  # the database setup does this once, as the superuser
    yield f"{base}/{name}"
    asyncio.run(run(ADMIN, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture
def key():
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return private, f"k1:{b64(public)}"


def studio_token(private: Ed25519PrivateKey, role: str = "service_role") -> str:
    return jwt.encode({"sub": "me@example.com", "role": role, "exp": int(time.time()) + 600}, private, algorithm="EdDSA", headers={"kid": "k1"})


@pytest.fixture
def client(database, key, tmp_path):
    log = tmp_path / "access.log"
    lines = [
        {"RouterName": "tablo@file", "RequestHost": "p.example.com", "RequestPath": "/rest/v1/orders", "RequestMethod": "GET", "DownstreamStatus": 200, "Duration": 5_000_000, "StartUTC": "2026-12-20T10:00:00.123456789Z", "request_X-Forwarded-For": "1.2.3.4"},
        {"RouterName": "tablo@file", "RequestHost": "p.example.com", "RequestPath": "/rest/v1/orders", "RequestMethod": "POST", "DownstreamStatus": 500, "Duration": 9_000_000, "StartUTC": "2026-12-20T10:00:01.000000000Z", "request_X-Request-Id": "req-1"},
        {"RouterName": "ping@internal", "RequestHost": "p.example.com", "RequestPath": "/ping", "DownstreamStatus": 200, "StartUTC": "2026-12-20T10:00:02Z"},
        {"RouterName": "logs@file", "RequestHost": "p.example.com", "RequestPath": "/logs/v1/overview", "DownstreamStatus": 200, "StartUTC": "2026-12-20T10:00:03Z"},
    ]
    log.write_text("".join(json.dumps(line) + "\n" for line in lines))
    settings = Settings(database_url=database, project="test", token=TOKEN, public_keys=key[1], access_log=str(log), requests_days=36500, logs_days=36500, minute_days=36500, hour_days=36500)
    with TestClient(create_app(settings)) as client:
        yield client


def send(client: TestClient, path: str, **body):
    return client.post(f"/ingest/v1/{path}", json={"source": "tablo", **body}, headers={"authorization": f"Bearer {TOKEN}"})


def read(client: TestClient, key, path: str):
    return client.get(path, headers={"authorization": f"Bearer {studio_token(key[0])}"})


def test_services_send_and_studio_reads(client, key):
    now = "2026-12-20T10:00:05+00:00"
    assert send(client, "logs", events=[{"ts": now, "level": "error", "message": "boom: connection reset", "request_id": "req-1"}, {"ts": now, "level": "info", "message": "hello", "action": "auth.login", "user_id": "u1"}]).json() == {"accepted": 2}
    assert send(client, "traces", traces=[{"request_id": "req-1", "started_at": now, "status": 500, "duration_ms": 9.5, "user": "u1"}]).json() == {"accepted": 1}
    assert send(client, "metrics", metrics=[{"ts": now, "name": "up", "value": 1}, {"ts": now, "name": "cpu_percent", "value": 12.5}]).json() == {"accepted": 2}

    found = read(client, key, "/v1/logs?minutes=100000&q=boom")
    assert found.status_code == 200 and [row["message"] for row in found.json()["data"]] == ["boom: connection reset"]
    trace = read(client, key, "/v1/trace?id=req-1")
    assert trace.status_code == 200 and trace.json()["services"] and trace.json()["logs"]


def test_the_front_doors_access_log_becomes_requests(client, key):
    time.sleep(3.5)  # the reader runs every second and a half
    page = read(client, key, "/v1/requests?minutes=100000&limit=50")
    rows = page.json()["data"]
    assert page.status_code == 200 and sorted((r["method"], r["status"]) for r in rows) == [("GET", 200), ("POST", 500)]  # not the ping, not Studio's own reads
    assert "project" not in rows[0]
    overview = read(client, key, "/v1/overview?minutes=100000").json()
    assert overview["totals"]["requests"] == 2 and overview["totals"]["server_errors"] == 1


@pytest.mark.parametrize("path", ["/v1/overview?minutes=60", "/v1/breakdown?minutes=60&by=route", "/v1/stream?minutes=60", "/v1/stream/volume?minutes=60", "/v1/errors", "/v1/usage", "/v1/compute", "/v1/slow-queries", "/v1/metrics", "/v1/detections", "/v1/alerts"])
def test_every_read_route_answers(client, key, path):
    answer = read(client, key, path)
    assert answer.status_code == 200, (path, answer.text)


def test_who_may_call(client, key):
    assert client.get("/v1/overview").status_code == 401
    other = Ed25519PrivateKey.generate()
    assert client.get("/v1/overview", headers={"authorization": f"Bearer {studio_token(other)}"}).status_code == 401
    assert client.get("/v1/overview", headers={"authorization": f"Bearer {studio_token(key[0], 'anon')}"}).status_code == 401
    assert client.post("/ingest/v1/logs", json={"events": []}).status_code == 401
    assert client.post("/ingest/v1/logs", json={"events": []}, headers={"authorization": "Bearer nope"}).status_code == 401


def test_an_alert_can_be_made_and_removed(client, key):
    auth = {"authorization": f"Bearer {studio_token(key[0])}"}
    made = client.post("/v1/alerts", json={"name": "errors", "metric": "error_rate", "threshold": 0.5}, headers=auth)
    assert made.status_code == 200, made.text
    assert [r["name"] for r in read(client, key, "/v1/alerts").json()["rules"]] == ["errors"]
    assert client.delete(f"/v1/alerts/{made.json()['id']}", headers=auth).status_code == 200
    assert read(client, key, "/v1/alerts").json()["rules"] == []
