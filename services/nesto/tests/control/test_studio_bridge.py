"""The bridge, the API explorer, the realtime console and stored objects, as Studio in the browser uses them (with a project token)."""

import json

from tests.control.conftest import PASSWORD, studio_bearer


async def test_the_bridge_forwards_with_a_service_token_and_no_operator(studio, fake):
    listed = await studio.get("/studio/api/platform/envs/main/jobs?status=failed", headers=studio_bearer())
    assert listed.status_code == 200
    assert fake.calls[-1][0] == "GET" and fake.calls[-1][1] == "/platform/v1/envs/main/jobs"
    assert fake.last_headers.get("x-pawabase-actor") == "ada@example.com"

    created = await studio.post(
        "/studio/api/platform/envs/main/schemas",
        content=json.dumps({"name": "order", "fields": {}}),
        headers={**studio_bearer(), "content-type": "application/json"},
    )
    assert created.status_code == 200
    invalid = await studio.post(
        "/studio/api/platform/envs/main/schemas",
        content="{}",
        headers={**studio_bearer(), "content-type": "application/json"},
    )
    assert invalid.status_code == 422 and invalid.json() == {"detail": "name is required"}

    users = await studio.get("/studio/api/auth/envs/main/users", headers=studio_bearer())
    assert users.status_code == 200
    assert fake.calls[-1][1] == "/admin/v1/envs/main/users"
    # A target the allow-list does not know is refused, not looked up.
    assert (await studio.get("/studio/api/other/x", headers=studio_bearer())).status_code == 403


async def test_the_explorer_uses_an_anonymous_context_and_an_optional_user_token(studio, fake):
    fake.users["main"]["u1"] = {"id": "u1", "email": "buyer@example.com", "password": PASSWORD}
    signed_in = await studio.post(
        "/studio/api/explorer/sign-in",
        content=json.dumps({"env": "main", "email": "buyer@example.com", "password": PASSWORD}),
        headers={**studio_bearer(), "content-type": "application/json"},
    )
    assert signed_in.status_code == 200 and signed_in.json()["access_token"]
    fake.ensure("main")
    fake.defs["main"]["resources"]["orders"] = {"name": "orders", "fields": [{"name": "total", "type": "integer"}]}
    fake.tables["main"]["orders"] = {"name": "orders"}
    response = await studio.post(
        "/studio/api/explorer/request",
        content=json.dumps(
            {
                "env": "main",
                "version": "v2",
                "method": "POST",
                "path": "/orders",
                "query": {"expand": "items"},
                "body": {"total": 42},
                "headers": {"x-idempotency-key": "once", "apikey": "must-not-pass"},
                "access_token": "user-token",
            }
        ),
        headers={**studio_bearer(), "content-type": "application/json"},
    )
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == 201 and result["body"]["total"] == 42
    assert result["body"]["id"]
    assert "set-cookie" not in result["headers"]
    assert fake.calls[-1][0] == "POST" and fake.calls[-1][1] == "/rest/v2/orders"
    assert fake.last_headers.get("authorization") == "Bearer user-token"
    assert fake.last_headers.get("apikey") != "must-not-pass"
    bad = await studio.post(
        "/studio/api/explorer/request",
        json={"env": "Not A Name", "method": "GET", "path": "/x"},
        headers=studio_bearer(),
    )
    assert bad.status_code == 400


async def test_the_explorer_catalog_combines_the_compiled_and_runtime_apis(studio):
    response = await studio.get("/studio/api/explorer/openapi?env=main&version=v1", headers=studio_bearer())
    assert response.status_code == 200
    catalog = response.json()
    assert [item["id"] for item in catalog["documents"]] == ["application", "runtime"]
    runtime = catalog["documents"][1]["document"]
    assert "/auth/v1/user" in runtime["paths"]
    assert "/platform/v1/envs/{env}/events" in runtime["paths"]
    assert "/internal/v1/secrets" not in runtime["paths"]


def test_the_explorer_catalog_infers_concrete_environment_endpoints():
    from nesto.control.studio.bridge import _expand_runtime_paths

    operation = {
        "post": {
            "operationId": "invoke",
            "parameters": [
                {"name": "name", "in": "path", "required": True, "schema": {"type": "string"}}
            ],
        }
    }
    paths = {
        "/flows/v1/{name}": operation,
        "/hooks/v1/{env}/{slug}": operation,
        "/storage/v1/object/{bucket}/{key}": {
            "get": {"operationId": "storage.download"},
            "put": {"operationId": "storage.upload"},
            "parameters": [
                {"name": "bucket", "in": "path", "required": True, "schema": {"type": "string"}},
                {"name": "key", "in": "path", "required": True, "schema": {"type": "string"}},
            ],
        },
    }
    expanded = _expand_runtime_paths(
        paths,
        "main",
        {
            "flows": [
                {
                    "name": "checkout",
                    "definition": {"nodes": [{"data": {"block": "trigger.http", "config": {}}}]},
                }
            ],
            "hooks": [{"slug": "stripe"}],
            "buckets": [{"name": "receipts"}],
        },
    )
    assert "/flows/v1/checkout" in expanded
    assert "/hooks/v1/main/stripe" in expanded
    assert "/storage/v1/object/receipts/{key}" in expanded
    storage = expanded["/storage/v1/object/receipts/{key}"]
    assert {"post", "put", "head"}.issubset(storage)
    assert "application/octet-stream" in storage["put"]["requestBody"]["content"]


async def test_the_explorer_can_forward_a_raw_or_file_body(studio, fake):
    response = await studio.post(
        "/studio/api/explorer/request",
        json={
            "env": "main",
            "method": "PUT",
            "endpoint": "/storage/v1/object/assets/hello.txt",
            "body": "aGVsbG8=",
            "body_present": True,
            "body_encoding": "base64",
            "content_type": "text/plain",
        },
        headers=studio_bearer(),
    )
    assert response.status_code == 200
    assert fake.calls[-1][1] == "/storage/v1/object/assets/hello.txt"
    assert fake.files["main"]["assets"]["hello.txt"] == b"hello"


async def test_realtime_publish_carries_the_environment(studio, fake):
    response = await studio.post(
        "/studio/api/realtime/main/publish",
        content=json.dumps({"channel": "room:1", "payload": {"x": 1}}),
        headers={**studio_bearer(), "content-type": "application/json"},
    )
    assert response.status_code == 200
    assert fake.calls[-1][1] == "/internal/v1/publish"
    listed = await studio.get("/studio/api/realtime/main/channels", headers=studio_bearer())
    assert listed.status_code == 200
    assert fake.calls[-1][1] == "/internal/v1/realtime/main/channels"
    telemetry = await studio.get("/studio/api/telemetry/main/requests", headers=studio_bearer())
    assert telemetry.status_code == 200
    assert "requests" in telemetry.json()


async def test_the_realtime_console_ticket_is_a_short_lived_context_for_one_environment(studio, nesto):
    from nesto.control.studio.console import read_ticket

    ticket = (await studio.get("/studio/envs/staging/realtime/ticket", headers=studio_bearer())).json()["ticket"]
    context = read_ticket(nesto.settings.secret, ticket)
    assert context["env"] == "staging" and context["key_id"] == "studio-console-ticket"


async def test_the_explorer_can_call_any_public_endpoint_and_nothing_else(studio, fake):
    async def call(endpoint, **extra):
        return await studio.post(
            "/studio/api/explorer/request",
            content=json.dumps({"env": "main", "method": "GET", "endpoint": endpoint, **extra}),
            headers={**studio_bearer(), "content-type": "application/json"},
        )

    for allowed in (
        "/flows/v1/ping",
        "/health/v1",
        "/auth/v1/user",
        "/flows/v1/nightly",
        "/realtime/v1/channels/room/history",
        "/v1/status",
        "/rest/v1/todos",
    ):
        fake.defs["main"]["resources"]["todos"] = {"name": "todos", "fields": []}
        fake.tables["main"]["todos"] = {"name": "todos"}
        response = await call(allowed)
        assert response.status_code == 200, allowed
        if allowed not in ("/health/v1", "/v1/status"):
            assert fake.calls[-1][1] == allowed
    # The body carries a size, for the terminal's one-line summary.
    assert "size" in (await call("/health/v1")).json()

    for refused in (
        "/platform/v1/envs",
        "/admin/v1/users",
        "/internal/v1/keys/resolve",
        "/rest/../platform/v1/x",
        "/flows//v1/x",
        "health",
        "/flows/v1/..",
        "/rest/v1/a\\b",
    ):
        assert (await call(refused)).status_code == 400, refused


async def test_a_stored_object_comes_back_as_itself_for_preview_and_download(studio, fake):
    """An operator reading an object they already administer should not need a signed link, and the bytes arrive renderable."""
    fake.files["main"] = {"avatars": {"logo.png": b"\x89PNG\r\n\x1a\n"}}
    response = await studio.get("/studio/api/object/main/avatars/logo.png", headers=studio_bearer())
    assert response.status_code == 200
    assert response.content == b"\x89PNG\r\n\x1a\n"
    assert response.headers["content-type"] == "image/png"
    assert response.headers["content-disposition"] == 'inline; filename="logo.png"'
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in response.headers["content-security-policy"]
    assert fake.calls[-1] == ("GET", "/storage/v1/object/avatars/logo.png", None)

    # The environment has to be one this session may name, and the key has to stay inside the bucket.
    assert (await studio.get("/studio/api/object/Bad/avatars/x.png", headers=studio_bearer())).status_code == 403
    # ... and a key that climbs out of it never gets as far as the handler.
    assert (
        await studio.get("/studio/api/object/main/avatars/%2E%2E/secret", headers=studio_bearer())
    ).status_code == 403

    gone = await studio.get("/studio/api/object/main/avatars/missing.png", headers=studio_bearer())
    assert gone.status_code == 404 and gone.json()["detail"] == "no such object"


async def test_the_explorer_and_the_catalog_refuse_other_projects_environments(studio):
    explored = await studio.post(
        "/studio/api/explorer/request", json={"env": "other-prod", "path": "/orders"}, headers=studio_bearer()
    )
    assert explored.status_code == 403 and "not part of your project" in explored.json()["detail"]
    catalog = await studio.get("/studio/api/explorer/openapi?env=other-prod&version=v1", headers=studio_bearer())
    assert catalog.status_code == 403 and "not part of your project" in catalog.json()["detail"]
    signed = await studio.post(
        "/studio/api/explorer/sign-in",
        json={"env": "other-prod", "email": "a@b.c", "password": "x"},
        headers=studio_bearer(),
    )
    assert signed.status_code == 403 and "not part of your project" in signed.json()["detail"]
    ok = await studio.post(
        "/studio/api/explorer/request", json={"env": "main", "path": "/orders"}, headers=studio_bearer()
    )
    assert ok.status_code == 200


async def test_an_environments_infra_is_managed_by_the_hosting_service(studio):
    infra = await studio.patch(
        "/studio/api/platform/envs/main",
        json={"infra": {"database_url": "postgres://elsewhere"}},
        headers=studio_bearer(),
    )
    assert infra.status_code == 403
    settings = await studio.patch(
        "/studio/api/platform/envs/main",
        json={"auth": {"site_url": "https://a.test"}},
        headers=studio_bearer(),
    )
    assert settings.status_code == 200


async def test_the_project_can_read_its_own_usage(studio, fake):
    answer = await studio.get("/studio/api/project/usage", headers=studio_bearer())
    assert answer.status_code == 200
    assert answer.json()["project"]["id"] == "01JPROJECTMINE0000000001"
