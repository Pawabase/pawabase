"""Which country a request came from, for the request history and Studio's map.

Two sources, either or both:

* a header a CDN or load balancer in front of Pawabase writes (``country_header``: Cloudflare's ``cf-ipcountry``, CloudFront's
  ``cloudfront-viewer-country``, Vercel's ``x-vercel-ip-country``…). It is believed only when the connection comes from a trusted proxy,
  the same rule as ``X-Forwarded-For``, so a client cannot claim a country by sending the header itself;
* a country database in MaxMind's ``.mmdb`` format (``geoip_database``): MaxMind GeoLite2 Country, DB-IP Country Lite or IPinfo Lite.
  It needs the ``maxminddb`` package.

The result is an upper-case ISO 3166-1 alpha-2 code, or ``None`` when the address is private or loopback, no source is set up, or the
sources do not know it. A lookup never fails a request.
"""

from __future__ import annotations

import ipaddress
import logging
from collections import OrderedDict
from collections.abc import Mapping
from typing import Any, Protocol

from pawabase_server.edge.clientip import TrustedProxies, parse_address, socket_peer

try:
    import maxminddb
except ImportError:  # optional: only a server that reads a country database needs it
    maxminddb = None

logger = logging.getLogger("pawabase.geo")

#: Values CDNs write when they do not know: Cloudflare ``XX`` (unknown) and ``T1`` (Tor).
NOT_A_COUNTRY = {"", "XX", "T1", "ZZ", "--", "A1", "A2", "O1", "EU", "AP"}
CACHE_SIZE = 50_000


class Reader(Protocol):
    def get(self, address: str) -> Any: ...


def _code(value: Any) -> str | None:
    text = str(value or "").strip().upper()
    if len(text) != 2 or not text.isalpha() or text in NOT_A_COUNTRY:
        return None
    return text


def _from_record(record: Any) -> str | None:
    """The country in one database record: MaxMind and DB-IP nest it as ``country.iso_code``, IPinfo Lite has ``country_code``."""
    if not isinstance(record, Mapping):
        return None
    country = record.get("country")
    if isinstance(country, Mapping) and country.get("iso_code"):
        return _code(country["iso_code"])
    registered = record.get("registered_country")
    if isinstance(registered, Mapping) and registered.get("iso_code"):
        return _code(registered["iso_code"])
    return _code(record.get("country_code"))


class CountryLocator:
    """Turns a request's address (and headers) into a country code."""

    def __init__(
        self,
        *,
        trusted: TrustedProxies | None = None,
        header: str = "",
        reader: Reader | None = None,
    ) -> None:
        self.trusted = trusted or TrustedProxies("private")
        self.header = header.strip().lower()
        self.reader = reader
        self._cache: OrderedDict[str, str | None] = OrderedDict()

    @classmethod
    def from_settings(cls, settings: Any) -> CountryLocator:
        """The locator a server's settings describe; one that never finds anything when neither source is set."""
        path = str(getattr(settings, "geoip_database", "") or "").strip()
        reader = None
        if path:
            if maxminddb is None:
                logger.warning(
                    "geoip_database is set but the maxminddb package is not installed; requests will not be located from it"
                )
            else:
                try:
                    reader = maxminddb.open_database(path)
                except Exception as exc:  # noqa: BLE001 - a bad path must not stop the server
                    logger.warning("could not open the country database %s: %s", path, exc)
        return cls(
            trusted=TrustedProxies(getattr(settings, "trusted_proxies", "private")),
            header=str(getattr(settings, "country_header", "") or ""),
            reader=reader,
        )

    @property
    def enabled(self) -> bool:
        """Whether this locator has any source at all."""
        return bool(self.header or self.reader)

    def client_ip(self, scope: Mapping[str, Any], headers: Mapping[str, str]) -> str | None:
        """The address the request really came from (``X-Forwarded-For`` from a trusted proxy, else the peer)."""
        found = self.trusted.client_ip(scope, headers)
        return None if found == "unknown" else found

    def country(
        self, scope: Mapping[str, Any], headers: Mapping[str, str], ip: str | None
    ) -> str | None:
        """The request's country code, or ``None``. *headers* are lower-cased names."""
        if self.header:
            # The connection's own peer (nginx, a load balancer), not ``client``: uvicorn has already replaced that with the first
            # forwarded hop, which behind a CDN is the CDN's public edge and would never be trusted.
            peer = socket_peer(scope)
            if self.trusted.trusts(parse_address(peer[0] if peer else None)):
                code = _code(headers.get(self.header))
                if code:
                    return code
        if self.reader is None or not ip:
            return None
        return self.lookup(ip)

    def lookup(self, ip: str) -> str | None:
        """The country the database places *ip* in; private, loopback and unparsable addresses have none."""
        if ip in self._cache:
            self._cache.move_to_end(ip)
            return self._cache[ip]
        address = parse_address(ip)
        code = None
        if address is not None and address.is_global and self.reader is not None:
            try:
                code = _from_record(self.reader.get(str(address)))
            except (ValueError, ipaddress.AddressValueError, OSError):
                code = None
        self._cache[ip] = code
        if len(self._cache) > CACHE_SIZE:
            self._cache.popitem(last=False)
        return code
