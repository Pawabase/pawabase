"""Each kind of log is kept for the days its project's plan allows, and for the platform's setting where the plan says nothing."""

from datetime import UTC, datetime, timedelta

from nesto.observe.activity import retention
from nesto.observe.activity.models import ActivityEvent
from nesto.observe.requests.models import RequestLog
from nesto.settings import Settings
from tests.observe.conftest import plan


def ago(days: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)


async def a_request(env: str, days: int) -> str:
    row = await RequestLog.create(
        request_id=f"{env}-{days}-{datetime.now(UTC).timestamp()}",
        service="api",
        env=env,
        method="GET",
        path="/x",
        status=200,
        started_at=ago(days).isoformat(),
    )
    return row.id


async def test_a_plan_decides_how_long_sign_ins_are_kept(api):
    await plan(api, request_retention_days=7)
    old, fresh = await a_request("development", 30), await a_request("development", 2)
    elsewhere = await a_request("an-environment-with-no-project", 30)

    api.nesto.settings.request_retention_days = 0
    removed = await retention.sweep(api.nesto)

    assert removed == {"request_retention_days": 1}
    assert not await RequestLog.filter(id=old).exists()
    assert await RequestLog.filter(id=fresh).exists()
    assert await RequestLog.filter(id=elsewhere).exists()  # no plan, no setting: kept


async def test_the_platform_setting_covers_what_no_plan_does(api):
    await plan(api, request_retention_days=90)
    scoped = await a_request("development", 30)  # within its plan's 90 days
    elsewhere = await a_request("an-environment-with-no-project", 30)

    api.nesto.settings.request_retention_days = 10
    await retention.sweep(api.nesto)

    assert await RequestLog.filter(id=scoped).exists()
    assert not await RequestLog.filter(id=elsewhere).exists()


async def test_kinds_written_as_text_are_swept_too(api):
    await plan(api, activity_retention_days=3)
    for name, days in (("old", 10), ("new", 1)):
        await ActivityEvent.create(
            event_id=name,
            env="development",
            name="x.created",
            source="test",
            occurred_at=ago(days),
        )

    await retention.sweep(api.nesto)

    assert [row.event_id async for row in ActivityEvent.filter(env="development")] == ["new"]


def test_every_kind_is_a_limit_and_a_setting():
    for kind in retention.KINDS:
        assert kind.name.endswith("_days")
        assert kind.name in Settings.model_fields or hasattr(Settings(), kind.name)
