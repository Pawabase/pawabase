"""Where requests come from: the country recorded on each request, and the per-country report Studio's map reads."""

from datetime import UTC, datetime
from types import SimpleNamespace

from gatekit.clientip import KeepPeer, TrustedProxies

from control.observe.requests.geo import CountryLocator
from tests.observe.conftest import remember

ENV = "/platform/v1/envs/development"


class FakeDatabase:
    """Stands in for a ``.mmdb`` reader: MaxMind/DB-IP shaped records, and one IPinfo-shaped."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def get(self, address: str):
        self.asked.append(address)
        return {
            "102.89.0.1": {"country": {"iso_code": "NG"}},
            "8.8.8.8": {"country": {"iso_code": "US"}},
            "41.0.0.1": {"country_code": "za"},
            "1.1.1.1": {"registered_country": {"iso_code": "AU"}},
        }.get(address)


def scope(peer: str) -> dict:
    return {"client": (peer, 5000)}


def test_a_database_places_public_addresses_and_never_private_ones():
    database = FakeDatabase()
    locator = CountryLocator(reader=database)
    assert locator.enabled
    assert locator.country({}, "102.89.0.1") == "NG"
    assert (
        locator.country({}, "41.0.0.1") == "ZA"
    )  # IPinfo Lite's shape, lower case
    assert (
        locator.country({}, "1.1.1.1") == "AU"
    )  # only the registered country is known
    assert locator.country({}, "9.9.9.9") is None  # the database does not know it
    for private in ("127.0.0.1", "10.1.2.3", "192.168.65.1", "::1", "not an address"):
        assert locator.lookup(private) is None
    assert "127.0.0.1" not in database.asked and "192.168.65.1" not in database.asked
    # A second lookup of the same address is answered from memory.
    asked = len(database.asked)
    assert locator.lookup("8.8.8.8") == "US" and locator.lookup("8.8.8.8") == "US"
    assert len(database.asked) == asked + 1


def test_a_country_header_is_believed_only_from_a_trusted_proxy():
    locator = CountryLocator(header="CF-IPCountry", trusted=TrustedProxies("private"))
    headers = {"cf-ipcountry": "gh"}
    assert locator.country(headers, "102.89.0.1", peer="10.0.0.5") == "GH"
    # Straight from the internet, the header is whatever the client wrote: ignored.
    assert locator.country(headers, "102.89.0.1", peer="102.89.0.1") is None
    # The values CDNs use for "unknown" and for Tor are not countries.
    for value in ("XX", "T1", "", "Nigeria", "1A"):
        assert locator.country({"cf-ipcountry": value}, None, peer="10.0.0.5") is None


def test_the_header_wins_and_the_database_covers_the_rest():
    locator = CountryLocator(header="cf-ipcountry", reader=FakeDatabase())
    assert locator.country({"cf-ipcountry": "KE"}, "8.8.8.8", peer="10.0.0.5") == "KE"
    assert locator.country({}, "8.8.8.8", peer="10.0.0.5") == "US"


def test_the_client_address_comes_through_trusted_proxies():
    locator = CountryLocator()
    trusted = TrustedProxies("private")
    assert not locator.enabled
    forwarded = {"x-forwarded-for": "102.89.0.1, 10.0.0.9"}
    assert trusted.client_ip(scope("10.0.0.5"), forwarded) == "102.89.0.1"
    assert (
        trusted.client_ip(scope("8.8.4.4"), forwarded) == "8.8.4.4"
    )  # an untrusted peer cannot claim another address
    empty = trusted.client_ip({}, {})
    assert empty is None or empty == "unknown"


def test_settings_without_a_source_locate_nothing_and_a_bad_database_path_does_not_stop_the_server():
    nothing = CountryLocator.from_settings(
        SimpleNamespace(trusted_proxies="private", country_header="", geoip_database="")
    )
    assert not nothing.enabled
    broken = CountryLocator.from_settings(
        SimpleNamespace(
            trusted_proxies="private", country_header="", geoip_database="/no/such/file.mmdb"
        )
    )
    assert broken.reader is None


def rec(request_id, path, status, country, ip="102.89.0.1"):
    return {
        "request_id": request_id,
        "service": "tablo",
        "env": "development",
        "method": "GET",
        "path": path,
        "route": path,
        "status": status,
        "duration_ms": 8.0,
        "started_at": datetime.now(UTC).isoformat(),
        "ip": ip,
        "country": country,
        "notes": {},
    }


async def test_requests_are_counted_per_country(api):
    api.control.observe.locator = CountryLocator(header="cf-ipcountry", trusted=TrustedProxies("*"))
    api.control.observe.requests.locator = api.control.observe.locator
    await remember(
        api,
        [
            rec("n1", "/rest/v1/notes", 200, "NG"),
            rec("n2", "/rest/v1/notes", 200, "NG"),
            rec("n3", "/rest/v1/nothing-here", 404, "NG"),
            rec("u1", "/rest/v1/notes", 200, "US"),
            rec("x1", "/rest/v1/notes", 200, None),
            rec("m1", "/platform/v1/envs/development/overview", 200, None, ip=None),
        ],
    )

    report = await api.studio.get(f"{ENV}/observability/countries", params={"minutes": 60})
    assert report["located"] is True
    by_country = {row["country"]: row for row in report["countries"]}
    assert [row["country"] for row in report["countries"]] == ["NG", "US"]
    assert (
        by_country["NG"]["requests"] == 3
        and by_country["NG"]["client_errors"] == 1
        and by_country["NG"]["errors"] == 0
    )
    assert by_country["US"]["requests"] == 1 and by_country["US"]["avg_ms"] > 0
    assert report["located_requests"] == 4 and report["unlocated"] >= 1
    assert report["total"] == report["located_requests"] + report["unlocated"]

    # The request list records the real caller and its country, and filters by it.
    nigeria = (await api.studio.get(f"{ENV}/requests", params={"country": "ng"}))["data"]
    assert len(nigeria) == 3 and {row["country"] for row in nigeria} == {"NG"}
    assert {row["ip"] for row in nigeria} == {"102.89.0.1"}


async def test_without_a_source_nothing_is_located(api):
    api.control.observe.locator = CountryLocator()
    api.control.observe.requests.locator = api.control.observe.locator
    await remember(api, [rec("z1", "/rest/v1/anything", 404, None)])
    report = await api.studio.get(f"{ENV}/observability/countries")
    assert report["located"] is False and report["countries"] == [] and report["unlocated"] >= 1


async def test_behind_a_cdn_the_header_is_read_after_uvicorn_rewrites_the_client():
    """Production: Cloudflare → Caddy → nginx → uvicorn. uvicorn's proxy-header handling replaces ``client`` with the first forwarded
    hop, a Cloudflare edge address (public, never trusted); the header must still be believed because nginx handed the request over."""
    import httpx
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    locator = CountryLocator(header="cf-ipcountry", trusted=TrustedProxies("private"))
    seen = {}

    async def app(scope, receive, send):
        headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
        seen["client"] = scope["client"][0]
        peer = (scope.get("pawabase.peer") or scope.get("client") or (None,))[0]
        ip = TrustedProxies("private").client_ip(scope, headers)
        seen["country"] = locator.country(headers, ip, peer=peer)
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    served = KeepPeer(ProxyHeadersMiddleware(app, trusted_hosts="*"))
    transport = httpx.ASGITransport(
        app=served, client=("172.18.0.3", 5000)
    )  # nginx, on Docker's network
    async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as nginx:
        await nginx.get(
            "/", headers={"X-Forwarded-For": "172.70.86.81, 172.18.0.1", "CF-IPCountry": "NG"}
        )
    assert seen["client"] == "172.70.86.81"  # what uvicorn left in client: Cloudflare's edge
    assert seen["country"] == "NG"

    # The caller connecting straight to uvicorn (not through a trusted hop) still cannot claim a country.
    transport = httpx.ASGITransport(app=served, client=("102.89.0.1", 5000))
    async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as direct:
        await direct.get("/", headers={"X-Forwarded-For": "10.0.0.1", "CF-IPCountry": "US"})
    assert seen["country"] is None
