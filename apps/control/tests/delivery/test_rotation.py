"""Rotating secrets and API keys without an outage. (Rotating an API key is idhub's, and tested there.)"""

from datetime import UTC, datetime, timedelta

from control.delivery.secrets.models import Secret

ENV = "/platform/v1/envs/development"


async def test_a_secret_keeps_the_value_it_replaced(api):
    await api.studio.put(
        f"{ENV}/secrets/STRIPE_KEY", json={"value": "sk_one", "rotate_every_days": 30}
    )
    rows = {s["name"]: s for s in (await api.studio.get(f"{ENV}/secrets"))["data"]}
    assert rows["STRIPE_KEY"]["version"] == 1 and rows["STRIPE_KEY"]["has_previous"] is False
    assert rows["STRIPE_KEY"]["rotate_every_days"] == 30 and rows["STRIPE_KEY"]["due"] is False

    await api.studio.put(f"{ENV}/secrets/STRIPE_KEY", json={"value": "sk_two"})
    state = await api.state("development")
    row = next(
        s for s in (await api.studio.get(f"{ENV}/secrets"))["data"] if s["name"] == "STRIPE_KEY"
    )
    assert row["version"] == 2 and row["has_previous"] is True and row["rotate_every_days"] == 30

    back = await api.studio.post(f"{ENV}/secrets/STRIPE_KEY/rollback")
    assert back["version"] == 3
    assert (await api.state("development")).secret_values["STRIPE_KEY"] == "sk_one"
    del state


async def test_rotation_can_generate_a_value_and_shows_it_once(api):
    await api.studio.put(f"{ENV}/secrets/SIGNING", json={"value": "first"})
    made = await api.studio.post(f"{ENV}/secrets/SIGNING/rotate", json={})
    assert len(made["value"]) >= 32 and made["version"] == 2
    again = await api.studio.post(f"{ENV}/secrets/SIGNING/rotate", json={"value": "mine"})
    assert "value" not in again and again["version"] == 3
    assert (await api.state("development")).secret_values["SIGNING"] == "mine"


async def test_the_rotation_reminder_comes_due(api):
    await api.studio.put(f"{ENV}/secrets/OLD", json={"value": "x", "rotate_every_days": 7})
    await Secret.filter(name="OLD").update(rotated_at=datetime.now(UTC) - timedelta(days=9))
    row = next(s for s in (await api.studio.get(f"{ENV}/secrets"))["data"] if s["name"] == "OLD")
    assert row["due"] is True and row["age_days"] >= 9
    await api.studio.patch(f"{ENV}/secrets/OLD", json={"rotate_every_days": 0})
    row = next(s for s in (await api.studio.get(f"{ENV}/secrets"))["data"] if s["name"] == "OLD")
    assert row["due"] is False and row["rotate_every_days"] is None
