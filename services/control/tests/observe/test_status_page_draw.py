"""The status page's drawing and the probing behind it."""

from control.observe.status import service as status
from control.observe.status.models import StatusPage

DATA = {
    "env": "main",
    "enabled": True,
    "title": "Acme status",
    "description": "How Acme is doing",
    "contact_url": "",
    "overall": "degraded",
    "components": [
        {
            "name": "API",
            "description": "",
            "source": "gateway",
            "status": "degraded",
            "uptime": 99.5,
            "days": [{"date": "2026-10-10", "uptime": 99.5}],
        }
    ],
    "active": [
        {
            "title": "Slow responses",
            "status": "investigating",
            "impact": "minor",
            "components": [],
            "updates": [
                {"at": "2026-10-10T10:00:00", "status": "investigating", "message": "Looking"}
            ],
        }
    ],
    "recent": [],
}


def test_the_page_names_the_incident_and_the_overall_state():
    page = status.render(DATA)
    assert "Acme status" in page and "Slow responses" in page
    assert "Some systems are degraded" in page


async def test_a_prober_records_each_component_when_the_page_is_enabled(monkeypatch):
    recorded = []

    class Rows:
        def __init__(self, found):
            self.found = found

        async def exists(self):
            return self.found

    async def record(samples):
        recorded.append(samples)
        return len(samples)

    monkeypatch.setattr(status, "record", record)

    async def up():
        return True

    async def down():
        return False

    prober = status.StatusProber({"gateway": up, "auth": up, "realtime": down})
    monkeypatch.setattr(StatusPage, "filter", lambda **kw: Rows(False))
    assert await prober.probe_once() == 0 and recorded == []
    monkeypatch.setattr(StatusPage, "filter", lambda **kw: Rows(True))
    assert await prober.probe_once() == 1
    assert {s["component"]: s["ok"] for s in recorded[0]} == {"gateway": True, "auth": True, "realtime": False}
