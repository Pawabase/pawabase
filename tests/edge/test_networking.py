"""The gateway answering for verified custom domains."""

from pawabase_server.edge.networking import DomainSync


async def test_verified_domains_pick_the_environment(gateway):
    async def source():
        return {"api.acme.com": "other"}

    sync = DomainSync(gateway.edge, source=source)
    assert await sync.refresh() == 1
    # The key belongs to "main", the hostname to "other": refused rather than served.
    refused = await gateway.http.get(
        "/rest/v1/notes", headers={"apikey": "pk_anon", "host": "api.acme.com"}
    )
    assert refused.status_code == 403 and refused.json()["error"] == "host_environment_mismatch"
    ok = await gateway.http.get(
        "/rest/v1/notes", headers={"apikey": "pk_anon", "host": "elsewhere.test"}
    )
    assert ok.status_code == 200


async def test_a_failed_refresh_keeps_what_it_had(gateway):
    gateway.edge.domains = {"keep.example.com": "main"}

    async def source():
        raise RuntimeError("database down")

    assert await DomainSync(gateway.edge, source=source).refresh() == 1
    assert gateway.edge.domains == {"keep.example.com": "main"}
