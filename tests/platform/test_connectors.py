"""Database connectors: tokens that work once, keys, where the database is while the tunnel is up, switching a project and back."""

from datetime import timedelta

import pytest
from sillo.exceptions import HTTPException

from pawabase_server.connectors import protocol, service
from pawabase_server.connectors.address import address, ref_of
from pawabase_server.core.clients import ServiceError
from pawabase_server.db.models import (
    DatabaseConnector,
    Environment,
    Project,
    ProjectDatabaseBinding,
)
from pawabase_server.edge.routing import ROUTES

ENV = "/platform/v1/envs/development"


async def project_of(api) -> Project:
    environment = await Environment.get(name="development")
    return await Project.get(id=environment.project_id)


async def online(
    api, connector: DatabaseConnector, port: int = 54321, secret: str = "s3cret/+"
) -> None:
    """What the hub writes while a tunnel is up."""
    connector.status, connector.local_host, connector.local_port = "online", "127.0.0.1", port
    connector.local_secret = api.platform.box.seal(secret)
    await connector.save()


async def test_a_token_works_once_and_the_key_it_gives_is_checked(api):
    project = await project_of(api)
    connector, token = await service.create(project, "office")
    assert (
        token.startswith("pbce_")
        and connector.status == "pending"
        and connector.enroll_hash != token
    )

    enrolled, key = await service.enroll(token, {"os": "linux", "arch": "amd64", "evil": "x" * 500})
    assert key.startswith(f"pbcn_{connector.id}_") and enrolled.status == "offline"
    assert enrolled.info == {"os": "linux", "arch": "amd64"} and enrolled.key_hash != key
    with pytest.raises(service.ConnectorError, match="unknown or already used"):
        await service.enroll(token)

    assert (await service.authenticate(key)).id == connector.id
    for wrong in (key[:-2] + "xx", "pbcn_nope_abc", "pb_sk_x", ""):
        with pytest.raises(service.ConnectorError):
            await service.authenticate(wrong)

    await service.remove(project, enrolled)
    with pytest.raises(service.ConnectorError):
        await service.authenticate(key)


async def test_an_expired_token_and_a_withdrawn_one_are_refused(api):
    project = await project_of(api)
    first, first_token = await service.create(project)
    second, _ = await service.create(project)  # making another withdraws the one still waiting
    with pytest.raises(service.ConnectorError):
        await service.enroll(first_token)
    second.enroll_expires_at = service.now() - timedelta(minutes=1)
    second.enroll_hash = service.digest("pbce_expired")
    await second.save()
    with pytest.raises(service.ConnectorError, match="expired"):
        await service.enroll("pbce_expired")


async def test_the_database_is_reachable_only_while_the_tunnel_is_up(api):
    project = await project_of(api)
    connector, token = await service.create(project)
    await service.enroll(token)
    found, why = await address(api.platform.box, connector.id)
    assert found is None and "offline" in why

    await online(api, await DatabaseConnector.get(id=connector.id))
    found, why = await address(api.platform.box, connector.id)
    assert why is None and found == "postgres://pawabase:s3cret%2F%2B@127.0.0.1:54321/pawabase"

    await service.remove(project, await DatabaseConnector.get(id=connector.id))
    assert (await address(api.platform.box, connector.id)) == (
        None,
        "the project's database connector was removed",
    )


async def test_using_a_connector_and_removing_it_restores_the_previous_database(api):
    project = await project_of(api)
    before = await ProjectDatabaseBinding.get_or_none(project_id=project.id)
    previous = before.connection_ref if before else None
    connector, token = await service.create(project)
    await service.enroll(token)
    connector = await DatabaseConnector.get(id=connector.id)

    async def fine(_address):
        return None

    async def broken(_address):
        return "OperationalError: no"

    with pytest.raises(service.ConnectorError, match="not connected"):
        await service.use(api.platform.box, project, connector, fine)
    await online(api, connector)
    with pytest.raises(service.ConnectorError, match="cannot be used"):
        await service.use(api.platform.box, project, connector, broken)

    assert (await service.use(api.platform.box, project, connector, fine))["in_use"] is True
    binding = await ProjectDatabaseBinding.get(project_id=project.id)
    assert binding.connection_ref == ref_of(connector.id) and binding.mode == "connector"
    assert await service.in_use(project) == connector.id

    # offline: the environments say why, instead of reaching a stale port
    connector.status, connector.local_port = "offline", None
    await connector.save()
    state = await api.platform.state("development")
    with pytest.raises(HTTPException) as refused:
        state.database_url()
    assert refused.value.status_code == 503 and "connector is offline" in refused.value.detail

    result = await service.remove(project, await DatabaseConnector.get(id=connector.id))
    after = await ProjectDatabaseBinding.get_or_none(project_id=project.id)
    if previous:
        assert result["database"] == "previous" and after.connection_ref == previous
    else:
        assert result["database"] == "default" and after is None


async def test_the_routes_make_show_and_refuse_to_use_an_unconnected_connector(api):
    made = await api.studio.post(f"{ENV}/database/connector", json={"name": "office-db"})
    token = made["token"]
    assert made["connector"]["status"] == "pending" and made["connector"]["name"] == "office-db"
    assert (
        f"--token {token}" in made["install"]["unix"]
        and "sudo pawabase-connector service install" in made["install"]["unix"]
    )
    assert (
        "install.ps1" in made["install"]["windows"]
        and "PAWABASE_CONNECTOR_TOKEN" in made["install"]["docker"]
    )
    assert (
        "DATABASE_URL" not in made["install"]["unix"]
    )  # the address is asked for where the connector runs

    enrolled = await api.http.post(
        "/connect/v1/enroll", json={"token": token, "os": "windows", "arch": "arm64"}
    )
    assert enrolled.status_code == 200 and enrolled.json()["key"].startswith("pbcn_")
    again = await api.http.post("/connect/v1/enroll", json={"token": token})
    assert again.status_code == 401

    shown = await api.studio.get(f"{ENV}/database/connector")
    assert shown["connector"]["status"] == "offline" and shown["connector"]["host"] == {
        "os": "windows",
        "arch": "arm64",
    }
    assert shown["using_connector"] is False
    with pytest.raises(ServiceError) as refused:
        await api.studio.post(f"{ENV}/database/connector/use")
    assert refused.value.status == 409

    removed = await api.studio.delete(f"{ENV}/database/connector")
    assert removed["connector"] is None
    with pytest.raises(ServiceError) as gone:
        await api.studio.delete(f"{ENV}/database/connector")
    assert gone.value.status == 404


def test_frames_and_the_public_route():
    assert protocol.unframe(protocol.frame(protocol.DATA, 7, b"abc")) == (protocol.DATA, 7, b"abc")
    assert protocol.unframe(protocol.frame(protocol.OPEN, 2**32 - 1)) == (
        protocol.OPEN,
        2**32 - 1,
        b"",
    )
    for bad in (b"\x02\x00", b"\x09\x00\x00\x00\x01"):
        with pytest.raises(protocol.FrameError):
            protocol.unframe(bad)
    route = next(r for r in ROUTES if "/connect/v1/tunnel".startswith(r.prefix))
    assert route.prefix == "/connect/v1/" and route.key == "none"
