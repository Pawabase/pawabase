"""The bridge, the API explorer, the realtime console and stored objects, as Studio in the browser uses them (with a project token)."""

import json

from tests.studio_api.conftest import PASSWORD


async def test_the_bridge_forwards_with_a_service_token_and_no_operator(studio):
    listed = await studio.http.get("/studio/api/platform/envs/main/jobs?status=failed")
    assert listed.status_code == 200
    assert studio.api.calls[-1] == (
        "GET",
        "/platform/v1/envs/main/jobs",
        None,
        {"status": "failed"},
    )
    assert "operator" not in studio.api.last_kwargs

    created = await studio.http.post(
        "/studio/api/platform/envs/main/schemas",
        content=json.dumps({"name": "order", "fields": {}}),
        headers={"content-type": "application/json"},
    )
    assert created.status_code == 200
    invalid = await studio.http.post(
        "/studio/api/platform/envs/main/schemas",
        content="{}",
        headers={"content-type": "application/json"},
    )
    assert invalid.status_code == 422 and invalid.json() == {"detail": "name is required"}

    users = await studio.http.get("/studio/api/auth/envs/main/users")
    assert users.json()["data"][0]["email"] == "u@example.com"
    assert studio.accounts.calls[-1][0] == "GET /admin/v1/envs/main/users"
    # A target the allow-list does not know is refused, not looked up.
    assert (await studio.http.get("/studio/api/other/x")).status_code == 403


async def test_the_explorer_uses_an_anonymous_context_and_an_optional_user_token(studio):
    signed_in = await studio.http.post(
        "/studio/api/explorer/sign-in",
        content=json.dumps({"env": "main", "email": "buyer@example.com", "password": PASSWORD}),
        headers={"content-type": "application/json"},
    )
    assert signed_in.status_code == 200 and signed_in.json()["access_token"]
    assert studio.accounts.last_kwargs["context"].env == "main"
    response = await studio.http.post(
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
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == 201 and result["body"] == {"id": 7, "total": 42}
    assert "set-cookie" not in result["headers"]
    call = studio.api.raw_call
    assert (call["method"], call["path"], call["params"]) == (
        "POST",
        "/rest/v2/orders",
        {"expand": "items"},
    )
    assert (call["context"].env, call["context"].role) == ("main", "anon")
    assert call["headers"]["Authorization"] == "Bearer user-token"
    assert "apikey" not in call["headers"]
    bad = await studio.http.post(
        "/studio/api/explorer/request",
        json={"env": "Not A Name", "method": "GET", "path": "/x"},
    )
    assert bad.status_code == 400


async def test_the_explorer_catalog_combines_the_compiled_and_runtime_apis(studio):
    response = await studio.http.get("/studio/api/explorer/openapi?env=main&version=v1")
    assert response.status_code == 200
    catalog = response.json()
    assert [item["id"] for item in catalog["documents"]] == ["application", "runtime"]
    runtime = catalog["documents"][1]["document"]
    assert "/auth/v1/user" in runtime["paths"]
    assert "/platform/v1/envs/{env}/events" in runtime["paths"]
    assert "/internal/v1/secrets" not in runtime["paths"]


def test_the_explorer_catalog_infers_concrete_environment_endpoints():
    from pawabase_server.studio_api.bridge import _expand_runtime_paths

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


async def test_the_explorer_can_forward_a_raw_or_file_body(studio):
    response = await studio.http.post(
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
    )
    assert response.status_code == 200
    assert studio.api.raw_call["content"] == b"hello"
    assert studio.api.raw_call["json"] is None
    assert studio.api.raw_call["headers"]["Content-Type"] == "text/plain"


async def test_realtime_publish_carries_the_environment(studio):
    response = await studio.http.post(
        "/studio/api/realtime/main/publish",
        content=json.dumps({"channel": "room:1", "payload": {"x": 1}}),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 200
    method, path, body, _ = studio.angula.calls[-1]
    assert (method, path, body["channel"]) == ("POST", "/internal/v1/publish", "room:1")
    context = studio.angula.last_kwargs["context"]
    assert (context.env, context.role) == ("main", "service")
    listed = await studio.http.get("/studio/api/realtime/main/channels")
    assert listed.status_code == 200
    assert studio.angula.calls[-1][1] == "/internal/v1/realtime/main/channels"
    telemetry = await studio.http.get("/studio/api/telemetry/main/requests")
    assert telemetry.status_code == 200
    assert studio.api.calls[-1][1] == "/internal/v1/telemetry/main/requests"


async def test_the_realtime_console_ticket_is_a_short_lived_context_for_one_environment(studio):
    from pawabase_server.core.tokens import verify_context_token

    ticket = (await studio.http.get("/studio/envs/staging/realtime/ticket")).json()["ticket"]
    context = verify_context_token(ticket, studio.settings.internal_secret)
    assert (context.env, context.key_id) == ("staging", "studio-console-ticket")


async def test_the_explorer_can_call_any_public_endpoint_and_nothing_else(studio):
    async def call(endpoint, **extra):
        return await studio.http.post(
            "/studio/api/explorer/request",
            content=json.dumps({"env": "main", "method": "GET", "endpoint": endpoint, **extra}),
            headers={"content-type": "application/json"},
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
        response = await call(allowed)
        assert response.status_code == 200, allowed
        assert studio.api.raw_call["path"] == allowed
        assert studio.api.raw_call["context"].role == "anon"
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


async def test_a_stored_object_comes_back_as_itself_for_preview_and_download(studio):
    """An operator reading an object they already administer should not need a signed link, and the bytes arrive renderable."""
    response = await studio.http.get("/studio/api/object/main/avatars/logo.png")
    assert response.status_code == 200
    assert response.content == b"\x89PNG\r\n\x1a\n"
    assert response.headers["content-type"] == "image/png"
    assert response.headers["content-disposition"] == 'inline; filename="logo.png"'
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in response.headers["content-security-policy"]
    call = studio.api.raw_call
    assert (call["method"], call["path"]) == ("GET", "/storage/v1/object/avatars/logo.png")
    assert (call["context"].env, call["context"].role) == ("main", "service")

    # The environment has to be one this session may name, and the key has to stay inside the bucket.
    assert (await studio.http.get("/studio/api/object/Bad/avatars/x.png")).status_code == 403
    # ... and a key that climbs out of it never gets as far as the handler.
    assert (
        await studio.http.get("/studio/api/object/main/avatars/%2E%2E/secret")
    ).status_code == 403

    async def missing(method, path, **kwargs):
        return {"status": 404, "headers": {}, "body": {"detail": "no such object"}, "content": b""}

    studio.api.request_raw = missing
    gone = await studio.http.get("/studio/api/object/main/avatars/missing.png")
    assert gone.status_code == 404 and gone.json()["detail"] == "no such object"


async def test_the_explorer_and_the_catalog_refuse_other_projects_environments(studio):
    explored = await studio.http.post(
        "/studio/api/explorer/request", json={"env": "other-prod", "path": "/orders"}
    )
    assert explored.status_code == 403 and "not part of your project" in explored.json()["detail"]
    catalog = await studio.http.get("/studio/api/explorer/openapi?env=other-prod&version=v1")
    assert catalog.status_code == 403 and "not part of your project" in catalog.json()["detail"]
    signed = await studio.http.post(
        "/studio/api/explorer/sign-in",
        json={"env": "other-prod", "email": "a@b.c", "password": "x"},
    )
    assert signed.status_code == 403 and "not part of your project" in signed.json()["detail"]
    assert not studio.accounts.calls
    ok = await studio.http.post(
        "/studio/api/explorer/request", json={"env": "main", "path": "/orders"}
    )
    assert ok.status_code == 200


async def test_an_environments_infra_is_managed_by_the_hosting_service(studio):
    infra = await studio.http.patch(
        "/studio/api/platform/envs/main", json={"infra": {"database_url": "postgres://elsewhere"}}
    )
    assert infra.status_code == 403
    assert not any(call[0] == "PATCH" for call in studio.api.calls)
    settings = await studio.http.patch(
        "/studio/api/platform/envs/main", json={"auth": {"site_url": "https://a.test"}}
    )
    assert settings.status_code == 200


async def test_the_project_can_read_its_own_usage(studio):
    assert (await studio.http.get("/studio/api/project/usage")).status_code == 200
    assert studio.api.calls[-1][3] == {"project": "01JPROJECTMINE0000000001"}


async def test_a_zip_download_passes_through_byte_for_byte(studio):
    got = await studio.http.get("/studio/api/platform/envs/main/blueprint.zip")
    assert got.status_code == 200
    assert got.content == b"PK\x03\x04\x14\x00\xff\xfe binary"
    assert got.headers["content-type"].startswith("application/zip")
    assert got.headers["content-disposition"] == 'attachment; filename="main.zip"'
    assert "set-cookie" not in got.headers  # only the download's own headers are passed on
    assert studio.api.raw_call["path"] == "/platform/v1/envs/main/blueprint.zip"
