"""What the rest of the server asks: a summary, and a copy for a backup."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta

from functions.runtime.protocol import Answer
from tests.helpers import on


async def test_only_a_secret_key_sees_any_of_it(api):
    for method, path in (("GET", "/triggers"), ("GET", "/function-events"), ("POST", "/function-events"), ("GET", "/function-jobs")):
        assert (
            await api.http.request(method, f"/functions/v1/manage{path}", headers=api.idhub.headers(), json={"type": "a.b"})
        ).status_code == 401, path


async def test_the_summary_counts_runs_work_and_deliveries(api):
    await api.make()
    since = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    await on(api, kind="schedule", cron="0 9 * * *")
    (trigger,) = await api.service.triggers.all()
    for failed in (False, True):
        await api.service.runs.record("hello", Answer(500 if failed else 200, [], b"", [], failed, 5))
        id_ = await api.service.jobs.queue(
            {"kind": "function", "target": "hello", "started_by": "schedule", "trigger_id": trigger["id"], "body": {}}
        )
        await api.service.jobs.finish(id_, state="failed" if failed else "done", status=None, error=None, ms=1)
    await api.service.jobs.queue({"kind": "function", "target": "hello", "started_by": "queue", "body": {}, "due": time.time() + 900})
    assert (await api.http.get("/internal/v1/summary")).status_code in (401, 403)
    told = (
        await api.http.get("/internal/v1/summary", params={"since": since, "step": "300"}, headers=api.idhub.headers(secret=True))
    ).json()
    assert (told["runs"]["total"], told["runs"]["failed"], told["top"], len(told["failures"])) == (2, 1, [{"name": "hello", "count": 2}], 1)
    assert told["work"] == {"finished": 2, "failed": 1, "waiting": 1} and told["failing_schedules"] == ["hello"]
    assert told["counts"] == {"functions": 1, "webhooks": 0, "incoming": 0, "schedules": 1, "events": 0} and told["deliveries"] == {
        "finished": 0,
        "failed": 0,
    }


async def test_a_copy_puts_back_the_functions_values_schedules_and_webhooks_of_that_moment(api):
    await api.make()
    await on(api, kind="schedule", cron="0 9 * * *")
    await api.manage("PUT", "/function-values/SECRET", json={"value": "sk_first"})
    key = api.idhub.headers(secret=True)
    assert (await api.http.get("/internal/v1/copy")).status_code in (401, 403)
    copy = (await api.http.get("/internal/v1/copy", headers=key)).json()
    assert "sk_first" not in json.dumps(copy)
    await api.manage("DELETE", "/functions/hello")
    await api.make("later")
    await api.manage("PUT", "/function-values/SECRET", json={"value": "two"})
    assert (
        await api.http.put("/internal/v1/copy", headers=key, json={**copy, "vals": [{**row, "new_column": 1} for row in copy["vals"]]})
    ).status_code == 200
    (one,) = (await api.manage("GET", "/functions")).json()["data"]
    assert (one["name"], one["schedules"]) == ("hello", 1) and await api.service.values.all() == {"SECRET": "sk_first"}
