"""The status page's drawing and the probing behind it."""

from control.observe.status import service as status

DATA = {
    "enabled": True,
    "title": "Acme status",
    "description": "How Acme is doing",
    "contact_url": "",
    "overall": "degraded",
    "components": [
        {
            "name": "Data API",
            "description": "",
            "source": "data",
            "status": "degraded",
            "uptime": 99.5,
            "days": [{"date": "2026-10-10", "uptime": 99.5}],
        }
    ],
}


def test_the_page_names_the_part_and_the_overall_state():
    page = status.render(DATA)
    assert "Acme status" in page and "Data API" in page
    assert "Some systems are degraded" in page


async def test_a_part_that_does_not_answer_its_health_check_is_down():
    class Silent:
        async def call(self, service, method, path, **kwargs):
            raise ConnectionError(service)

    class Answering:
        async def call(self, service, method, path, **kwargs):
            assert (method, path) == ("GET", "/healthz")

            class Reply:
                status_code = 200

            return Reply()

    assert await status.probe(Silent(), "data") is False
    assert await status.probe(Answering(), "storage") is True
    assert await status.probe(Silent(), "manual") is True  # nothing is watched, so nothing can be down


def test_the_page_draws_every_part_with_ninety_days_and_shows_no_traffic_numbers():
    part = {**DATA["components"][0], "days": [{"date": "2026-10-10", "uptime": 100.0}] * 90}
    page = status.render({**DATA, "components": [part], "overall": "operational"})
    assert page.count("<i class=") >= 90 and "All systems operational" in page
    assert "requests" not in page and " ms" not in page and "errors" not in page
