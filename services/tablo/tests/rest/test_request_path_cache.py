"""What a request used to look up every time is looked up once and trusted for a moment, and a change still shows at once."""

import time

from tablo.definitions.models import EnvironmentVersion


async def test_a_loaded_environment_is_not_asked_for_again_within_its_interval(api, monkeypatch):
    envs = api.platform.envs
    state = await envs.get("development")
    api.platform.settings.env_state_ttl = 30.0
    asked = []
    original = EnvironmentVersion.filter

    def spy(*args, **kwargs):
        asked.append(kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr(EnvironmentVersion, "filter", spy)
    envs._checked["development"] = time.monotonic()  # a check a moment ago
    assert await envs.get("development") is state
    assert asked == []  # served from memory


async def test_a_change_made_here_is_seen_by_the_next_request(api):
    api.platform.settings.env_state_ttl = 30.0
    envs = api.platform.envs
    state = await envs.get("development")
    envs._checked["development"] = time.monotonic()
    await envs.bump("development")
    reloaded = await envs.get("development")
    assert reloaded is not state and reloaded.version == state.version + 1


async def test_a_ttl_of_zero_asks_every_time(api, monkeypatch):
    api.platform.settings.env_state_ttl = 0
    envs = api.platform.envs
    await envs.get("development")
    asked = []
    original = EnvironmentVersion.filter
    monkeypatch.setattr(
        EnvironmentVersion, "filter", lambda *a, **k: (asked.append(k), original(*a, **k))[1]
    )
    await envs.get("development")
    assert asked
