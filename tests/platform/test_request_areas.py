"""Request logs and log search can be narrowed to one part of Pawabase: auth, data, storage and the rest."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from pawabase_server.core.clients import ServiceError
from pawabase_server.db.models import RequestLog
from pawabase_server.observability import areas

ENV = "/platform/v1/envs/development"
PATHS = {
    "/auth/v1/token": "auth",
    "/admin/v1/users": "auth",
    "/rest/v1/books": "data",
    "/storage/v1/object/covers/a.png": "storage",
    "/flows/v1/place_order": "flows",
    "/platform/v1/envs": "management",
}


async def seed() -> None:
    now = datetime.now(UTC).isoformat()
    for number, path in enumerate(PATHS):
        await RequestLog.create(
            request_id=f"r{number}",
            service="pawabase",
            env="development",
            method="GET",
            path=path,
            route=path,
            status=200,
            duration_ms=5,
            started_at=now,
        )


def test_every_path_has_the_area_the_edge_would_give_it():
    for path, area in PATHS.items():
        assert areas.area_of(path) == area, path
    assert areas.area_of("/auth/v1") == "auth"  # the prefix itself, without its slash
    assert areas.area_of("/somewhere/else") == "other"
    assert {"auth", "data", "storage", "flows", "realtime", "management"} <= set(areas.names())


async def test_request_logs_filter_by_area_and_say_each_ones(api):
    await seed()
    auth = (await api.studio.get(f"{ENV}/requests", params={"area": "auth"}))["data"]
    assert sorted(row["path"] for row in auth) == ["/admin/v1/users", "/auth/v1/token"]
    assert {row["area"] for row in auth} == {"auth"}
    # ``service=`` is the same filter, by the word people use.
    storage = (await api.studio.get(f"{ENV}/requests", params={"service": "storage"}))["data"]
    assert [row["path"] for row in storage] == ["/storage/v1/object/covers/a.png"]
    everything = (await api.studio.get(f"{ENV}/requests"))["data"]
    assert {row["area"] for row in everything} == set(PATHS.values())


async def test_an_unknown_area_is_refused_with_the_known_ones(api):
    with pytest.raises(ServiceError) as refused:
        await api.studio.get(f"{ENV}/requests", params={"area": "billing"})
    assert refused.value.status == 400 and "storage" in str(refused.value.body)


async def test_log_search_takes_service_and_area(api):
    await seed()
    found = await api.studio.get(f"{ENV}/logs", params={"q": "service:data"})
    assert [row["path"] for row in found["data"]] == ["/rest/v1/books"]
    assert found["query"]["filters"] == {"area": "data"}
    same = await api.studio.get(f"{ENV}/logs", params={"q": "area:data"})
    assert [row["path"] for row in same["data"]] == ["/rest/v1/books"]
    nothing = await api.studio.get(f"{ENV}/logs", params={"q": "service:billing"})
    assert nothing["data"] == []
