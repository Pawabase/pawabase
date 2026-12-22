"""Each kind of log is kept for the days its project's plan allows, and for the platform's setting where the plan says nothing."""

from datetime import UTC, datetime, timedelta

from control.observe.activity import retention
from control.observe.activity.models import ActivityEvent
from control.observe.requests.models import RequestLog
from control.settings import Settings
from tests.observe.conftest import plan


def ago(days: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)


async def a_request(days: int) -> str:
    row = await RequestLog.create(
        request_id=f"retention-{days}-{datetime.now(UTC).timestamp()}",
        service="api",
        method="GET",
        path="/x",
        status=200,
        started_at=ago(days).isoformat(),
    )
    return row.id


async def test_a_plan_decides_how_long_sign_ins_are_kept(api):
    await plan(api, request_retention_days=7)
    old, fresh = await a_request(30), await a_request(2)
    api.control.settings.request_retention_days = 0
    removed = await retention.sweep(api.control)

    assert removed == {"request_retention_days": 1}
    assert not await RequestLog.filter(id=old).exists()
    assert await RequestLog.filter(id=fresh).exists()


async def test_the_plan_wins_over_the_platform_setting(api):
    await plan(api, request_retention_days=90)
    scoped = await a_request(30)  # within its plan's 90 days

    api.control.settings.request_retention_days = 10
    await retention.sweep(api.control)

    assert await RequestLog.filter(id=scoped).exists()


async def test_the_platform_setting_covers_what_no_plan_does(api):
    old = await a_request(30)
    api.control.settings.request_retention_days = 10
    await retention.sweep(api.control)
    assert not await RequestLog.filter(id=old).exists()


async def test_kinds_written_as_text_are_swept_too(api):
    await plan(api, activity_retention_days=3)
    for name, days in (("old", 10), ("new", 1)):
        await ActivityEvent.create(
            event_id=name,
            name="x.created",
            source="test",
            occurred_at=ago(days),
        )

    await retention.sweep(api.control)

    assert [row.event_id async for row in ActivityEvent.all()] == ["new"]


def test_every_kind_is_a_limit_and_a_setting():
    for kind in retention.KINDS:
        assert kind.name.endswith("_days")
        assert kind.name in Settings.model_fields or hasattr(Settings(), kind.name)
