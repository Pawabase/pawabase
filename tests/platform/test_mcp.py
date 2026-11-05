"""MCP over the management plane, including real changes and the public edge."""

import pytest

from pawabase_server.edge import scopes

EXPECTED_TOOLS = {
    "add_knowledge",
    "decide_agent_run",
    "get_agent_run",
    "list_agent_runs",
    "list_agents",
    "run_agent",
    "search_knowledge",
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
    "get_overview",
    "get_advice",
    "get_api_document",
    "list_routes",
    "list_roles",
    "list_api_keys",
    "get_flow",
    "list_flow_runs",
    "get_flow_run",
    "list_schedules",
    "run_schedule",
    "list_jobs",
    "list_failed_jobs",
    "retry_job",
    "list_buckets",
    "create_bucket",
    "list_objects",
    "create_share_link",
    "list_mail_templates",
    "get_mail_template",
    "send_email",
    "list_mail_log",
    "retry_email",
    "list_webhooks",
    "list_webhook_deliveries",
    "list_inbound_hooks",
    "list_requests",
    "get_request",
    "search_logs",
    "list_errors",
    "list_alarms",
    "list_secrets",
    "set_secret",
    "promote_environment",
    "list_versions",
    "list_snapshots",
    "create_snapshot",
    "list_ai_models",
    "search_by_meaning",
}
#: Read-only tools that need nothing but an environment: each one must answer on a fresh environment.
LOOKUPS = sorted(
    name
    for name in EXPECTED_TOOLS
    if name.startswith(("list_", "get_"))
    and name
    not in {
        "get_resource",
        "get_schema_changes",
        "list_records",
        "get_agent_run",
        "get_flow",
        "get_flow_run",
        "get_mail_template",
        "get_request",
        "list_objects",
    }
)
AI_READ = [
    "resources:read", "database:read", "roles:read", "flowdefs:read", "events:read", "buckets:read",
    "templates:read", "mail:read", "webhooks:read", "aimodels:read", "agents:read", "monitoring:read",
]  # fmt: skip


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
    assert result["capabilities"] == {
        "tools": {"listChanged": False},
        "resources": {"subscribe": False, "listChanged": False},
        "prompts": {"listChanged": False},
    }
    assert "migrate_resource" in result["instructions"]
    assert "confirm" in result["instructions"]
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
    assert "confirm" in delete["inputSchema"]["properties"]
    assert all(tool["title"] and tool["annotations"]["title"] == tool["title"] for tool in tools)
    send = next(tool for tool in tools if tool["name"] == "send_email")
    assert send["annotations"]["openWorldHint"] is True
    assert "confirm" in send["inputSchema"]["properties"]
    assert "confirm" not in records["inputSchema"]["properties"]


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
    await call(
        api, "delete_record", {"name": "articles", "id": first["id"], "confirm": first["id"]}
    )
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
    await call(
        api,
        "manage_definition",
        {"kind": "policies", "action": "delete", "key": "anyone", "confirm": "anyone"},
    )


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


async def test_calls_that_cannot_be_undone_wait_for_the_user_to_confirm(api):
    await call(
        api, "create_resource", {"name": "notes", "fields": [{"name": "body", "type": "text"}]}
    )
    await call(api, "migrate_resource", {"name": "notes"})
    row = await call(api, "create_record", {"name": "notes", "data": {"body": "keep me"}})
    for confirm in (None, "something else"):
        arguments = {"name": "notes", "id": row["id"]}
        if confirm:
            arguments["confirm"] = confirm
        refused = await rpc(api, "tools/call", {"name": "delete_record", "arguments": arguments})
        assert refused["result"]["isError"] is True
        text = refused["result"]["content"][0]["text"]
        assert "Check with the user" in text and repr(row["id"]) in text
    assert (await call(api, "list_records", {"name": "notes"}))["total"] == 1
    write = await rpc(
        api,
        "tools/call",
        {"name": "run_sql", "arguments": {"sql": "DELETE FROM notes", "allow_write": True}},
    )
    assert "'write'" in write["result"]["content"][0]["text"]
    secret = await rpc(
        api, "tools/call", {"name": "set_secret", "arguments": {"name": "MAIL_KEY", "value": "v"}}
    )
    assert secret["result"]["isError"] is True
    await call(api, "set_secret", {"name": "MAIL_KEY", "value": "v", "confirm": "MAIL_KEY"})
    listed = await call(api, "list_secrets")
    assert [item["name"] for item in listed["data"]] == ["MAIL_KEY"]
    assert "'v'" not in str(listed)


@pytest.mark.parametrize("tool", LOOKUPS)
async def test_every_lookup_answers_on_a_fresh_environment(api, tool):
    await call(api, tool)


async def test_storage_flows_and_shipping_tools(api):
    bucket = await call(api, "create_bucket", {"name": "invoices", "accepts": ["application/pdf"]})
    assert bucket["name"] == "invoices"
    assert [b["name"] for b in (await call(api, "list_buckets"))["data"]] == ["invoices"]
    assert (await call(api, "list_objects", {"bucket": "invoices", "prefix": "2026/"}))[
        "files"
    ] == []
    missing = await rpc(
        api,
        "tools/call",
        {"name": "create_share_link", "arguments": {"bucket": "invoices", "key": "2026/a.pdf"}},
    )
    assert missing["result"]["isError"] is True and "404" in missing["result"]["content"][0]["text"]
    snapshot = await call(api, "create_snapshot", {"name": "before", "note": "MCP test"})
    assert snapshot["name"] == "before"
    runs = await call(api, "list_flow_runs", {"status": "failed"})
    assert runs["data"] == []


async def test_a_scoped_key_sees_and_runs_only_what_its_scopes_cover(api):
    headers = {
        **api.studio.headers(),
        **api.context_headers("development", role="service", scopes=AI_READ),
    }
    listed = {
        tool["name"] for tool in (await rpc(api, "tools/list", headers=headers))["result"]["tools"]
    }
    assert {"list_resources", "get_overview", "list_flow_runs", "search_logs"} <= listed
    assert not listed & {
        "create_resource",
        "delete_record",
        "set_secret",
        "list_api_keys",
        "list_users",
    }
    create = await rpc(
        api,
        "tools/call",
        {"name": "create_resource", "arguments": {"name": "x", "fields": []}},
        headers=headers,
    )
    assert create["result"]["isError"] is True
    assert "resources:write" in create["result"]["content"][0]["text"]
    assert (await call(api, "list_resources", headers=headers))["data"] == []
    escape = await rpc(
        api,
        "tools/call",
        {"name": "request_platform", "arguments": {"method": "GET", "path": "/envs/{env}/keys"}},
        headers=headers,
    )
    assert escape["result"]["isError"] is True
    assert "keys:read" in escape["result"]["content"][0]["text"]


async def test_scoped_keys_reach_mcp_only_with_a_management_scope():
    assert scopes.allows(AI_READ, "POST", "/mcp/v1")
    assert scopes.allows(["monitoring:read"], "POST", "/mcp/v1")
    assert not scopes.allows(["data:*", "storage:*"], "POST", "/mcp/v1")
    for preset in ("ai-read", "ai-build"):
        held = next(p for p in scopes.PRESETS if p["id"] == preset)["scopes"]
        assert scopes.allows(held, "POST", "/mcp/v1")
        assert not scopes.allows(held, "GET", "/platform/v1/envs/x/keys")
        assert not scopes.allows(held, "GET", "/platform/v1/envs/x/secrets")
    assert next(p for p in scopes.PRESETS if p["id"] == "ai-read")["scopes"] == AI_READ


async def test_resources_are_the_environments_definitions(api):
    await call(
        api, "create_resource", {"name": "posts", "fields": [{"name": "title", "type": "string"}]}
    )
    listed = (await rpc(api, "resources/list"))["result"]["resources"]
    uris = {item["uri"] for item in listed}
    assert {
        "pawabase://guide",
        "pawabase://development/resources",
        "pawabase://development/flows",
    } <= uris
    templates = (await rpc(api, "resources/templates/list"))["result"]["resourceTemplates"]
    assert "pawabase://{env}/resources/{name}" in {item["uriTemplate"] for item in templates}
    guide = (await rpc(api, "resources/read", {"uri": "pawabase://guide"}))["result"]["contents"][0]
    assert guide["mimeType"] == "text/markdown" and "confirm" in guide["text"]
    one = (await rpc(api, "resources/read", {"uri": "pawabase://development/resources/posts"}))[
        "result"
    ]
    assert '"posts"' in one["contents"][0]["text"]
    for uri in (
        "pawabase://development/secrets",
        "pawabase://development/../production",
        "https://x",
    ):
        refused = await rpc(api, "resources/read", {"uri": uri})
        assert refused["error"]["code"] == -32002, uri
    pinned = {**api.studio.headers(), **api.context_headers("development", role="service")}
    other = await rpc(
        api, "resources/read", {"uri": "pawabase://production/resources"}, headers=pinned
    )
    assert other["error"]["code"] == -32002
    scoped = {
        **api.studio.headers(),
        **api.context_headers("development", role="service", scopes=["monitoring:read"]),
    }
    narrow = {
        item["uri"]
        for item in (await rpc(api, "resources/list", headers=scoped))["result"]["resources"]
    }
    assert (
        "pawabase://development/overview" in narrow
        and "pawabase://development/resources" not in narrow
    )


async def test_prompts_start_common_jobs(api):
    prompts = (await rpc(api, "prompts/list"))["result"]["prompts"]
    names = {prompt["name"] for prompt in prompts}
    assert {"design_data_model", "secure_resource", "build_flow", "investigate_errors"} <= names
    got = (
        await rpc(api, "prompts/get", {"name": "ship_changes", "arguments": {"to": "production"}})
    )["result"]
    text = got["messages"][0]["content"]["text"]
    assert got["messages"][0]["role"] == "user" and "dry_run" in text and "production" in text
    assert (await rpc(api, "prompts/get", {"name": "ship_changes"}))["error"]["code"] == -32602
    assert (await rpc(api, "prompts/get", {"name": "nope"}))["error"]["code"] == -32602


async def test_every_tool_call_lands_in_the_audit_log_without_its_values(api):
    await call(api, "list_resources")
    await rpc(
        api, "tools/call", {"name": "set_secret", "arguments": {"name": "TOKEN", "value": "hush"}}
    )
    log = await api.studio.get("/platform/v1/audit", params={"action": "mcp.tool"})
    entries = {entry["target"]: entry for entry in log["data"]}
    assert entries["list_resources"]["details"]["ok"] is True
    refused = entries["set_secret"]["details"]
    assert refused["ok"] is False and "confirm" in refused["error"]
    assert refused["arguments"] == ["env", "name", "value"] or refused["arguments"] == [
        "name",
        "value",
    ]
    assert "hush" not in str(log)
    own = await api.studio.get("/platform/v1/envs/development/mcp/activity")
    assert {entry["target"] for entry in own["data"]} == {"list_resources", "set_secret"}
    # a pinned key's attempt on another environment is its own environment's history
    pinned = {**api.studio.headers(), **api.context_headers("development", role="service")}
    await rpc(
        api,
        "tools/call",
        {"name": "list_flows", "arguments": {"env": "production"}},
        headers=pinned,
    )
    own = await api.studio.get("/platform/v1/envs/development/mcp/activity")
    aimed = next(entry for entry in own["data"] if entry["target"] == "list_flows")
    assert aimed["details"]["ok"] is False
    assert scopes.allows(["monitoring:read"], "GET", "/platform/v1/envs/x/mcp/activity")
