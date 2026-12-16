"""The tools added on top of tables, flows, the web, Notion and MCP: Exa, running code, making images, searching X, tool
search, and the ways apps' servers take their keys. All of them are pydantic_ai's own; these check how Pawabase wires them."""

# ruff: noqa: F811  (the fixtures come from test_agents)
import base64
import json
from types import SimpleNamespace

import httpx
from pydantic_ai.capabilities import NativeTool, XSearch
from pydantic_ai.native_tools import CodeExecutionTool

from pawabase_server.ai.agents import connections
from pawabase_server.ai.agents.tools import Caller, build
from pawabase_server.db.models import Agent
from tests.platform.test_agents import (  # noqa: F401  (fixtures)
    ENV,
    agent,
    call,
    mcp_server,
    run,
    script,
)


def names(request):
    return sorted(t["function"]["name"] for t in request.get("tools") or [])


async def offer_for(api, name="helper"):
    state = await api.platform.state("development")
    found = await Agent.get(environment_id=state.environment.id, name=name)
    return await build(
        api.platform, state, found, Caller(credential={"is_service": True}), ask=None
    )


def keyed(config, secret="KEY"):
    return SimpleNamespace(name="app", secret=secret, config=config)


STATE = SimpleNamespace(secret_values={"KEY": "s3cret"})


def test_an_apps_key_goes_where_its_server_wants_it():
    assert connections.auth_headers(STATE, keyed({})) == {"authorization": "Bearer s3cret"}
    # Sentry wants its own prefix, Context7 its own header, Atlassian an email with the key.
    assert connections.auth_headers(STATE, keyed({"scheme": "Sentry-Bearer"})) == {
        "authorization": "Sentry-Bearer s3cret"
    }
    assert connections.auth_headers(STATE, keyed({"header": "CONTEXT7_API_KEY"})) == {
        "CONTEXT7_API_KEY": "s3cret"
    }
    basic = connections.auth_headers(STATE, keyed({"auth": "basic", "username": "ada@example.com"}))
    assert basic == {
        "authorization": "Basic " + base64.b64encode(b"ada@example.com:s3cret").decode()
    }
    # DeepWiki and a Shopify store need nothing.
    assert connections.auth_headers(STATE, keyed({}, secret="")) == {}


async def test_connection_sign_in_settings_are_checked(api, script):
    async def make(config):
        return await api.http.post(
            f"{ENV}/connections",
            json={"name": "app", "kind": "mcp", "config": {"url": "https://x.test/mcp", **config}},
            headers=api.studio.headers(),
        )

    assert (await make({"auth": "basic"})).status_code == 422
    assert (await make({"auth": "magic"})).status_code == 422
    assert (await make({"auth": "basic", "username": "ada@example.com"})).status_code == 201


async def test_tool_search_hides_an_apps_tools_until_the_agent_looks(api, script, mcp_server):
    url, called = mcp_server
    await api.studio.post(
        f"{ENV}/connections", json={"name": "tracker", "kind": "mcp", "config": {"url": url}}
    )
    await agent(api, tools=[{"kind": "mcp", "connection": "tracker"}, {"kind": "tool_search"}])
    script.say("Nothing to do.")
    await run(api)
    offered = names(script.requests[0])
    assert "search_tools" in offered
    assert not any(n.startswith("tracker_") for n in offered)

    await api.studio.put(
        f"{ENV}/agents/helper",
        json={
            "name": "helper",
            "model": "chat",
            "tools": [{"kind": "mcp", "connection": "tracker"}],
        },
    )
    script.say("Nothing to do.")
    await run(api)
    assert {"tracker_find_issue", "tracker_close_issue"} <= set(names(script.requests[-1]))


async def test_exa_brings_its_four_tools_with_the_connections_key(api, script):
    await api.studio.put(f"{ENV}/secrets/EXA_KEY", json={"value": "exa-test-key"})
    await api.studio.post(
        f"{ENV}/connections",
        json={
            "name": "exa",
            "kind": "web_search",
            "config": {"provider": "exa"},
            "secret": "EXA_KEY",
        },
    )
    await agent(api, tools=[{"kind": "web_search", "connection": "exa"}])
    script.say("Hi.")
    await run(api)
    assert {"exa_search", "exa_find_similar", "exa_get_contents", "exa_answer"} <= set(
        names(script.requests[0])
    )
    bad = await api.http.post(
        f"{ENV}/connections",
        json={"name": "exa2", "kind": "web_search", "config": {"provider": "exa"}},
        headers=api.studio.headers(),
    )
    assert bad.status_code == 422


async def test_running_code_needs_a_model_that_can(api, script):
    refused = await api.http.post(
        f"{ENV}/agents",
        json={"name": "coder", "model": "chat", "tools": [{"kind": "code"}]},
        headers=api.studio.headers(),
    )
    assert refused.status_code == 422 and "Anthropic or Google" in refused.text

    await api.studio.post(
        f"{ENV}/ai/providers", json={"name": "claude", "kind": "anthropic", "key": "k"}
    )
    await api.studio.post(
        f"{ENV}/ai/models",
        json={"alias": "smart", "provider": "claude", "upstream": "claude-sonnet-5-5"},
    )
    await api.studio.post(
        f"{ENV}/agents", json={"name": "coder", "model": "smart", "tools": [{"kind": "code"}]}
    )
    offer = await offer_for(api, "coder")
    assert any(
        isinstance(c, NativeTool) and isinstance(c.tool, CodeExecutionTool)
        for c in offer.capabilities
    )


async def test_searching_x_needs_an_xai_model_and_counts_as_outside(api, script):
    refused = await api.http.post(
        f"{ENV}/agents",
        json={"name": "news", "model": "chat", "tools": [{"kind": "x_search", "model": "chat"}]},
        headers=api.studio.headers(),
    )
    assert refused.status_code == 422 and "xAI" in refused.text

    catalog = await api.studio.get(f"{ENV}/ai/catalog")
    assert "xai" in {p.get("kind") or p.get("id") for p in catalog["data"]}
    await api.studio.post(f"{ENV}/ai/providers", json={"name": "grok", "kind": "xai", "key": "k"})
    await api.studio.post(
        f"{ENV}/ai/models", json={"alias": "grok", "provider": "grok", "upstream": "grok-4.7"}
    )
    await api.studio.post(
        f"{ENV}/agents",
        json={
            "name": "news",
            "model": "chat",
            "tools": [{"kind": "x_search", "model": "grok", "handles": ["@pawabase"]}],
        },
    )
    offer = await offer_for(api, "news")
    found = [c for c in offer.capabilities if isinstance(c, XSearch)]
    assert found and found[0].allowed_x_handles == ["pawabase"]
    assert offer.reads_outside is True


async def test_an_image_is_made_kept_in_storage_and_linked(api, script):
    await agent(api, tools=[{"kind": "image", "provider": "fake", "model": "gpt-image-1"}])
    script.say([call("generate_image", prompt="A cat on a desk")], "Here it is.")
    done = await run(api)
    assert done["status"] == "done", done
    assert (
        script.images[0]["model"] == "gpt-image-1"
        and script.images[0]["prompt"] == "A cat on a desk"
    )
    returned = script.requests[-1]["messages"][-1]["content"]
    (url,) = json.loads(returned)["images"]
    assert "/storage/v1/files/development/agent-images/" in url, returned
    state = await api.platform.state("development")
    assert "agent-images" in state.buckets
    key = url.split("/agent-images/", 1)[1]
    stored = api.platform.storage.bucket(
        state, "agent-images", credential={"is_service": True, "role": "service"}
    )
    body = b"".join([chunk async for chunk in stored.get(key)])
    assert body == base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    )
    requests = await api.studio.get(f"{ENV}/ai/requests")
    assert any(r["alias"] == "gpt-image-1" and r["ok"] for r in requests["data"])


async def test_images_need_a_provider_that_makes_them(api, script):
    await api.studio.post(
        f"{ENV}/ai/providers", json={"name": "claude", "kind": "anthropic", "key": "k"}
    )
    for tool, why in (
        ({"kind": "image", "provider": "nobody", "model": "gpt-image-1"}, "no provider"),
        ({"kind": "image", "provider": "claude", "model": "x"}, "OpenAI or Google Gemini"),
        ({"kind": "image", "provider": "fake", "model": " "}, "name the image model"),
    ):
        refused = await api.http.post(
            f"{ENV}/agents",
            json={"name": "artist", "model": "chat", "tools": [tool]},
            headers=api.studio.headers(),
        )
        assert refused.status_code == 422 and why in refused.text, refused.text


_ = httpx  # the fake provider answers through httpx's mock transport


async def test_the_tool_catalog_says_which_app_a_connection_is_but_never_its_key(api, script):
    await api.studio.put(f"{ENV}/secrets/GH_KEY", json={"value": "github_pat_secret"})
    await api.studio.post(
        f"{ENV}/connections",
        json={
            "name": "gh",
            "kind": "mcp",
            "config": {"app": "github", "url": "https://api.githubcopilot.com/mcp/"},
            "secret": "GH_KEY",
        },
    )
    catalog = await api.studio.get(f"{ENV}/agent-tools")
    (found,) = [c for c in catalog["connections"] if c["name"] == "gh"]
    assert found["config"] == {"app": "github", "url": "https://api.githubcopilot.com/mcp/"}
    assert found["secret_set"] is True
    assert "github_pat_secret" not in str(catalog)


def test_a_key_that_goes_in_the_address_is_put_there_only_when_connecting():
    connection = SimpleNamespace(name="bd", secret="KEY", config={"url": "https://mcp.brightdata.com/mcp?token={key}", "auth": "url"})
    assert connections.server_address(STATE, connection) == "https://mcp.brightdata.com/mcp?token=s3cret"
    assert connections.auth_headers(STATE, connection) == {}
    plain = SimpleNamespace(name="x", secret="KEY", config={"url": "https://x.test/mcp"})
    assert connections.server_address(STATE, plain) == "https://x.test/mcp"


async def test_a_key_in_the_address_needs_its_place_and_its_secret(api, script):
    async def make(config, secret="KEY"):
        return await api.http.post(f"{ENV}/connections", json={"name": "bd", "kind": "mcp", "secret": secret, "config": config}, headers=api.studio.headers())

    assert (await make({"url": "https://mcp.brightdata.com/mcp", "auth": "url"})).status_code == 422
    assert (await make({"url": "https://mcp.brightdata.com/mcp?token={key}", "auth": "url"}, secret=None)).status_code == 422
    assert (await make({"url": "https://mcp.brightdata.com/mcp?token={key}", "auth": "url"})).status_code == 201
