"""The single-process edge (create_public) passes the caller's project hint to the key lookup.

The SDKs always send ``x-project-id``; the in-process lookup once took only (raw, env), so every SDK request failed with 503
``key_service_unavailable`` on this deployment shape.
"""

from sillo.testclient import AsyncTestClient

from pawabase_server.app import create_public


async def test_a_project_hint_reaches_the_key_lookup(api):
    public = AsyncTestClient(create_public(api.app), base_url="http://gateway.test")
    try:
        key = await api.studio.post("/platform/v1/envs/development/keys", json={"name": "Web", "role": "publishable"})
        plain = await public.get("/auth/v1/settings", headers={"apikey": key["key"]})
        assert plain.status_code == 200, plain.text
        wrong = await public.get("/auth/v1/settings", headers={"apikey": key["key"], "x-project-id": "01NOTTHISPROJECT0000000000"})
        assert wrong.status_code == 401, wrong.text  # judged by the lookup, not a crash in it
        project = (await api.studio.get("/platform/v1/envs/development")).get("project_id")
        if project:
            right = await public.get("/auth/v1/settings", headers={"apikey": key["key"], "x-project-id": project})
            assert right.status_code == 200, right.text
    finally:
        await public.aclose()
