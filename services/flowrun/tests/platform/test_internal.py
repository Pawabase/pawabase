"""What the other services ask flowrun: hook secrets and job numbers."""

from gatekit.testing import SECRET

ENV = "/flows/v1/manage"


async def test_hook_secrets_and_job_metrics(api):
    made = await api.studio.post(
        f"{ENV}/webhooks",
        json={"name": "crm", "url": "https://example.test/hook", "events": ["notes.created"]},
    )
    headers = {"apikey": SECRET, }
    secrets = (await api.http.get("/internal/v1/hook-secrets", headers=headers)).json()
    assert secrets["webhooks"]["crm"] == made["secret"]
    report = (await api.http.get("/internal/v1/metrics/jobs", headers=headers, params={"minutes": 60})).json()
    assert "by_status" in report["jobs"]
    assert "alive" in report["workers"]
