"""The public status page: its settings, the samples behind each part, and what is shown."""

from control.observe.status import service as status

ENV = "/platform/v1/envs/development"


async def test_a_page_exists_from_the_start_and_hides_when_turned_off(api):
    settings = (await api.studio.get(f"{ENV}/status-page"))["settings"]
    assert settings["enabled"] is True and [c["source"] for c in settings["components"]] == ["data", "auth", "storage", "realtime", "flows", "workers"]
    assert (await status.build())["overall"] == "operational"  # nothing was set up, and the page is already there

    await api.studio.put(f"{ENV}/status-page", json={**settings, "enabled": False})
    assert await status.build() is None  # turned off, it does not exist
    await api.studio.put(f"{ENV}/status-page", json={**settings, "enabled": True, "title": "Acme"})
    assert (await status.build())["title"] == "Acme"


async def test_samples_decide_a_components_state_and_uptime(api):
    settings = (await api.studio.get(f"{ENV}/status-page"))["settings"]
    await api.studio.put(f"{ENV}/status-page", json={**settings, "enabled": True})
    for ok in (True, True, True):
        await status.record([{"component": "auth", "ok": ok}, {"component": "bogus", "ok": ok}]
        )
    page = await status.build()
    auth = next(c for c in page["components"] if c["source"] == "auth")
    assert auth["status"] == "operational" and auth["uptime"] == 100.0 and len(auth["days"]) == 90

    await status.record([{"component": "auth", "ok": False}])
    for _ in range(2):
        await status.record([{"component": "auth", "ok": False}])
    page = await status.build()
    auth = next(c for c in page["components"] if c["source"] == "auth")
    assert auth["status"] == "outage" and page["overall"] == "outage"


def test_an_older_pages_parts_become_the_ones_watched_today():
    older = [
        {"name": "API", "source": "gateway"},
        {"name": "Sign-in", "source": "auth"},
        {"name": "Realtime", "source": "realtime"},
        {"name": "Background jobs", "source": "workers"},
    ]
    assert status.normalise(older) == status.DEFAULT_COMPONENTS
    mixed = [{"name": "Mine", "source": "api"}, {"name": "By hand", "source": "manual"}, {"name": "Mail", "source": "mail"}]
    assert status.normalise(mixed) == [{"name": "Mine", "source": "data"}]
    assert status.normalise([]) == status.DEFAULT_COMPONENTS


async def test_a_part_left_out_of_the_instance_is_not_shown_as_down(api):
    api.settings.off = "logs, flowrun"
    try:
        page = (await api.http.get("/status.json")).json()
        names = {part["name"] for part in page["components"]}
        shown = await api.studio.get(f"{ENV}/status-page")
        assert "flows" not in shown["sources"] and "flows" not in {part["source"] for part in shown["settings"]["components"]}
        assert "Data API" in names and not names & {"Flows", "Jobs and schedules"}
    finally:
        api.settings.off = ""
