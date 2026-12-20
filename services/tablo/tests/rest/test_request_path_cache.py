"""What a request used to look up every time is looked up once and trusted for a moment, and a change still shows at once."""

import time

from tablo.definitions.models import DefinitionVersion


async def test_a_loaded_state_is_not_asked_for_again_within_its_interval(api, monkeypatch):
    states = api.platform.states
    state = await states.get()
    api.platform.settings.state_ttl = 30.0
    asked = []
    original = DefinitionVersion.filter

    def spy(*args, **kwargs):
        asked.append(kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr(DefinitionVersion, "filter", spy)
    states._checked = time.monotonic()  # a check a moment ago
    assert await states.get() is state
    assert asked == []  # served from memory


async def test_a_change_made_here_is_seen_by_the_next_request(api):
    api.platform.settings.state_ttl = 30.0
    states = api.platform.states
    state = await states.get()
    states._checked = time.monotonic()
    await states.bump()
    reloaded = await states.get()
    assert reloaded is not state and reloaded.version == state.version + 1


async def test_a_ttl_of_zero_asks_every_time(api, monkeypatch):
    api.platform.settings.state_ttl = 0
    states = api.platform.states
    await states.get()
    asked = []
    original = DefinitionVersion.filter
    monkeypatch.setattr(
        DefinitionVersion, "filter", lambda *a, **k: (asked.append(k), original(*a, **k))[1]
    )
    await states.get()
    assert asked
