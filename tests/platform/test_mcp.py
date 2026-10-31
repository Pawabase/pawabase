"""MCP over the management plane, including real changes and the public edge."""

import pytest

EXPECTED_TOOLS = {
    "list_environments",
    "create_environment",
    "update_environment",
    "delete_environment",
    "list_resources",
    "get_resource",
    "create_resource",
    "update_resource",
    "delete_resource",
    "migrate_resource",
    "get_schema_changes",
    "manage_definition",
    "list_records",
    "create_record",
    "update_record",
    "delete_record",
    "import_records",
    "list_tables",
    "describe_table",
    "run_sql",
    "list_flows",
    "run_flow",
    "list_policies",
    "list_users",
    "create_api_key",
    "revoke_api_key",
    "request_platform",
}


async def rpc(api, method, params=None, *, message_id=1, headers=None):
    response = await api.http.post(
        "/mcp/v1",
        json={"jsonrpc": "2.0", "id": message_id, "method": method, "params": params or {}},
        headers=api.studio.headers() if headers is None else headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


async def call(api, tool, arguments=None, **kwargs):
    response = await rpc(api, "tools/call", {"name": tool, "arguments": arguments or {}}, **kwargs)
    assert "error" not in response, response
    result = response["result"]
    assert not result.get("isError"), result
    return result.get("structuredContent")


async def test_initialize_ping_and_negotiation(api):
    initialized = await rpc(
        api,
        "initialize",
        {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "test-client", "version": "1.0"},
        },
    )
    result = initialized["result"]
    assert result["protocolVersion"] == "2025-03-26"
    assert result["serverInfo"]["name"] == "pawabase"
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert "migrate_resource" in result["instructions"]
    assert (await rpc(api, "initialize", {"protocolVersion": "2099-01-01"}))["result"][
        "protocolVersion"
    ] == "2025-06-18"
    assert (await rpc(api, "ping"))["result"] == {}


async def test_tool_catalog_has_schemas_and_safety_annotations(api):
    response = await rpc(api, "tools/list")
    tools = response["result"]["tools"]
    assert {tool["name"] for tool in tools} == EXPECTED_TOOLS
    assert all(tool["inputSchema"]["type"] == "object" for tool in tools)
    records = next(tool for tool in tools if tool["name"] == "list_records")
    assert records["annotations"]["readOnlyHint"] is True
    assert "q" in records["inputSchema"]["properties"]
    delete = next(tool for tool in tools if tool["name"] == "delete_environment")
    assert delete["annotations"]["destructiveHint"] is True


async def test_http_transport_notifications_parse_errors_and_unsupported_streams(api):
    notification = await api.http.post(
        "/mcp/v1",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers=api.studio.headers(),
    )
    assert notification.status_code == 202
    assert not notification.content
    malformed = await api.http.post("/mcp/v1", content=b"{not json", headers=api.studio.headers())
    assert malformed.status_code == 400
    assert malformed.json()["error"]["code"] == -32700
    response_message = await api.http.post(
        "/mcp/v1",
        json={"jsonrpc": "2.0", "id": 99, "result": {}},
        headers=api.studio.headers(),
    )
    assert response_message.status_code == 202
    bad_version = await api.http.post(
        "/mcp/v1",
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers={**api.studio.headers(), "mcp-protocol-version": "2099-01-01"},
    )
    assert bad_version.status_code == 400
    bad_origin = await api.http.post(
        "/mcp/v1",
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers={**api.studio.headers(), "origin": "https://attacker.example"},
    )
    assert bad_origin.status_code == 403
    assert (await rpc(api, "ping", headers={**api.studio.headers(), "origin": "http://api.test"}))[
        "result"
    ] == {}
    assert (await api.http.get("/mcp/v1")).status_code == 405
    assert (await api.http.delete("/mcp/v1")).status_code == 405


@pytest.mark.parametrize(
    ("message", "code"),
    [
        ({"jsonrpc": "1.0", "id": 1, "method": "ping"}, -32600),
        ({"jsonrpc": "2.0", "method": "ping"}, -32600),
        ({"jsonrpc": "2.0", "id": 1, "method": "missing"}, -32601),
        ({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": []}, -32602),
        (
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "missing"}},
            -32602,
        ),
    ],
)
async def test_json_rpc_errors(api, message, code):
    response = await api.http.post("/mcp/v1", json=message, headers=api.studio.headers())
    assert response.json()["error"]["code"] == code


async def test_argument_and_management_failures_are_tool_errors(api):
    missing = await rpc(api, "tools/call", {"name": "create_record", "arguments": {"name": "x"}})
    assert missing["result"]["isError"] is True
    assert "data" in missing["result"]["content"][0]["text"]
    unknown = await rpc(
        api, "tools/call", {"name": "list_records", "arguments": {"name": "x", "unknown": 1}}
    )
    assert unknown["result"]["isError"] is True
    refused = await rpc(api, "tools/call", {"name": "get_resource", "arguments": {"name": "none"}})
    assert refused["result"]["isError"] is True
    assert "404" in refused["result"]["content"][0]["text"]


async def test_manage_resources_records_search_sql_and_definitions(api):
    await call(
        api,
        "create_resource",
        {
            "name": "articles",
            "fields": [
                {"name": "title", "type": "string", "required": True},
                {"name": "body", "type": "text"},
                {"name": "views", "type": "integer", "default": 0},
            ],
            "operations": {
                "list": {
                    "enabled": True,
                    "policy": "public",
                    "search": {"fields": ["title", "body"]},
                }
            },
        },
    )
    migrated = await call(api, "migrate_resource", {"name": "articles"})
    assert migrated["table"] == "articles"
    first = await call(
        api,
        "create_record",
        {"name": "articles", "data": {"title": "Ada Lovelace", "body": "Pioneer"}},
    )
    await call(
        api,
        "import_records",
        {
            "name": "articles",
            "rows": [
                {"title": "Grace Hopper", "body": "Compiler"},
                {"title": "Cooking", "body": "Pasta"},
            ],
        },
    )
    found = await call(api, "list_records", {"name": "articles", "q": "ada"})
    assert [row["title"] for row in found["data"]] == ["Ada Lovelace"]
    assert found["total"] == 1
    updated = await call(
        api, "update_record", {"name": "articles", "id": first["id"], "data": {"views": 10}}
    )
    assert updated["views"] == 10
    filtered = await call(api, "list_records", {"name": "articles", "filters": {"views": "gte.10"}})
    assert [row["id"] for row in filtered["data"]] == [first["id"]]
    sql = await call(api, "run_sql", {"sql": "SELECT title FROM articles ORDER BY title"})
    assert len(sql["rows"]) == 3
    refused = await rpc(
        api, "tools/call", {"name": "run_sql", "arguments": {"sql": "DELETE FROM articles"}}
    )
    assert refused["result"]["isError"] is True
    assert "allow_write" in refused["result"]["content"][0]["text"]
    await call(api, "delete_record", {"name": "articles", "id": first["id"]})
    assert (await call(api, "list_records", {"name": "articles"}))["total"] == 2
    assert (await call(api, "describe_table", {"table": "articles"}))["rows"] == 2

    await call(
        api,
        "manage_definition",
        {
            "kind": "policies",
            "action": "create",
            "definition": {"name": "anyone", "condition": True},
        },
    )
    policies = await call(api, "manage_definition", {"kind": "policies", "action": "list"})
    assert any(item["name"] == "anyone" for item in policies["data"])
    await call(api, "manage_definition", {"kind": "policies", "action": "delete", "key": "anyone"})


async def test_advanced_request_can_manage_secrets_without_revealing_values(api):
    await call(
        api,
        "request_platform",
        {"method": "PUT", "path": "/envs/{env}/secrets/API_TOKEN", "body": {"value": "sensitive"}},
    )
    listed = await call(api, "request_platform", {"method": "GET", "path": "/envs/{env}/secrets"})
    assert listed["data"][0]["name"] == "API_TOKEN"
    assert "sensitive" not in str(listed)
    users = await call(api, "list_users", {"search": "nobody", "limit": 10})
    assert users["data"] == []


async def test_secret_key_context_is_confined_even_for_generic_requests(api):
    headers = {**api.studio.headers(), **api.context_headers("development", role="service")}
    wrong_env = await rpc(
        api,
        "tools/call",
        {"name": "list_resources", "arguments": {"env": "production"}},
        headers=headers,
    )
    assert wrong_env["result"]["isError"] is True
    create = await rpc(
        api,
        "tools/call",
        {"name": "create_environment", "arguments": {"name": "other"}},
        headers=headers,
    )
    assert create["result"]["isError"] is True
    bypass = await rpc(
        api,
        "tools/call",
        {"name": "request_platform", "arguments": {"method": "DELETE", "path": "/envs/production"}},
        headers=headers,
    )
    assert bypass["result"]["isError"] is True
    for path in ("/envs/development/%2e%2e/production", "/envs/development/../production"):
        encoded = await rpc(
            api,
            "tools/call",
            {"name": "request_platform", "arguments": {"method": "DELETE", "path": path}},
            headers=headers,
        )
        assert encoded["result"]["isError"] is True
    traversal = await rpc(
        api,
        "tools/call",
        {"name": "get_resource", "arguments": {"name": "../production"}},
        headers=headers,
    )
    assert traversal["result"]["isError"] is True
    own = await call(
        api,
        "request_platform",
        {"method": "GET", "path": "/envs/{env}/resources"},
        headers=headers,
    )
    assert own["data"] == []


async def test_public_edge_requires_a_real_secret_key(api):
    from sillo.testclient import AsyncTestClient

    from pawabase_server.app import create_public

    public = AsyncTestClient(create_public(api.app), base_url="http://gateway.test")
    try:
        anonymous = await public.post("/mcp/v1", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        assert anonymous.status_code in (401, 403)
        publishable = await api.studio.post(
            "/platform/v1/envs/development/keys", json={"name": "Public", "role": "publishable"}
        )
        denied = await public.post(
            "/mcp/v1",
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers={"apikey": publishable["key"]},
        )
        assert denied.status_code in (401, 403)
        secret = await api.studio.post(
            "/platform/v1/envs/development/keys", json={"name": "MCP", "role": "secret"}
        )
        connected = await public.post(
            "/mcp/v1",
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers={"apikey": secret["key"]},
        )
        assert connected.status_code == 200, connected.text
        assert connected.json()["result"] == {}
        bearer = await public.post(
            "/mcp/v1",
            json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
            headers={"Authorization": f"Bearer {secret['key']}"},
        )
        assert bearer.status_code == 200, bearer.text
        assert bearer.json()["result"] == {}
    finally:
        await public.aclose()
